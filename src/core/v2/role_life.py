"""Opt-in, source-backed simulated companion activities.

No private chat is read by the exploration worker. No model invocation, arbitrary
URLs, credentials, browser access, external dispatch or autonomous card edits.
"""
from dataclasses import dataclass
from datetime import datetime,timedelta
from hashlib import sha256
import json,re,uuid,time
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from xml.etree import ElementTree as ET
from .proactive import Policy,_quiet

FEED_URL="https://www.jpl.nasa.gov/feeds/news/"
MAX_FEED_BYTES=1024*1024
SCHEMA_LIFE="""
CREATE TABLE IF NOT EXISTS v21_life_settings(
 character_id TEXT NOT NULL REFERENCES characters(id), contact_id TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 0, online INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(character_id,contact_id));
CREATE TABLE IF NOT EXISTS v21_life_runs(
 id TEXT PRIMARY KEY, character_id TEXT NOT NULL REFERENCES characters(id), contact_id TEXT NOT NULL,
 started_at TEXT NOT NULL, day TEXT NOT NULL, network INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('running','complete','empty','cancelled','interrupted')));
CREATE INDEX IF NOT EXISTS v21_life_run_day ON v21_life_runs(day,started_at);
CREATE TABLE IF NOT EXISTS v21_life_entries(
 id TEXT PRIMARY KEY, character_id TEXT NOT NULL REFERENCES characters(id), contact_id TEXT NOT NULL,
 content_key TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('local','feed')),
 topic TEXT NOT NULL, title TEXT NOT NULL, note TEXT NOT NULL, source_url TEXT NOT NULL,
 created_at TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0,
 UNIQUE(character_id,contact_id,content_key));
CREATE TABLE IF NOT EXISTS v21_life_interests(
 character_id TEXT NOT NULL REFERENCES characters(id), contact_id TEXT NOT NULL,
 topic TEXT NOT NULL, weight INTEGER NOT NULL CHECK(weight BETWEEN -2 AND 2),
 PRIMARY KEY(character_id,contact_id,topic));
"""
# Original small fictional thought experiments, not sourced news or fake memories.
# They are deliberately not complete scripted chat replies.
CARDS=(
 ("设计","如果电梯按钮有撤销键","思考误触、无障碍与状态反馈的设计取舍。"),
 ("设计","一张只有一句话的日记","思考记录的低门槛是否比完整分类重要。"),
 ("设计","没有说明书的计时器","研究如何让首次使用的人自然理解操作。"),
 ("设计","会显露等待时间的进度条","比较真实反馈与假装快速之间的差别。"),
 ("科学","一杯热水慢慢变凉","观察日常温度变化，思考能量如何传递。"),
 ("科学","为什么影子的形状会变化","从光源、物体与投影的关系找思路。"),
 ("科学","同样重量的纸怎样飘得更慢","想象空气阻力与形状之间的关系。"),
 ("科学","静止的小屋与转动的地球","从参考系角度想象日常感觉和运动的关系。"),
 ("创意","图书馆的书会自己排班","构思一段荒诞小故事，关注规则如何产生笑点。"),
 ("创意","一台只会给植物写信的打字机","把两个平常物件组合成有趣的虚构设定。"),
 ("创意","凌晨营业的月亮便利店","构思虚构世界里的商品和店铺规则。"),
 ("创意","桌面图标偷偷交换名字","探索角色和生活用品之间的反差喜剧。"),
 ("技术","没有网络的聊天伙伴","思考离线能力、可靠性与联网功能的分界。"),
 ("技术","一个记得纠正记录的笔记本","研究为什么修正旧信息比不停新增更重要。"),
 ("技术","按错按钮也能回到原点的软件","思考可撤销操作与用户信任的关系。"),
 ("技术","用十行日志找出一个偶发故障","思考可观察性如何帮助排查复杂问题。"),
 ("日常","下雨天的窗边","构思一个不必立即解决任何问题的安静场景。"),
 ("日常","给今天起一个电影片名","尝试用比喻总结普通的一天，不编造经历。"),
 ("日常","能把杂事折叠起来的小抽屉","思考任务整理与休息时间的边界。"),
 ("日常","一枚被忽略的书签","构思为什么细小物件容易带来联想。"),
)
TOPICS=tuple(dict.fromkeys(x[0] for x in CARDS))+("太空",)
def _setting(db,scope):
    r=db.execute("SELECT enabled,online FROM v21_life_settings WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id)).fetchone()
    return (bool(r[0]),bool(r[1])) if r else (False,False)
def _active(db,scope):
    return bool(db.execute("SELECT 1 FROM characters WHERE id=? AND enabled=1",(scope.character_id,)).fetchone())
def _clean(text,n):
    return " ".join("".join(c for c in str(text or "") if c.isprintable() or c.isspace()).split())[:n].strip()
def _valid_url(url):
    try:
        p=urlsplit(url)
        return p.scheme=="https" and p.netloc=="www.jpl.nasa.gov" and p.path.startswith("/news/") and not p.query and not p.fragment
    except ValueError:return False

@dataclass(frozen=True)
class Discovery:
    key:str
    kind:str
    topic:str
    title:str
    note:str
    url:str=""

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def parse_feed(data):
    """Only bounded plain headlines+same-origin source links; never execute or follow feed content."""
    if not isinstance(data,bytes) or len(data)>MAX_FEED_BYTES or b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("Invalid or oversized feed")
    if b"\x00" in data:raise ValueError("Only UTF-8 feed text accepted")
    root=ET.fromstring(data.decode("utf-8"))
    discoveries=[]
    for item in root.findall("./channel/item")[:30]:
        title=_clean(item.findtext("title"),180)
        url=_clean(item.findtext("link"),500)
        if not title or not _valid_url(url):continue
        discoveries.append(Discovery("feed:"+sha256(url.encode()).hexdigest(),"feed","太空",title,"NASA/JPL 公开 RSS 标题；未打开文章正文。",url))
    return tuple(discoveries)

def fetch_public(cancel=None):
    # No browser, cookies, user queries, API keys, arbitrary source URLs or redirects.
    request=Request(FEED_URL,headers={"User-Agent":"Priestess-Companion/2.1 (public RSS reader)","Accept":"application/rss+xml, application/xml, text/xml","Accept-Encoding":"identity"})
    deadline=time.monotonic()+8
    with build_opener(_NoRedirect()).open(request,timeout=4) as response:
        if response.geturl()!=FEED_URL:raise ValueError("Unexpected source")
        chunks=[];size=0
        while size<=MAX_FEED_BYTES:
            if cancel is not None and cancel.is_set():return ()
            if time.monotonic()>deadline:raise TimeoutError("Feed timed out")
            chunk=response.read(min(16384,MAX_FEED_BYTES+1-size))
            if not chunk:break
            chunks.append(chunk);size+=len(chunk)
        return parse_feed(b"".join(chunks))

class LifeEngine:
    def __init__(self,workspace):self.w=workspace
    def settings(self,scope):
        with self.w.connect() as db:
            self.w._must_scope(db,scope);return _setting(db,scope)
    def configure(self,scope,enabled,online=False):
        if type(enabled) is not bool or type(online) is not bool:raise ValueError("Invalid life settings")
        with self.w.connect() as db:
            db.execute("BEGIN IMMEDIATE");self.w._must_scope(db,scope)
            if not _active(db,scope):raise ValueError("角色已归档")
            db.execute("INSERT INTO v21_life_settings VALUES(?,?,?,?) ON CONFLICT(character_id,contact_id) DO UPDATE SET enabled=excluded.enabled,online=excluded.online",(scope.character_id,scope.contact_id,int(enabled),int(enabled and online)))
            if not enabled:
                db.execute("UPDATE v21_reflect_settings SET enabled=0 WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id))
                db.execute("UPDATE v21_reflect_runs SET status='cancelled' WHERE character_id=? AND contact_id=? AND status IN ('reserved','sent')",(scope.character_id,scope.contact_id))
                db.execute("UPDATE proactive_events SET state='cancelled',topic='' WHERE character_id=? AND contact_id=? AND kind='virtual_share' AND state IN ('pending','queued')",(scope.character_id,scope.contact_id))
            else:
                db.execute("UPDATE proactive_events SET state='cancelled',topic='' WHERE character_id=? AND contact_id=? AND kind='greeting' AND explicit=0 AND state IN ('pending','queued')",(scope.character_id,scope.contact_id))
    def stop_sharing(self,scope):
        """A direct user request disables role exploration proactively. Keep past journal."""
        self.configure(scope,False,False)
    def entries(self,scope,limit=100):
        with self.w.connect() as db:
            self.w._must_scope(db,scope)
            return [dict(r) for r in db.execute("""SELECT e.*,r.basis AS reflection_basis,r.view AS reflection_view,r.question AS reflection_question,r.next_topic AS reflection_next_topic,r.excerpt AS reflection_excerpt FROM v21_life_entries e
                LEFT JOIN v21_reflections r ON r.entry_id=e.id AND r.character_id=e.character_id AND r.contact_id=e.contact_id AND r.hidden=0
                WHERE e.character_id=? AND e.contact_id=? AND e.hidden=0 ORDER BY e.rowid DESC LIMIT ?""",(scope.character_id,scope.contact_id,max(1,min(200,limit))))]
    def profile(self,scope):
        with self.w.connect() as db:
            self.w._must_scope(db,scope)
            records=db.execute("SELECT topic,COUNT(*) n FROM v21_life_entries WHERE character_id=? AND contact_id=? AND hidden=0 GROUP BY topic",(scope.character_id,scope.contact_id)).fetchall()
            weights=db.execute("SELECT topic,weight FROM v21_life_interests WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id)).fetchall()
        counts={r["topic"]:r["n"] for r in records};w={r["topic"]:r["weight"] for r in weights}
        return [{"topic":t,"count":counts.get(t,0),"weight":w.get(t,0)} for t in TOPICS]
    def adjust(self,scope,topic,delta):
        if topic not in TOPICS or delta not in (-1,1):raise ValueError("Invalid interest")
        with self.w.connect() as db:
            self.w._must_scope(db,scope)
            db.execute("INSERT INTO v21_life_interests VALUES(?,?,?,?) ON CONFLICT(character_id,contact_id,topic) DO UPDATE SET weight=MAX(-2,MIN(2,weight+excluded.weight))",(scope.character_id,scope.contact_id,topic,delta))
    def hide(self,scope,id):
        with self.w.connect() as db:
            db.execute("BEGIN IMMEDIATE");self.w._must_scope(db,scope)
            cur=db.execute("UPDATE v21_life_entries SET hidden=1,title='',note='',source_url='' WHERE id=? AND character_id=? AND contact_id=? AND hidden=0",(id,scope.character_id,scope.contact_id))
            if not cur.rowcount:return False
            db.execute("UPDATE v21_reflections SET hidden=1,view='',question='',next_topic='',excerpt='' WHERE entry_id=? AND character_id=? AND contact_id=?",(id,scope.character_id,scope.contact_id))
            db.execute("UPDATE v21_reflect_runs SET status='cancelled' WHERE entry_id=? AND character_id=? AND contact_id=? AND status IN ('reserved','sent')",(id,scope.character_id,scope.contact_id))
            db.execute("UPDATE proactive_events SET state='cancelled',topic='' WHERE kind='virtual_share' AND source_id=? AND character_id=? AND contact_id=? AND state IN ('pending','queued')",(id,scope.character_id,scope.contact_id))
            # Remove only derived assistant display entries, leave user messages intact.
            db.execute("DELETE FROM v2_messages WHERE character_id=? AND contact_id=? AND role='assistant' AND json_valid(metadata) AND json_extract(metadata,'$.life_source_id')=?",(scope.character_id,scope.contact_id,id))
            return True
    def _reserve(self,scope,at,allow_network):
        with self.w.connect() as db:
            db.execute("BEGIN IMMEDIATE");self.w._must_scope(db,scope)
            enabled,online=_setting(db,scope)
            if not enabled or not _active(db,scope):return None
            rows=db.execute("SELECT started_at,network,status FROM v21_life_runs ORDER BY rowid DESC LIMIT 20").fetchall()
            # Global app cap 2 per local day, and at most one network read attempt.
            today=[r for r in rows if datetime.fromisoformat(r["started_at"]).astimezone(at.tzinfo).date()==at.date()]
            if len(today)>=2 or any(r["status"]=="running" for r in rows):return None
            if rows and at-datetime.fromisoformat(rows[0]["started_at"])<timedelta(hours=3):return None
            network=bool(online and allow_network and not any(r["network"] for r in today))
            id=str(uuid.uuid4())
            db.execute("INSERT INTO v21_life_runs VALUES(?,?,?,?,?,?,?)",(id,scope.character_id,scope.contact_id,at.isoformat(),at.date().isoformat(),int(network),"running"))
            return id,network
    def run_one(self,scope,*,at=None,allow_network=False,cancel=None,fetch=fetch_public):
        at=at or datetime.now().astimezone()
        if at.tzinfo is None:raise ValueError("Timezone required")
        if _quiet(at.hour,Policy(quiet_start=int(self.w.option("quiet_start",23)),quiet_end=int(self.w.option("quiet_end",8)))):return None
        if cancel is not None and cancel.is_set():return None
        reserved=self._reserve(scope,at,allow_network)
        if not reserved:return None
        run_id,network=reserved;remote=()
        try:
            if network:
                try:remote=fetch(cancel)
                except (OSError,ValueError,ET.ParseError):remote=()
                except Exception:
                    with self.w.connect() as db:db.execute("UPDATE v21_life_runs SET status='interrupted' WHERE id=? AND status='running'",(run_id,))
                    raise
            with self.w.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                run=db.execute("SELECT status FROM v21_life_runs WHERE id=?",(run_id,)).fetchone()
                if not run or run[0]!="running":return None
                enabled,online=_setting(db,scope)
                if not enabled or not _active(db,scope) or (cancel is not None and cancel.is_set()):
                    db.execute("UPDATE v21_life_runs SET status='cancelled' WHERE id=?",(run_id,));return None
                seen={r[0] for r in db.execute("SELECT content_key FROM v21_life_entries WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id))}
                weights={r[0]:r[1] for r in db.execute("SELECT topic,weight FROM v21_life_interests WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id))}
                counts={r[0]:r[1] for r in db.execute("SELECT topic,COUNT(*) FROM v21_life_entries WHERE character_id=? AND contact_id=? AND hidden=0 GROUP BY topic",(scope.character_id,scope.contact_id))}
                available=[d for d in remote if isinstance(d,Discovery) and d.kind=="feed" and _valid_url(d.url) and d.key not in seen and weights.get("太空",0)>-2] if online else []
                if not available:
                    available=[Discovery("local:"+str(i),"local",t,title,note) for i,(t,title,note) in enumerate(CARDS)
                               if "local:"+str(i) not in seen and weights.get(t,0)>-2]
                if not available:
                    db.execute("UPDATE v21_life_runs SET status='empty' WHERE id=?",(run_id,));return None
                # Stable interest + novelty: explicit weights affect what is explored; no core persona edits.
                from .reflection import influence
                curiosity=influence(db,scope)
                best=max(available,key=lambda d:(weights.get(d.topic,0)*3-counts.get(d.topic,0)+min(2,curiosity[d.topic]),sha256((run_id+d.key).encode()).hexdigest()))
                if best.kind=="feed":
                    best=Discovery(best.key,best.kind,"太空",_clean(best.title,180),"NASA/JPL 公开 RSS 标题；未打开文章正文。",best.url)
                entry_id=str(uuid.uuid4())
                note=best.note+("（本次联网未取得新标题，改为本地材料。）" if network and best.kind=="local" else "")
                db.execute("INSERT INTO v21_life_entries VALUES(?,?,?,?,?,?,?,?,?,?,0)",(entry_id,scope.character_id,scope.contact_id,best.key,best.kind,best.topic,best.title,note,best.url,at.isoformat()))
                db.execute("UPDATE v21_life_runs SET status='complete' WHERE id=?",(run_id,))
                # Queue only for its original conversation and only after successful durable reading.
                # Share quotas/quiet hours are independently enforced by Scheduler.
                p=db.execute("SELECT value FROM v2_settings WHERE key='proactive'").fetchone()
                if p and json.loads(p[0]) is True and db.execute("SELECT 1 FROM v2_messages WHERE conversation_id=? AND role='user' LIMIT 1",(scope.conversation_id,)).fetchone():
                    db.execute("INSERT OR IGNORE INTO proactive_events(id,character_id,contact_id,conversation_id,kind,topic,source_id,due_at,expires_at,state,explicit,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(str(uuid.uuid4()),scope.character_id,scope.contact_id,scope.conversation_id,"virtual_share","角色探索",entry_id,(at+timedelta(minutes=5)).isoformat(),(at+timedelta(hours=12)).isoformat(),"pending",0,at.isoformat()))
            return entry_id
        finally:
            with self.w.connect() as db:
                db.execute("UPDATE v21_life_runs SET status='interrupted' WHERE id=? AND status='running'",(run_id,))

def valid_share(db,scope,event):
    enabled,_=_setting(db,scope)
    if not enabled or not _active(db,scope):return None
    from .reflection import entry_with_reflection
    return entry_with_reflection(db,scope,event["source_id"])

def share_text(entry,*,spontaneous=False):
    from .reflection import reflection_suffix
    e=dict(entry);suffix=reflection_suffix(e)
    if entry["kind"]=="feed":
        basis="基于已读取的有限正文片段，不代表读完全文。" if e.get("reflection_basis")=="article_excerpt" else "只看了标题，还没读正文。"
        return "我刚从 NASA/JPL 的公开目录读到一条新标题："+entry["title"]+"。\n"+entry["source_url"]+"\n"+basis+suffix
    return ("我刚翻到一张本地探索卡：" if spontaneous else "最近整理了一张本地探索卡：")+entry["title"]+"。\n"+entry["note"]+suffix

def direct_recall(engine,scope,text):
    if engine.settings(scope)[0] and re.fullmatch(r"你(?:自己)?(?:最近|现在|平时)?(?:喜欢|关注|感兴趣的)(?:什么|啥|哪些主题|什么主题)[？?。！! ]*",text.strip()):
        p=[x for x in engine.profile(scope) if x["count"]>0 and x["weight"]>-2]
        p=sorted(p,key=lambda x:(-x["count"],-x["weight"],x["topic"]))[:3]
        return (("从实际探索记录看，我最近在关注"+"、".join(x["topic"] for x in p)+"。这是角色探索状态，不是用户档案。") if p else "目前还没有积累探索主题。","")
    if re.fullmatch(r"(?:你)?(?:最近|今天|之前|刚才)?(?:写了什么日记|日记是什么|有什么想法|有什么观点|思考了什么|反思了什么|想法是什么)[？?。！! ]*",text.strip()):
        rows=[r for r in engine.entries(scope,100) if r.get("reflection_view")]
        if rows:return share_text(rows[0]),rows[0]["id"]
        if engine.settings(scope)[0]:return ("目前还没有完成的角色日记，等真正生成后再告诉你。","")
    if not re.fullmatch(r"(?:你)?(?:刚才|刚刚|今天|最近|这两天|平时)?(?:在干嘛|干嘛呢|在做什么|做了什么|都做了什么|看了什么|在看什么|探索了什么|有什么新鲜事|最近有什么新事|读了什么|看到了什么新闻|看到的新闻是什么|看到的标题是什么)[？?。！! ]*",text.strip()):
        return None
    if not engine.settings(scope)[0]:return None
    rows=engine.entries(scope,1)
    if not rows:return ("探索日志还没有真正完成的活动。等有新记录再跟你讲。","")
    return share_text(rows[0]),rows[0]["id"]
