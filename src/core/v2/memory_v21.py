"""2.1 conservative, local memory lifecycle.

Only literal user statements from a completed turn may be promoted. An event
is a report/plan, not verified external reality. No model calls, no new server.
The sidecar schema preserves every 2.0 table and backup format.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, date
import re, json, uuid, hashlib, math
from .memory_candidates import extract, _SENSITIVE, _UNCERTAIN, _QUOTED
from .memory_semantics import address_detail,routine_detail,query_facets,facet_matches,evidence_facet

SCHEMA21 = """
CREATE TABLE IF NOT EXISTS v21_memory_meta(
 memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
 character_id TEXT NOT NULL, contact_id TEXT NOT NULL,
 topic TEXT NOT NULL DEFAULT '', event_state TEXT NOT NULL DEFAULT ''
  CHECK(event_state IN ('','open','resolved','cancelled','expired')),
 event_date TEXT NOT NULL DEFAULT '', valid_until TEXT NOT NULL DEFAULT '',
 source_at TEXT NOT NULL DEFAULT '', importance REAL NOT NULL DEFAULT 0.5,
 recall_count INTEGER NOT NULL DEFAULT 0, last_recalled_at TEXT NOT NULL DEFAULT '', memory_facet TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS v21_event_scope ON v21_memory_meta(character_id,contact_id,topic,event_state);
CREATE TABLE IF NOT EXISTS v21_redaction_kind(
 character_id TEXT NOT NULL,contact_id TEXT NOT NULL,source_id TEXT NOT NULL,phrase_hash TEXT NOT NULL,
 reason TEXT NOT NULL CHECK(reason IN ('forgotten','superseded')),
 PRIMARY KEY(character_id,contact_id,source_id,phrase_hash));
"""
TOPICS = {
 '面试': ('面试','面谈','终面','初面','复试'),
 '答辩': ('答辩','毕业答辩'),
 '考试': ('考试','笔试','期末考','考核'),
 '投递': ('投递','投简历','简历','岗位申请'),
 '项目': ('项目','上线','发布','部署','交付'),
 '汇报': ('汇报','演讲','展示','演示'),
 '会议': ('会议','开会','组会'),
 '旅行': ('旅行','出差','行程'),
}
SENSITIVE_EXTRA = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b|\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b|(?<!\d)\d{11,}(?!\d)|Bearer\s+[A-Za-z0-9._-]{10,}",re.I)
NO_RECORD = re.compile(r"不要记录|别记录|不要记住|别(?:再)?记这|不想记录|别保存|不想保存|只想吐槽|只想聊|别再提|别再问")
UNSAFE_SOURCE = re.compile(r"^\s*(?:[『「“\"‘]|引用|比如|假设|如果|测试|小说|电影|我(?:的)?(?:朋友|同学|同事|室友|家人|哥哥|姐姐|老师|同伴|弟弟|妹妹)|他|她|他们|别人)")
DATE_CUE = re.compile(r"今天|明天|后天|昨天|前天|(?:本|这|下)周[一二三四五六日天]|周[一二三四五六日天]|\d{4}-\d{2}-\d{2}")
PLAN = re.compile(r"要|准备|有(?:个|一场|一个)?|安排|将|计划|参加|去|约了|排了")
RESOLVED = re.compile(r"过了|通过了|没过|完成了|结束了|做完了|考完了|面完了|办完了|成功了|失败了|已经(?:完成|结束|通过)|刚(?:结束|完成)|投了|提交了|发了")
RESCHEDULE = re.compile(r"改到|改成|推迟到|延期到|提前到|换到")
CANCEL = re.compile(r"取消了|不用去了|不去了|不参加了|不做了")
STATUS_SHORT = re.compile(r"^(?:过了|没过|通过了|搞定了|结束了|完成了|失败了|成功了|改期了|取消了)[。！!～~… ]*$")

@dataclass(frozen=True)
class Item:
    text: str
    kind: str
    status: str
    fact_key: str = ""
    sensitive: bool = False
    topic: str = ""
    state: str = ""
    event_date: str = ""
    valid_until: str = ""
    update: bool = False
    replaces_key: str = ""

def sensitive_text(text):
    return bool(_SENSITIVE.search(text) or SENSITIVE_EXTRA.search(text))

def sensitive_history(text):
    # Ordinary technical discussion ("API Key 是什么") does not itself
    # become a secret. Explicit credential-shaped content is excluded.
    return bool(SENSITIVE_EXTRA.search(text) or re.search(
        r"(?:我的|我用的|登录|支付)?(?:密码|密钥|API\s*Key|验证码|身份证号|银行卡号)\s*(?:是|为|[:：=])\s*[^？?，,。\n]{3,}",text,re.I))

def time_of(iso):
    try:
        d = datetime.fromisoformat(iso)
        return d if d.tzinfo is not None else None
    except (TypeError,ValueError): return None

def parse_date(text, at):
    """Only resolve explicit ISO dates and simple relative local calendar days."""
    if at is None: return ""
    matches = list(DATE_CUE.finditer(text))
    if not matches:return ""
    days=[]
    for m in matches:
        v=m.group()
        try:
            if v[0].isdigit():day=date.fromisoformat(v)
            elif v in ('今天','明天','后天','昨天','前天'):
                day=at.date()+timedelta(days={'今天':0,'明天':1,'后天':2,'昨天':-1,'前天':-2}[v])
            else:
                weekday="一二三四五六日".index(v[-1].replace('天','日'))
                if v.startswith(('本','这','下')):
                    day=at.date()-timedelta(days=at.weekday())+timedelta(days=weekday+(7 if v.startswith('下') else 0))
                else:
                    day=at.date()+timedelta(days=(weekday-at.weekday())%7)
            days.append(day)
        except (ValueError,OverflowError):return ""
    if len(set(days))!=1:return "" # explicit ambiguity: don't choose one date
    return days[0].isoformat()

def topics(text):
    return {k for k,aliases in TOPICS.items() if any(alias in text for alias in aliases)}

def _date_plus(value,n):
    try:return (date.fromisoformat(value)+timedelta(days=n)).isoformat()
    except (ValueError,OverflowError):return ""

# Explicit preferences have a polarity separate from their object. This keeps
# "喜欢喝桂花乌龙" and "不喜欢桂花乌龙" as corrections of the same thing.
_PREF_VERB=r"最喜欢|很喜欢|不喜欢|讨厌|不爱吃|爱吃|不爱|喜欢"
_PREF_DIRECT=re.compile(rf"(?:其实)?我(?:现在|以后|最近|已经|一直|平时)?(?:开始|更)?({_PREF_VERB})([^。！？；，,]{{1,40}})")
_PREF_WEEK=re.compile(rf"我(?:平时|通常|一般)(?:每周|每星期|周)([一二三四五六日天])(?:早上|上午|中午|下午|晚上|夜里)?({_PREF_VERB})([^。！？；，,]{{2,35}})")
_PREF_ELLIPTIC=re.compile(rf"({_PREF_VERB})([^。！？；，,]{{1,40}})")
_PREF_REVERSE=re.compile(rf"([^。！？；，,]{{1,35}})我(?:现在|以后|已经|最近)(?:更)?({_PREF_VERB})(?:了)?")
_PROJECT_FACT=re.compile(r"(?:其实)?我(?:刚刚|刚|今天|最近|已经)?(?:做完了?|完成了?|开发完了?|做了|开发了)(?:一个|一款|个)?[^。！？；，,]{2,40}(?:软件|小程序|应用|程序|项目|工具|[Aa][Pp][Pp])")
_PROJECT_DETAIL=re.compile(r"(?:按钮|界面|功能|配色|布局|页面|主题|交互|只支持|仅支持|只有|目前只有|暂时只有)[^。！？；，,]{1,45}")
def preference_detail(text,*,allow_elliptic=False):
    text=text.strip(" ！!。")
    if address_detail(text) or sensitive_text(text) or _UNCERTAIN.search(text) or re.search(r"[？?「」『』“”]",text):return None
    weekly=_PREF_WEEK.fullmatch(text)
    if weekly:
        day,verb,target=weekly.groups()
        if not re.search(r"朋友|同学|同事|家人|别人|他|她|取消|不|可能|想要|打算|要记得",target):
            return ("不喜欢" if verb.startswith("不") or verb=="讨厌" else "喜欢","周"+day.replace("天","日")+target.strip().removesuffix("了"))
    match=_PREF_DIRECT.fullmatch(text)
    if not match and allow_elliptic:match=_PREF_ELLIPTIC.fullmatch(text)
    if match:verb,target=match.groups()
    else:
        match=_PREF_REVERSE.fullmatch(text)
        if not match:return None
        target,verb=match.groups()
    target=target.strip().removesuffix("了")
    # Normalize only the explicit consumption verbs on the object; do not
    # guess synonyms or merge different objects.
    target=re.sub(r"^(?:喝|吃)(?=.+$)","",target).strip()
    if not target or re.fullmatch(r"(?:这个|那个|这种|那种)(?:叫法|称呼|名字)",target):return None
    return ("不喜欢" if verb.startswith("不") or verb=="讨厌" else "喜欢",target)
def _preference_item(text,*,allow_elliptic=False):
    detail=preference_detail(text,allow_elliptic=allow_elliptic)
    return Item(text,"preference","confirmed","preference:"+detail[1].casefold()) if detail else None

def collect(text,at_iso):
    """A small bounded evidence extractor: user text, never assistant inference."""
    text=text.strip()
    from .role_canon import role_setting_statement
    if role_setting_statement(text) or re.match(r"^(?:请)?记住[：:，, ]*(?:你的|你这个角色的|角色设定|虚构设定)",text):return []
    if not text or len(text)>400 or NO_RECORD.search(text) or UNSAFE_SOURCE.match(text) or re.search(r"[？?]",text):return []
    # Existing user-requested explicit memory contract (including sensitive marked
    # unverified). Never automatically harvest sensitive text from other clauses.
    if re.match(r"^(?:请)?记住",text):
        result=[]
        for c in extract(text):
            address=address_detail(c.text) if c.status=="confirmed" and not c.sensitive else None
            pref=_preference_item(c.text) if c.status=="confirmed" and not c.sensitive else None
            result.append(Item(c.text,"preference","confirmed",address.key) if address else pref or Item(c.text,c.kind,c.status,c.fact_key,c.sensitive or sensitive_text(c.text)))
        return result
    if sensitive_text(text) or _UNCERTAIN.search(text) or re.search(r"[“”「」『』]",text): return []
    at=time_of(at_iso)
    moved=routine_detail(text)
    if moved and moved.previous_day:
        return [Item(text,"fact","confirmed",moved.key,replaces_key=moved.previous_key)]
    out=[]
    # Preserve exact source clauses. A subjectless preference may inherit
    # the first person only from the immediately preceding comma-linked
    # personal preference, never from a third party or a different sentence.
    clauses=list(re.finditer(r"([^。；;\n，,]+)([。；;\n，,]*)",text))
    preceding_preference=False
    skip_detail=False
    for i,part in enumerate(clauses):
        clause=part[1].strip(" ！!")
        comma_link=bool(part[2] and re.fullmatch(r"[，,]+",part[2]))
        allow=preceding_preference;preceding_preference=False
        if skip_detail:
            skip_detail=False;continue
        if not clause or UNSAFE_SOURCE.match(clause) or re.search(r"(?:^|今天|明天|后天|昨天|前天|最近|刚刚|下周|本周|这周)(?:我(?:的)?)?(?:朋友|同学|同事|室友|家人|老师|哥哥|姐姐|弟弟|妹妹|他们|他|她)",clause):continue
        # A bare "这个叫法" is not an independently identified preference.
        # Avoid the older generic extractor reintroducing it under a taste key.
        if re.fullmatch(r"我(?:不喜欢|讨厌|喜欢)(?:这个|那个|这种|那种)(?:叫法|称呼|名字)(?:了)?",clause):continue
        cs=extract(clause)
        address=address_detail(clause)
        if address:
            out.append(Item(clause,"preference","confirmed",address.key))
            continue
        routine=routine_detail(clause)
        if routine:
            out.append(Item(clause,"fact","confirmed",routine.key))
            continue
        pref=_preference_item(clause,allow_elliptic=allow)
        if pref:
            out.append(pref);preceding_preference=comma_link
            continue
        # Narrow, first-person finished project; if one adjacent explicit
        # feature detail follows in the same sentence, keep that literal
        # source too. No inferred fact, temporary emotion or third-party data.
        if _PROJECT_FACT.fullmatch(clause):
            value=clause
            if comma_link and i+1<len(clauses):
                nxt=clauses[i+1][1].strip(" ！!")
                if _PROJECT_DETAIL.fullmatch(nxt) and not sensitive_text(nxt):
                    value=clause+part[2]+nxt;skip_detail=True
            out.append(Item(value,'fact','confirmed'))
            continue
        # Literal, recurring routines are user-reported facts. Never infer
        # a calendar commitment or schedule an action from a routine.
        habit=re.fullmatch(r"我(?:现在|以后)?(每周[一二三四五六日天]|每星期[一二三四五六日天]|每天|每晚|每月[0-9一二三四五六七八九十]{1,3}日)(早上|上午|中午|下午|晚上|夜里)?(不再|不)?([^。！？；，,]{2,35})",clause)
        if habit:
            day=habit[1].replace("每星期","每周");period=habit[2] or "";activity=habit[4].removesuffix("了")
            if not re.search(r"朋友|同学|同事|家人|他|她|取消|没|不|可能|想要|打算",activity):
                out.append(Item(clause,'fact','confirmed','routine:'+day+period+":"+activity))
                continue
        # Immediate or permanent explicit conversational boundary.
        bound=re.fullmatch(r"(?:我希望你|请你|你)?(?:以后|今后)(?:别|不要)(.{1,50})",clause)
        if bound:
            target=bound.group(1).strip()
            if target:out.append(Item(clause,'preference','confirmed','boundary:'+target.casefold()))
            continue
        if not topics(clause):
            out.extend(Item(c.text,c.kind,c.status,c.fact_key,c.sensitive) for c in cs if c.kind!='episode')
            continue
        tags=topics(clause)
        if len(tags)!=1:continue
        topic=next(iter(tags));due=parse_date(clause,at)
        # Only explicit first-person or subject-omitted time/action statements,
        # not arbitrary mention of an event or a third person's situation.
        head=bool(re.match(r"^(?:我|今天|明天|后天|昨天|前天|下周|本周|这周|周[一二三四五六日天]|刚|已经)",clause))
        direct=any(clause.startswith(alias) for alias in TOPICS[topic])
        if RESCHEDULE.search(clause) and (direct or head) and due:
            out.append(Item(clause,'episode','confirmed',topic=topic,state='open',event_date=due,valid_until=_date_plus(due,14),update=True))
        elif CANCEL.search(clause) and (direct or head):
            out.append(Item(clause,'episode','confirmed',topic=topic,state='cancelled',event_date=due,valid_until=_date_plus(due or (at.date().isoformat() if at else ''),30),update=True))
        elif RESOLVED.search(clause) and (direct or head):
            out.append(Item(clause,'episode','confirmed',topic=topic,state='resolved',event_date=due or (at.date().isoformat() if at else ''),valid_until='',update=True))
        elif head and due and (PLAN.search(clause) or (DATE_CUE.match(clause) and any(clause.endswith(alias) for alias in TOPICS[topic]))):
            if at and due>=at.date().isoformat():
                out.append(Item(clause,'episode','unverified' if '准备' in clause and not re.search(r'准备参加|已经安排|准备去',clause) else 'confirmed',topic=topic,state='open',event_date=due,valid_until=_date_plus(due,14)))
        # Ambiguous mentions remain only in raw local history, not promoted.
    unique={}
    for x in out:
        if x.text and len(x.text)<=500:unique[(x.kind,x.text)]=x
    return list(unique.values())[:3]

def digest_for(kind,text):
    return hashlib.sha256((kind+"\nuser\n"+text).encode()).hexdigest()

def _active_events(db,scope,item,at_day):
    return db.execute("""SELECT m.* FROM v21_memory_meta e JOIN memories m ON m.id=e.memory_id
      AND m.character_id=e.character_id AND m.contact_id=e.contact_id
      WHERE e.character_id=? AND e.contact_id=? AND e.topic=? AND e.event_state='open'
      AND m.status='confirmed' AND (e.valid_until='' OR e.valid_until>=?) ORDER BY e.event_date,m.id""",
      (scope.character_id,scope.contact_id,item.topic,at_day)).fetchall()

def weight(row,at):
    """Strength scales only already relevant evidence. Never deletes data."""
    from_at=time_of(row.get("last_recalled_at") or row.get("source_at") or row.get("created_at"))
    age=max(0,(at-from_at).total_seconds()/86400) if from_at is not None else 0
    tier=row.get("tier")
    half=180 if tier=="core" else 60 if row.get("kind") in ('preference','fact') else 14
    importance=max(0.0,min(1.0,float(row.get("importance") or .5)))
    return .65+.20*importance+.15*math.exp(-math.log(2)*age/half)+(.12 if tier=="core" else .04 if tier=="important" else 0)

def submit_items(w,db,scope,source_id,source_at,text,items):
    """One transaction per completed turn, called with an explicit scope."""
    from .store import now
    t=now();at=time_of(source_at);day=at.date().isoformat() if at else ""
    # Track first/last actual source, not arrival of a replay after a newer turn.
    src=db.execute("SELECT rowid FROM v2_messages WHERE id=? AND character_id=? AND contact_id=? AND conversation_id=? AND role='user'",
                   (source_id,scope.character_id,scope.contact_id,scope.conversation_id)).fetchone()
    receipts=[]
    if not src:return receipts
    for item in items:
        if item.sensitive and item.status=="confirmed":status="unverified"
        else:status=item.status
        phrase_hash=hashlib.sha256(item.text.casefold().strip().encode()).hexdigest()
        denied=db.execute("""SELECT 1 FROM v2_redactions r LEFT JOIN v21_redaction_kind k ON
            k.character_id=r.character_id AND k.contact_id=r.contact_id AND k.source_id=r.source_id AND k.phrase_hash=r.phrase_hash
            WHERE r.character_id=? AND r.contact_id=? AND r.phrase_hash=? AND (k.reason IS NULL OR k.reason='forgotten') LIMIT 1""",
            (scope.character_id,scope.contact_id,phrase_hash)).fetchone()
        if denied:continue
        digest=digest_for(item.kind,item.text+("\n"+item.event_date+"\n"+item.state if item.topic and item.event_date else ""))
        old_same=db.execute("SELECT * FROM memories WHERE character_id=? AND contact_id=? AND digest=?",(scope.character_id,scope.contact_id,digest)).fetchone()
        # Never reintroduce forgotten content; existing superseded rows also stay historical.
        if old_same and old_same["status"]=="forgotten":continue
        if old_same and old_same["status"]=="superseded":
            # Re-confirm an explicitly restated preference only with a new source,
            # and only if previous redaction is known to be a correction, not forgetting.
            if not item.fact_key or item.status!="confirmed" or not at:continue
            known=db.execute("SELECT 1 FROM v21_redaction_kind WHERE character_id=? AND contact_id=? AND phrase_hash=? AND reason='superseded' LIMIT 1",(scope.character_id,scope.contact_id,phrase_hash)).fetchone()
            # A replay of a redacted source is not a new statement. Compare
            # the user's source time against the correction's source time,
            # never the database's processing/updated_at wall clock.
            replay=db.execute("SELECT 1 FROM v21_redaction_kind WHERE character_id=? AND contact_id=? AND source_id=? AND phrase_hash=? LIMIT 1",
                              (scope.character_id,scope.contact_id,source_id,phrase_hash)).fetchone()
            replacement=db.execute("""SELECT m.created_at,e.source_at FROM memories m
                LEFT JOIN v21_memory_meta e ON e.memory_id=m.id AND e.character_id=m.character_id AND e.contact_id=m.contact_id
                JOIN v2_fact_index f ON f.memory_id=m.id AND f.character_id=m.character_id AND f.contact_id=m.contact_id
                WHERE f.character_id=? AND f.contact_id=? AND f.fact_key=? AND m.status='confirmed'""",
                (scope.character_id,scope.contact_id,item.fact_key)).fetchone()
            corrected_at=time_of(replacement["source_at"] or replacement["created_at"]) if replacement else None
            if not known or replay or not corrected_at or at<corrected_at:continue
            current=db.execute("SELECT * FROM memories WHERE character_id=? AND contact_id=? AND kind=? AND text=? AND status='confirmed' LIMIT 1",(scope.character_id,scope.contact_id,item.kind,item.text)).fetchone()
            if current:old_same=current
            else:
                digest=digest_for(item.kind,item.text+"\n"+source_id)
                old_same=db.execute("SELECT * FROM memories WHERE character_id=? AND contact_id=? AND digest=?",(scope.character_id,scope.contact_id,digest)).fetchone()
        if old_same and old_same["status"]=="confirmed" and status=="unverified":continue
        # An explicit newer event update may replace a single open plan; ambiguity stays unverified.
        previous=None;extra_previous=None
        if item.update and item.topic and not (old_same and old_same["status"]=="confirmed"):
            active=_active_events(db,scope,item,day)
            if len(active)==1:previous=active[0]
            elif len(active)>1:status="unverified"
            elif item.state=="open":status="unverified" # date change without a known plan
        if item.fact_key:
            linked=db.execute("SELECT m.* FROM v2_fact_index f JOIN memories m ON m.id=f.memory_id AND m.character_id=f.character_id AND m.contact_id=f.contact_id WHERE f.character_id=? AND f.contact_id=? AND f.fact_key=?",(scope.character_id,scope.contact_id,item.fact_key)).fetchone()
            if linked and linked["status"]=="confirmed":previous=linked
            elif item.kind=="preference" and item.fact_key.startswith("preference:"):
                detail=preference_detail(item.text,allow_elliptic=True)
                if detail:
                    for row in db.execute("""SELECT * FROM memories WHERE character_id=? AND contact_id=? AND status='confirmed'
                        AND sensitive=0 AND origin='user' AND kind IN ('preference','fact')
                        AND instr(text,?)>0 ORDER BY updated_at DESC LIMIT 40""",
                        (scope.character_id,scope.contact_id,detail[1])):
                        old_detail=preference_detail(row["text"],allow_elliptic=row["kind"]=="preference")
                        if old_detail and old_detail[1].casefold()==detail[1].casefold() and old_detail[0]!=detail[0]:
                            previous=row;break
        if item.fact_key.startswith("address:"):
            new_address=address_detail(item.text)
            if new_address and not previous:
                for row in db.execute("""SELECT * FROM memories WHERE character_id=? AND contact_id=? AND status='confirmed'
                    AND sensitive=0 AND origin='user' AND kind IN ('preference','fact') AND instr(text,?)>0 ORDER BY updated_at DESC LIMIT 40""",
                    (scope.character_id,scope.contact_id,new_address.name)):
                    old_address=address_detail(row["text"])
                    if old_address and old_address.name.casefold()==new_address.name.casefold() and old_address.active!=new_address.active:
                        previous=row;break
        if item.replaces_key:
            replaced=db.execute("""SELECT m.* FROM v2_fact_index f JOIN memories m ON m.id=f.memory_id AND m.character_id=f.character_id AND m.contact_id=f.contact_id
                WHERE f.character_id=? AND f.contact_id=? AND f.fact_key=? AND m.status='confirmed'""",
                (scope.character_id,scope.contact_id,item.replaces_key)).fetchone()
            if replaced:
                if previous and previous["id"]!=replaced["id"]:extra_previous=previous
                previous=replaced
        for prior in (previous,extra_previous):
            if prior:
                # If recovering posts out of order, never replace newer authoritative speech.
                prev_at=db.execute("SELECT source_at FROM v21_memory_meta WHERE memory_id=?",(prior["id"],)).fetchone()
                old_time=time_of(prev_at[0]) if prev_at else time_of(prior["created_at"])
                if old_time and at and old_time>at:status="unverified"
        mid=old_same["id"] if old_same else str(uuid.uuid4())
        if not old_same:
            db.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (mid,scope.character_id,scope.contact_id,item.text,json.dumps([source_id],ensure_ascii=False),item.kind,"user","unverified",int(item.sensitive),source_at or t,t,None,digest))
            w._event(db,scope,mid,"propose")
        existing=db.execute("SELECT * FROM v21_memory_meta WHERE memory_id=?",(mid,)).fetchone()
        facet=evidence_facet(item.text,item.kind)
        if facet=="taste" and previous:
            prior_meta=db.execute("SELECT memory_facet FROM v21_memory_meta WHERE memory_id=?",(previous["id"],)).fetchone()
            prior_facet=(prior_meta[0] if prior_meta else "") or evidence_facet(previous["text"],previous["kind"])
            if prior_facet in {"food","drink"}:facet=prior_facet
        # Do not overwrite an already established event's timing just because it is
        # repeated in a later message; updates must be explicit.
        if not existing:
            db.execute("INSERT INTO v21_memory_meta(memory_id,character_id,contact_id,topic,event_state,event_date,valid_until,source_at,importance,memory_facet) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (mid,scope.character_id,scope.contact_id,item.topic,item.state,item.event_date,item.valid_until,source_at,.8 if item.kind=='episode' else .6,facet))
        if status!="confirmed":
            receipts.append((item,mid,"unverified"));continue
        db.execute("UPDATE memories SET status='confirmed',updated_at=? WHERE id=? AND character_id=? AND contact_id=? AND status='unverified'",(t,mid,scope.character_id,scope.contact_id))
        if old_same is None or old_same["status"]=="unverified":w._event(db,scope,mid,"confirm")
        for prior in (previous,extra_previous):
            if prior is not None and prior["id"]!=mid:
                w._redact_row(db,scope,prior);w._cancel_related(db,scope,prior["id"],json.loads(prior["source_ids"]))
                db.execute("UPDATE memories SET status='superseded',updated_at=? WHERE id=? AND status='confirmed'",(t,prior["id"]))
                # Historical lineage points to the source being moved. The
                # second supersession is represented in the event log.
                if prior is previous:db.execute("UPDATE memories SET supersedes=? WHERE id=?",(prior["id"],mid))
                w._event(db,scope,prior["id"],"supersede");w._event(db,scope,mid,"confirm_correction")
            # Previous events remain in the historical star map but are not eligible.
        if item.fact_key:
            db.execute("INSERT INTO v2_fact_index VALUES(?,?,?,?) ON CONFLICT(character_id,contact_id,fact_key) DO UPDATE SET memory_id=excluded.memory_id",(scope.character_id,scope.contact_id,item.fact_key,mid))
        receipts.append((item,mid,"confirmed"))
    return receipts

# Common context words must never independently make an unrelated memory eligible.
GENERIC={"今天","明天","后天","昨天","前天","最近","以前","之前","什么","怎么","一下","事情","告诉","记得","还记","那个","这个","用户","我想","我说","我有","我不","我喜","喜欢","不喜","是不是","是什","什么","你还","想起","了吗","过了","没过","完成","结束","成功","失败"}
PREF_Q=re.compile(r"我(?:的)?(?:最)?(?:喜欢|偏好|爱好|讨厌|不喜欢|爱吃).*(?:什么|哪些|啥|哪种)|(?:记得|记不记得).*我.*(?:喜欢|偏好|讨厌)")
RECALL_Q=re.compile(r"记得|记不记得|之前.{0,6}(?:说|聊|提)|上次|昨天|前天")
def rank_v21(query,rows,at,limit=5,embedder=None,history=()):
    """Relevance gate then weighted ranking. Unrelated core memories never leak."""
    from .store import _terms
    day=at.date().isoformat()
    rows=[dict(r) for r in rows]
    rows=[r for r in rows if not (r.get("valid_until") and r["valid_until"]<day) and r.get("event_state")!="expired"]
    if not rows:return []
    facets=query_facets(query)
    typed=[f for f in facets if f in {"address","food","drink","taste","routine","project"}]
    if typed:
        ordered=[]
        for f in typed:
            matches=[r for r in rows if facet_matches(f,r["text"],r["kind"],r.get("memory_facet") or "")]
            if f=="project":
                query_terms=_terms(query)-GENERIC
                matches=[r for r in matches if query_terms & (_terms(r["text"])-GENERIC)]
                matches.sort(key=lambda r:len(query_terms & (_terms(r["text"])-GENERIC)),reverse=True)
            if f=="routine":
                day_match=re.search(r"(?:每周|每星期|周)([一二三四五六日天])",query)
                if day_match:
                    day=day_match[1].replace("天","日")
                    matches=[r for r in matches if (d:=routine_detail(r["text"])) and day in (d.day,d.previous_day)]
            if f in {"food","drink","taste"}:
                polarity="不喜欢" if re.search(r"(?:不喜欢|讨厌|不爱吃)(?:喝|吃)?(?:什么|啥|哪些|哪种)",query) else "喜欢"
                preferred=[r for r in matches if (d:=preference_detail(r["text"],allow_elliptic=r["kind"]=="preference")) and d[0]==polarity]
                if preferred:matches=preferred
            matches.sort(key=lambda r:(len((_terms(query)-GENERIC)&(_terms(r["text"])-GENERIC)) if f=="project" else 0,
                r.get("updated_at",""),r.get("created_at",""),r["id"]),reverse=True)
            ordered.append(matches)
        # Round-robin quotas guarantee a later requested facet is not squeezed
        # out by five memories of the first one.
        selected=[]
        for i in range(max((len(x) for x in ordered),default=0)):
            for items in ordered:
                if i<len(items) and items[i]["id"] not in {r["id"] for r in selected}:selected.append(items[i])
                if len(selected)>=max(0,min(5,limit)):return selected
        return selected[:max(0,min(5,limit))]
    q=(_terms(query)-GENERIC)
    qtopics=topics(query)
    pquery=bool(PREF_Q.search(query))
    # Generic polarity-specific recall: prefer matching confirmed tastes;
    # if none exist keep the opposite as evidence, clearly labelled in the
    # context rather than fabricate an answer. Specific-object recall is
    # unchanged, and boundaries are not treated as food/taste preferences.
    generic_pref=re.search(r"(不喜欢|讨厌|不爱吃|喜欢|偏好|爱好|爱吃)(?:喝|吃|做|的)?(?:什么|哪些|啥|哪种)",query)
    guess_drink=bool(re.search(r"猜.{0,12}(?:买|喝|点|选).{0,10}(?:什么|啥)",query) and
                     any(re.search(r"杯|饮料|喝",m.text) for m in history[-4:] if m.role=="user"))
    if (generic_pref or guess_drink) and not re.search(r"喜欢(?:和|及|、|又)不喜欢",query):
        polarity="不喜欢" if generic_pref and generic_pref[1] in ("不喜欢","讨厌","不爱吃") else "喜欢"
        matching=[r for r in rows if r["kind"] in {"preference","fact"} and
                  (d:=preference_detail(r["text"],allow_elliptic=r["kind"]=="preference")) and d[0]==polarity
                  and (not guess_drink or bool(re.search(r"喝|饮料|茶|咖啡|果汁|牛奶|可乐",r["text"])))]
        if matching:
            keep={r["id"] for r in matching}
            rows=[r for r in rows if r["id"] in keep]
            pquery=True
    qdate=parse_date(query,at)
    short=bool(STATUS_SHORT.fullmatch(query.strip()))
    # A short result can link to exactly one current pending event, but that
    # evidence remains labelled 'open'; model must NOT assert success.
    if short:
        recent=set()
        for m in history[-6:]:
            if m.role=="user":recent.update(topics(m.text))
        candidates=[r for r in rows if r.get("event_state")=="open" and
                    (r.get("topic") in recent or (not recent and r.get("event_date")==day))]
        if len(candidates)==1:return candidates[:max(0,min(5,limit))]
        return []
    raw={}
    for row in rows:
        t=_terms(row["text"])-GENERIC
        matches=q&t
        topic_match=bool(row.get("topic") and row["topic"] in qtopics)
        # With an explicit topic, a conflicting known event topic cannot enter.
        if qtopics and row.get("topic") and not topic_match:continue
        if not (matches or topic_match or (pquery and (row["kind"]=="preference" or (row["kind"]=="fact" and preference_detail(row["text"]))))):continue
        relevance=sum(1.0+min(4,len(term))*.1 for term in matches)
        if topic_match:relevance+=4.0
        if pquery and (row["kind"]=="preference" or (row["kind"]=="fact" and preference_detail(row["text"]))):relevance+=2
        if qdate and row.get("event_date"):
            if row["event_date"]==qdate:relevance+=2.0
            elif RECALL_Q.search(query) and topic_match:relevance*=.6
        raw[row["id"]]=relevance
    semantic={}
    if embedder:
        try:
            scores=embedder.rank(query,rows)
            semantic={r["id"]:scores[r["id"]] for r in rows if r["id"] in scores and scores[r["id"]]>=.58 and (not qtopics or not r.get("topic") or r["topic"] in qtopics)}
        except Exception:pass
    combined={}
    for scores in (raw,semantic):
        for i,(key,_) in enumerate(sorted(scores.items(),key=lambda x:(-x[1],x[0]))):
            combined[key]=combined.get(key,0)+1/(60+i+1)
    # Preserve strong exact evidence over weak generic matches; strength adjusts
    # similarly relevant candidates, never grants eligibility by itself.
    def score(r):
        relevance=raw.get(r["id"],0);prior=combined.get(r["id"],0)
        return (prior*(1+min(relevance,10)*.07))*weight(r,at)
    return sorted((r for r in rows if r["id"] in combined),key=lambda r:(-score(r),r["id"]))[:max(0,min(limit,5))]
