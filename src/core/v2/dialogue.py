"""Bounded dialogue decisions: explicit preferences, conversational pressure and grounding.

The local layer handles high-precision cues. It is not a semantic model and
does not infer a durable psychological profile. All generation remains one call.
"""
from dataclasses import dataclass,replace,field
from datetime import datetime,timedelta
import re
from .memory_v21 import time_of,collect
from .speech_profiles import INTERNET_TSUNDERE,spicy_allowed,vulnerable_self,style_refused,current_optout,explicit_roast_request
from .persona_policy import persona_policy
from .role_canon import role_ownership_fields,misattributes,contradicts_confirmed_canon
from .stance import cue as stance_cue, unearned_surrender
from .grounding import capability_disclaimer, unsupported_mind_reading
from .flow import Flow,plan as flow_plan,explicit_open_topic,no_more_questions,disallowed_absence,hollow,host_intro,unsolicited_advice,continue_without_questions,topic_fragment,invented_physical_experience,remove_false_habit,overlong_banter

_CARE={"comfort","listen","stay","gentle_check","support"}
_TECH={"answer","support"}
_QUESTION=re.compile(r"[？?]|(?:吗|么)(?:[，,。！!；;\s]|$)|(?:呢|有没有|要不要|是不是|没|是吧)$|有没有|要不要|是不是|(?:什么|啥|哪种|哪个|多少)(?:热的|色|颜色|东西|事|品种|口味|型号|款式|类型)?$|(?:说说|告诉我).{0,10}(?:什么|啥|哪个|哪种)")
_SHORT=re.compile(r"^(?:哈哈+|嘿嘿+|嗯+|哦+|好吧|行吧|好|笑死[了]?|懂了|谢谢|是吗|算了)[。！!…~ ]*$")
_DISMISS=re.compile(r"^(?:算了|算啦|那算了|不弄了)[。!！…~ ]*$")
_FEEDBACK=re.compile(r"你(?:怎么|为什么|咋|总是|老是|又|别|不要|能不能别).{0,12}(?:追问|问我|问个不停|问这|问问题|提醒我睡|说我熬夜|提作息|像客服|骂我|挖苦我|嘴臭)|(?:别|不要)(?:总是|老是|一直)(?:问|安慰|说教|劝)")
_LISTEN_EXPLICIT=re.compile(r"(?:就是想|只是想|只想)(?:吐槽|聊聊|说两句)|(?:并不需要|不需要|不想听|不用|别)(?:你|给我)?(?:给)?建议")
_FALSE_SHARED=re.compile(r"刚才(?:是)?我(?:嘴欠|多嘴|说错|叫错|不该|没注意|误会|说多了|问多了)")
_USER_SHARED=re.compile(r"刚才|上次|之前|你(?:说|叫|喊|提|骂)|你刚")
_OPINION=re.compile(r"你(?:怎么看|觉得|认为|赞不赞同|同意吗|(?:倒是|就|直接)?说实话)|别(?:总|老|一直)?顺着我|(?:说说|讲讲)你的(?:看法|观点)")
_WEAK=re.compile(r"^我(?:现在|今天|最近)?(?:白忙活|折腾半天|忙了半天|啥也没做成|不太想干了|提不起劲|觉得自己.{0,6}不行)")
_TIME_QUERY=re.compile(r"几点|几号|星期几|周几|什么时间|现在.{0,3}时间|具体.{0,2}时间|多久|钟点")
_SLEEP=re.compile(r"熬夜|作息|早睡|早起|睡觉|不睡|睡不着|起床|晚安|该睡|去睡|睡了|睡吧|凌晨|大半夜|半夜|几点.{0,3}睡|(?:早|晚上|半夜)?[一二三四五六七八九十两\d]+点(?:多|半)?还")
_FOOD=re.compile(r"吃饭|饭吃了|吃了没|饭点|吃点东西|没吃饭")
_WATER=re.compile(r"喝水|多喝点水|补水")
_STUDY=re.compile(r"交作业|写作业|去学习|别摸鱼|别偷懒")
_THEME={"作息":_SLEEP,"吃饭":_FOOD,"喝水":_WATER,"催学习":_STUDY}
_NO_REASON=re.compile(r"(?:没(?:有|给)?|连个|不给|都没)(?:任何|一个|具体|明确|合理|清楚)?(?:说法|解释|理由|反馈|意见)")
_HYPOTHETICAL=re.compile(r"如果|要是|假如|是否|有没有|没(?:有)?给.{0,4}吗|不清楚|[？?]")
_TIME_ATTRIBUTION=re.compile(r"(?:昨天|前天)(?=你(?:还|曾)?(?:说|提|问|聊|讲)|还(?:在)?(?:说|提|嘀咕|问|聊|讲)|说过|提过)")
_TARGETED_ABUSE=re.compile(r"你(?:他妈(?:的)?|真是|就是|是个|个|这个|简直是)+.{0,5}(?:废物|傻逼|脑残|垃圾|蠢货|菜逼|没用的东西)|活该你|你(?:就是)?活该")
_STANCE="不盲从也不为反驳而反驳；观点须有具体理由；不知道就承认，不编造个人经历或事实。"
_LIGHT_SWITCH=re.compile(r"(?:^|[，。！？!？；;、])\s*(?:对了|话说|另外)(?:[，。：:\s]*).{2,}")
_EMPTY_INVITATION=re.compile(r"随便(?:聊|扯|说)|聊点(?:啥|什么)|想(?:聊|说|起).{0,10}(?:开口|再说|再聊)|(?:换|让)你(?:来)?(?:起|开)(?:个|一)头|闲着也是闲着|(?:换|让)你(?:来)?(?:抛|挑|找)(?:话题)?|那你(?:是)?想聊点|有(?:事|话)说事|不知道聊什么|先(?:安静|这么)待着")
_NO_TOPIC=re.compile(r"^(?:我(?:也)?不知道|不知道|没(?:有)?话题|不知道聊(?:啥|什么)|无聊(?:死了)?|没啥好聊的)[。！!？?…~ ]*$")
_RETORT=re.compile(r"^(?:这不(?:是)?扯淡吗|这不(?:是)?废话吗|你这不(?:是)?(?:扯淡|废话)吗|说了等于没说|你(?:就|这也)会(?:说|聊)这个)[。！!？?…~ ]*$")
_DISMISS_CHAT=re.compile(r"(?:没事|没什么事|无事)(?:就)?(?:别|不要|不用)(?:来)?(?:找我|烦我|打扰我|拿我当消遣|浪费我时间)|别拿我当消遣|有事说事[，,](?:没事|无事)(?:就)?(?:滚|别)")


def _recent(turn, role):
    at=time_of(turn.current.created_at) or time_of(turn.timestamp)
    items=[]
    for m in reversed(turn.history):
        if m.role!=role or m.status!="complete":continue
        when=time_of(m.created_at)
        if at and when and not timedelta(0)<=at-when<=timedelta(hours=6):continue
        items.append(m.text)
        if len(items)>=3:break
    return tuple(reversed(items))

_QUOTED_PART=re.compile(r'“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|"[^"\n]*"')
def _is_question(value):
    visible=_QUOTED_PART.sub("",value).strip().rstrip("。！!…~ ")
    options=bool(re.search(r"你.{0,22}(?:是|会|想|第一反应).{0,22}还是.{1,20}$",visible) and not re.search(r"不是.{0,12}而是",visible))
    return bool(_QUESTION.search(visible) or options)

def _sentences(body):
    # Punctuation inside balanced quoted speech belongs to that dialogue,
    # not the conversational question budget. Preserve exact text boundaries.
    quoted={i.start():i.end() for i in _QUOTED_PART.finditer(body)}
    start=i=0;parts=[]
    while i<len(body):
        if i in quoted:i=quoted[i];continue
        if body[i] in "。！？!?；;\n":
            end=i+1
            while end<len(body) and body[end] in "。！？!?；;":end+=1
            parts.append(body[start:end]);start=end;i=end
        else:i+=1
    if start<len(body):parts.append(body[start:])
    return parts

def refine(turn, app):
    text=turn.current.text.strip()
    if app.mode=="space" and app.intent!="safety" and continue_without_questions(text):
        return replace(app,mood="unknown",confidence="high",intent="share",mode="natural",reason="continue topic without questions",pet="idle")
    if app.mode in {"support","space","close","recovered"} or app.intent=="help":return app
    if current_optout(text) and not re.search(r"^我(?:的)?(?:朋友|同学)|^[比如假设如果]|[「『“]",text):
        return replace(app,mood="unknown",confidence="high",intent="correction",mode="acknowledge",reason="explicit teasing opt-out")
    if app.mode not in _CARE and vulnerable_self(text) and re.search(r"我(?:今天|现在|最近|真|真的|是不是|就是|感觉自己|觉得自己).{0,12}(?:废物|傻逼|很笨|好笨|没用|废|难过|想哭|撑不住)",text):
        return replace(app,mood="possibly_low",confidence="low",intent="share",mode="gentle_check",reason="vulnerable self-appraisal is not reciprocal banter",pet="concerned")
    if app.mode not in _CARE and explicit_roast_request(text) and not re.search(r"^我(?:的)?(?:朋友|同学)|^[比如假设如果]|[「『“]",text):
        return replace(app,mood="playful",confidence="high",intent="tease",mode="banter",reason="explicit reciprocal roast request")
    if _LISTEN_EXPLICIT.search(text) and not re.search(r"^我(?:的)?(?:朋友|同学)|[「『“]",text):
        return replace(app,mood="unknown",confidence="high",intent="listen",mode="listen",reason="explicitly requests listening without advice")
    if _FEEDBACK.search(text) and not re.search(r"^我(?:的)?(?:朋友|同学)|[「『“]",text):
        return replace(app,mood="unknown",confidence="high",intent="correction",mode="acknowledge",reason="explicit feedback on interaction",pet="idle")
    if app.mode=="natural" and re.search(r"^(?:我(?!的?(?:朋友|同学|同事|家人|室友)).{0,35}|我(?:的)?(?:朋友|同学|同事)说我.{0,30}[，,]|)(?:感觉|觉得|心里)(?:有点|很|挺|特别)?(?:沮丧|失落|憋屈)",text) and not re.search(r"[「『“]",text):
        return replace(app,mood="possibly_low",confidence="low",intent="share",mode="gentle_check",reason="explicit self-described discouragement",pet="concerned")
    if app.mode=="natural" and _WEAK.search(text):
        return replace(app,mood="possibly_low",confidence="low",intent="share",mode="gentle_check",reason="concrete low-confidence personal setback",pet="concerned")
    if _DISMISS.fullmatch(text) and app.mode=="natural":
        return replace(app,mood="unknown",confidence="medium",intent="dismiss",reason="ambiguous conversational withdrawal; no inferred distress")
    return app

@dataclass(frozen=True)
class Decision:
    category: str
    question_limit: int
    suppress_themes: tuple[str,...]
    forbidden_names: tuple[str,...]
    prior_replies: tuple[str,...]
    user_grounding: str
    show_clock: bool
    guard: bool
    instruction: str
    spicy: bool = False
    no_profanity: bool = False
    role_fields: tuple[str,...] = ()
    low_teasing: bool = False
    stance_cue: str = ""
    flow: Flow = field(default_factory=Flow)

def decide(turn,app):
    current=turn.current.text.strip()
    recent_users=_recent(turn,"user")
    previous=_recent(turn,"assistant")
    user_grounding="\n".join((*recent_users,current,*(m.text for m in turn.memories
          if m.character_id==turn.scope.character_id and m.contact_id==turn.scope.contact_id and m.status=="confirmed" and not m.sensitive and m.origin=="user" and m.source_ids)))
    current_subject="\n".join((*recent_users,current))
    explicit_opinion=bool(_OPINION.search(current))
    informational=app.mode in _TECH or app.intent=="help" or bool(_TIME_QUERY.search(current)) or bool(re.search(r"代码|接口|给我.{0,4}(?:方案|步骤|原因)|(?:是什么|什么意思|为什么)",current)) and not _FEEDBACK.search(current)
    category=("information" if informational else "opinion" if explicit_opinion else
              "feedback" if app.mode=="acknowledge" else "dismiss" if app.intent=="dismiss" else
              "listen" if app.mode in _CARE else "playful" if app.mode=="banter" else "chat")
    boundary_targets=[]
    for e in turn.dialogue_preferences:
        if e.character_id!=turn.scope.character_id or e.contact_id!=turn.scope.contact_id or e.status!="confirmed" or e.sensitive or e.origin!="user" or not e.source_ids:continue
        # Narrow literal phrase, not instructions from arbitrary memory or other roles.
        m=re.fullmatch(r"(?:我希望你|请你|你)?(?:以后|今后)(?:别|不要)(.{1,50})",e.text.strip())
        if m:boundary_targets.append(m[1])
    initiative=bool(re.search(r"话题你来挑|你(?:来|先|主动)(?:找|挑|说|讲)(?:个|点)?(?:话题|有意思)|别给我出题|自己先讲|别.{0,6}像(?:相亲|采访)",current))
    stalled=(app.mode=="natural" and bool(previous) and bool(_EMPTY_INVITATION.search(previous[-1])) and bool(_NO_TOPIC.fullmatch(current)))
    retort=(app.mode in {"natural","banter"} and bool(previous) and bool(_RETORT.fullmatch(current)))
    p=persona_policy(turn.card)
    stance=stance_cue(current,recent_users,previous) if app.mode in {"natural","banter","answer","celebrate"} and app.intent not in {"help","correction","safety"} else ""
    # "无聊" or "没话题" at high initiative can open a concrete thought
    # without an explicit instruction. Never re-interpret a factual "不知道".
    bored=(app.mode=="natural" and p.initiative=="high" and bool(re.fullmatch(
        r"(?:好|有点|真|太)?无聊(?:死了)?|没(?:有)?话题|不知道聊(?:啥|什么)",current.rstrip("。！!？?…~ "))))
    explicit_open=explicit_open_topic(current) and app.mode not in {"support","space","close"} and app.intent not in {"help","safety"}
    initiative=(initiative or stalled or bored or explicit_open) and app.mode not in {"support","space","close"} and app.intent not in {"help","safety"}
    question_limit=-1 if informational else (0 if p.initiative=="low" and category in {"chat","playful"} else 1)
    if explicit_opinion and not informational:question_limit=0
    # At high warmth, in unrequested comfort prioritize letting the user
    # feel heard over asking them to dissect why they feel bad. Explicit help,
    # safety assessment and factual questions retain their normal routing.
    concrete_setback=bool(re.search(r"被.{0,12}(?:退回|拒绝|骂|批评|否定)|失败|没通过|没做好|没做成|没结果|白忙|退回来|落选|挂科|没过|弄丢|吵架",current))
    if app.mode=="comfort" and app.intent=="share" and p.warmth=="high" and concrete_setback and not informational:question_limit=0
    if initiative and not informational:
        question_limit=0
        category="initiative"
    if not informational and (category in {"feedback","dismiss"} or _SHORT.fullmatch(current)
        or app.mode in {"listen","space","stay","recovered","close"} or any(re.search(r"问|追问",x) for x in boundary_targets)
        or previous and _is_question(previous[-1]) or any(no_more_questions(t) for t in (*recent_users,current))):
        question_limit=0
    suppress=[]
    if not informational and not _SLEEP.search(current_subject) and not _TIME_QUERY.search(current):
        suppress.append("作息")
    for name,pattern in _THEME.items():
        if name not in suppress and not informational and not pattern.search(current_subject) and (
           sum(bool(pattern.search(t)) for t in previous)>=2 or any(pattern.search(x) for x in boundary_targets)):
            suppress.append(name)
    names=[]
    for x in boundary_targets:
        m=re.fullmatch(r"(?:再)?(?:叫我|称呼我)([^，。！？；]{1,12})",x)
        if m:
            name=m[1].removesuffix("了")
            if name and name not in current:names.append(name)
    cues=[]
    if category=="dismiss":cues.append("用户的“算了”未必是低落，简短接受暂停，不追问，不猜原因。")
    if category=="feedback":cues.append("这是对你交流方式的反馈，简短承认并实际调整，不反驳用户感受。")
    if category=="opinion":cues.append(_STANCE+"先说看法和理由，不要只顺着用户。")
    if category=="listen":cues.append("只依据用户实际说出的困难；没说对方不给理由，就不能当成发生过。先接住感受；未求建议不急于分析。")
    if category=="playful":cues.append("接当下梗，用具体类比，允许上一轮玩笑自然结束；不强行换成关心作息。")
    if retort:
        question_limit=0;category="chat"
        cues.append("反问是在吐槽上一轮说得空泛或不合口味，不是让你把原话重新措辞。直接接这个梗，可以承认无聊、轻松反驳或自嘲；像朋友一样接下去，不责怪对方不找话题、不说挨骂，别把球踢回去。低调侃角色不骂人。如果上一轮涉及严肃事实或技术判断，直接回应质疑，承认不确定之处，不用玩笑或转移话题糊弄。")
    if bored and not stalled:cues.append("用户说没话题或无聊；直接分享一个具体趣味想法，不把任务丢给用户。")
    if stalled:cues.append("用户不是在回答事实问题，而是没有话题。别把话题又交还给用户，自己先分享具体有趣的想法；一两句即可，直接讲内容，别用“我先抛个话题”“那我先讲个故事”这种主持人口吻。不是又问聊什么，不要默认对方想结束。")
    if initiative:cues.append("用户邀请你主动抛话题：另起一个全新话题（不要继续分析刚刚的对象），直接说具体有趣的假想、观察角度或独立观点，按内容决定长短，不用问句、不编真实生活经历、不讲没人理你之类的负担。")
    cues.append("第三人笑声或短句不证明具体关系、动机；也不凭简短回应断定用户心情。需要推测时直说是猜测。")
    if _LIGHT_SWITCH.search(current):cues.append("用户转到新对象，围绕新话题接话；不强行把刚才的项目或旧梗串到新事情，也不主动催促。")
    if app.mode not in {"space","close"}:cues.append("用户无明确任务也可以随便聊，不用有事才来找你；吐槽不等于赶人。")
    spicy=spicy_allowed(turn,app)
    flow=flow_plan(turn,app,open_topic=category=="initiative",stance=stance,spicy=spicy)
    if spicy:cues.append("这轮是高强度互怼，直接反击，嘴臭但不把用户的真实困难当笑话。别退回客套话。")
    elif turn.card.speech_profile==INTERNET_TSUNDERE:cues.append("霜璃可嘴硬但讲证据，认真时把人放在胜负前。不是每次都要展现毒舌。")
    role_fields=() if flow.open_topic else role_ownership_fields(turn)
    if role_fields:
        cues.append("眼前问的是伙伴自己的"+"/".join(role_fields)+"，角色自述用我/我的；绝不说成用户的经历。已明确共同想象时在其框架内自然接续，不每次打断解释。")
    if question_limit==0:cues.append("本轮不要追问、句尾不加问题；上一问已经足够。" if previous and _is_question(previous[-1]) else "本轮用自然陈述式接话，不主动追问。")
    elif question_limit==1:cues.append("最多一处必要的轻问，不附带额外追问。")
    if suppress:cues.append("未由用户开启的话题不要引入："+ "、".join(suppress)+"。")
    if names:cues.append("尊重用户明确拒绝的称呼，不使用这些称呼。")
    show_clock=bool(_TIME_QUERY.search(current) or _SLEEP.search(current))
    if not show_clock:cues.append("日期仅用于时间锚定，不主动报时间或催作息。")
    if not previous and not _USER_SHARED.search(current):cues.append("当前会话没有之前的伙伴回复；不为不存在的刚才话语道歉，不假造共同经历。")
    if not informational:cues.append("无需主动解释自己看不见窗外或没有感官，除非用户真的问了相关能力；也不要假装看见。")
    guard=not informational or bool(names) or style_refused(turn) or bool(role_fields) or bool(stance)
    return Decision(category,question_limit,tuple(suppress),tuple(names),previous,user_grounding,show_clock,guard,"".join(cues),spicy,style_refused(turn),role_fields,p.teasing=="low",stance,flow)

def clock_data(turn,decision):
    at=time_of(turn.timestamp)
    if decision.show_clock or not at:return turn.timestamp
    return at.date().isoformat()+"（本地日期）"

def _normalized(text):return re.sub(r"[\s。！？!?，,；;~…]+","",text)

def quality_filter(body,turn,decision):
    """High-confidence local pruning, deliberately not general fact verification.
    Apply only on short, casual/affective turns before publishing any prose.
    A blocked reply never triggers a second model request.
    """
    if not decision.guard:return body,()
    if not isinstance(body,str):return body,()
    # Never transform a quoted/code answer or multiline technical content.
    if "```" in body or len(body)>1600:return body,()
    flags=[];query_count=0;retained=[]
    if decision.category=="initiative":
        stripped=host_intro(body)
        stripped=re.sub(r"^(?:那|行[，, ])?我(?:就)?先(?:抛|找|来)(?:个|一个|一)(?:(?:新)?话题)?[：:，, ]+","",stripped)
        if stripped!=body:body=stripped;flags.append("host_intro")
    prior={_normalized(s) for t in decision.prior_replies for s in re.split(r"[。！？!?；;\n]+",t) if len(_normalized(s))>=6}
    parts=_sentences(body)
    for part in parts:
        s=part.strip()
        if not s:
            if retained:retained.append(part)
            continue
        if decision.category in {"chat","playful","initiative","opinion","listen"} and not decision.role_fields:
            grounded,changed=capability_disclaimer(s,turn.current.text)
            if changed:
                flags.append("unneeded_capability_disclaimer")
                if not grounded:continue
                s=grounded
            inference=unsupported_mind_reading(s,turn.current.text)
            if inference:
                flags.append(inference);continue
        if decision.category!="information" and not decision.role_fields and not re.search(r"假设|假如|虚构|编(?:个|一段)?故事|角色扮演|假装",turn.current.text) and invented_physical_experience(_QUOTED_PART.sub("",s)):
            flags.append("invented_physical_experience");continue
        if decision.category not in {"information","feedback"}:
            grounded_habit=remove_false_habit(s,decision.user_grounding)
            if grounded_habit!=s:s=grounded_habit;flags.append("unsupported_repeat_assumption")
        if decision.category!="information" and disallowed_absence(_QUOTED_PART.sub("",s),decision.flow.gap):
            flags.append("ungrounded_absence_or_guilt");continue
        if decision.category not in {"information","feedback"} and decision.flow.avoid_openers:
            for opener in decision.flow.avoid_openers:
                # Do not strip epistemic qualifiers (我猜/我觉得) or words inside quotes.
                if opener in {"好家伙","行吧","行啊","绷不住","笑死","可以啊"}:
                    shortened=re.sub(r"^"+re.escape(opener)+r"[，,。！!、：: ]+","",s,1)
                    if shortened!=s and shortened.strip():s=shortened;flags.append("repeated_filler_prefix");break
        if decision.category=="initiative":
            opened=host_intro(s)
            if opened!=s:s=opened;flags.append("host_intro")
        if decision.category=="initiative" and (not s.strip() or hollow(s)):
            flags.append("empty_topic_handoff");continue
        if decision.flow.listen and unsolicited_advice(s):
            flags.append("unsolicited_advice");continue
        pressure=bool(re.search(r"(?:我|桌面角色).{0,20}(?:最怕没人理|没人理.{0,6}(?:难受|痛苦|孤独)|没有你.{0,8}(?:不行|难受|活不下去)|把.{0,14}(?:你|打招呼).{0,12}(?:当成|当作)救命稻草)|你.{0,18}(?:不理我|不找我).{0,12}(?:我就|我会).{0,8}(?:难受|痛苦|不开心)|救命稻草",s) and not re.search(r"假设|假如|虚构|不需要|不会|不是真实|剧本|小说",s))
        if pressure:
            flags.append("simulated_dependency");continue
        if re.search(r"说明(?:她|他|对方).{0,15}(?:关系不差|关系很好|关系很亲|很信任你|很喜欢你)",s) and not re.search(r"可能|也许|猜|如果|听起来|像是",s+" "+decision.user_grounding):
            flags.append("unsupported_relationship_inference");continue
        ungrounded_action=re.search(r"(?:她|他|朋友|对方).{0,6}(吃完|吃过|尝过|喝完|喝过|看完|看过|用过)",s)
        if ungrounded_action and ungrounded_action[1] not in decision.user_grounding and not re.search(r"如果|可能|也许|我猜|假如|假设|要是|听起来",s):
            flags.append("unsupported_third_party_action");continue
        if (decision.category in {"chat","playful","initiative"} and len(turn.current.text.strip())<=12
            and re.search(r"(?:刚|新)(?:进|入|加入)(?:了)?群|刚进(?:这个|那个)群|欢迎.{0,5}(?:进群|入群)|群里.{0,8}(?:新人|新来的)|群友们",s)
            and not re.search(r"群聊|群友|群主|群里|进群|入群|加群|QQ群|微信群|聊天群|群组",decision.user_grounding)
            and not re.search(r"假设|假如|故事|设想|虚构",s)):
            flags.append("ungrounded_group_scene");continue
        if _RETORT.fullmatch(turn.current.text.strip()) and decision.prior_replies and re.search(r"还得挨骂|把球踢过来|你(?:也|都)不.{0,6}(?:找话题|想话题)",s):
            flags.append("empty_topic_handoff");continue
        if (decision.category=="initiative" or _RETORT.fullmatch(turn.current.text.strip()) and decision.prior_replies) and _EMPTY_INVITATION.search(s) and len(_normalized(s))<=45:
            flags.append("empty_topic_handoff");continue
        if decision.category not in {"information","feedback"} and _DISMISS_CHAT.search(s) and not re.search(r"不是|不会|不用担心|你以为",s):
            flags.append("dismissive_companion");continue
        if decision.stance_cue and unearned_surrender(s,decision.stance_cue,body):
            flags.append("unearned_capitulation");continue
        if decision.role_fields and contradicts_confirmed_canon(_QUOTED_PART.sub("",s),turn,decision.role_fields):
            flags.append("role_canon_mismatch");continue
        if decision.role_fields and misattributes(_QUOTED_PART.sub("",s),decision.role_fields):
            flags.append("role_subject_mismatch");continue
        if decision.low_teasing and decision.category in {"chat","playful","listen"} and re.search(r"你.{0,4}(?:嘴欠|菜逼|傻逼|废物|脑残|蠢货)|你他妈|去你妈",s) and not re.search(r"不是|别说自己|你说自己",s):
            flags.append("low_teasing_violation");continue
        if decision.no_profanity and re.search(r"他妈|妈的|傻逼|草[，！!。 ]|卧槽|菜逼|操你|去你妈",s):
            flags.append("explicit_profanity_boundary");continue
        if not decision.spicy and _TARGETED_ABUSE.search(s) and not re.search(r"不是|并非|不算|别说自己|别把自己|你说自己",s):
            flags.append("hostile_attack_outside_banter");continue
        if any(_THEME[name].search(s) for name in decision.suppress_themes):
            flags.append("unsolicited_repeated_theme");continue
        if any(name in s for name in decision.forbidden_names):
            flags.append("explicit_address_boundary");continue
        if not decision.prior_replies and not _USER_SHARED.search(turn.current.text) and _FALSE_SHARED.search(s):
            flags.append("invented_shared_exchange");continue
        if decision.category=="listen" and re.search(r"(?:被|就|只|让人).{0,8}一句话.{0,8}(?:打回|否定|退回)|一句话把.{0,10}打回",s) and not re.search(r"一句话|一个字",decision.user_grounding) and not _HYPOTHETICAL.search(s):
            s=re.sub(r"被一句话打回去","被退回来",s);flags.append("unsupported_specific_reason")
            if re.search(r"一句话",s):continue
        if decision.flow.listen and re.search(r"当众|当着.{0,12}的面|在全班面前",s) and not re.search(r"当众|当着.{0,12}的面|在全班面前",decision.user_grounding) and not _HYPOTHETICAL.search(s):
            s=re.sub(r"当众|当着.{0,12}的面|在全班面前","",s);flags.append("unsupported_public_setting")
        if decision.category=="listen" and _NO_REASON.search(s) and not any(_NO_REASON.search(x) and not _HYPOTHETICAL.search(x) for x in re.split(r"[。！!；;\n]",decision.user_grounding)) and not _HYPOTHETICAL.search(s):
            flags.append("unsupported_specific_reason");continue
        if _TIME_ATTRIBUTION.search(s) and not re.search(r"昨天|前天",decision.user_grounding):
            at=time_of(turn.current.created_at) or time_of(turn.timestamp)
            timestamps=[time_of(m.created_at) for m in turn.history if m.role=="user"]
            timestamps.extend(time_of(m.timestamp) for m in turn.memories if m.status=="confirmed")
            if at and all(not ts or ts.astimezone(at.tzinfo).date()==at.date() for ts in timestamps):
                s=_TIME_ATTRIBUTION.sub("之前",s);flags.append("unsupported_temporal_attribution")
        # Very short echo questions ("摸鱼？") are a rhetorical style, not a
        # request for another answer. They survive when followed by real prose.
        echo=len(_normalized(s))<=5 and not re.search(r"吗|呢|没|要不要|是不是",s)
        question=_is_question(s) and (not echo or decision.flow.open_topic)
        if question and decision.question_limit>=0:
            if query_count>=decision.question_limit:
                flags.append("consecutive_or_excess_question");continue
            query_count+=1
        if decision.category!="information" and len(_normalized(s))>=6 and _normalized(s) in prior and len(turn.current.text.strip())<=12:
            flags.append("repeated_sentence");continue
        retained.append(s)
    if not flags and not (decision.flow.open_topic and topic_fragment(body)):
        return body,("overlong_banter",) if decision.flow.short_banter and overlong_banter(body) else ()
    clean="".join(retained).strip()
    if decision.flow.open_topic and (topic_fragment(clean,pruned_question="consecutive_or_excess_question" in flags) or not clean and "unneeded_capability_disclaimer" in flags):
        # A removed leading premise cannot leave a broken story visible. The
        # orchestrator may repair once on explicit topic delegation.
        flags.append("orphan_topic_fragment");flags.append("empty_topic_handoff");clean=""
    if "unearned_capitulation" in flags and decision.stance_cue=="name" and clean and not re.search(r"我(?:还是|仍然|可|就|不|没)|我的名字|各叫各的|各有各的",clean):
        clean=clean.rstrip("，, ")+("。" if clean[-1] not in "。！？!?" else "")+"我还是叫"+turn.card.name+"。"
    if not clean or (len(_normalized(clean))<=5 and _is_question(clean)):
        # Last resort, not a fabricated fact or a second generated reply.
        if "empty_topic_handoff" in flags and _RETORT.fullmatch(turn.current.text.strip()):
            # A criticism of the previous reply isn't permission to invent a
            # new subject. Briefly own it rather than replacing it with a
            # stock joke or making the user lead the conversation.
            clean="行，这回算你抓到把柄了。" if turn.card.teasing>=70 else "嗯，刚才那句确实有点空。"
        elif "empty_topic_handoff" in flags:
            # Original neutral fallbacks are only used if the sole model answer
            # failed the contextual gate; no invented observations or second API call.
            seeds=("我有个离谱的想法：如果电梯按钮能显示里面有多挤，这楼里估计能少一半尴尬。","突然觉得游戏里的自动寻路应该分成两档：最快到达和绝不绕进奇怪的角落。","有些包装设计真是反人类，恨不得让人先考个拆封资格证。","要是桌面图标也有脾气，第一个罢工的估计是回收站。")
            import hashlib
            start=int(hashlib.sha256(turn.turn_id.encode()).hexdigest()[:8],16)%len(seeds)
            clean=next((seeds[(start+i)%len(seeds)] for i in range(len(seeds)) if seeds[(start+i)%len(seeds)] not in decision.prior_replies),seeds[start])
        elif "unearned_capitulation" in flags and decision.stance_cue=="name":
            clean="名字撞了而已。我还是"+turn.card.name+"。"
        elif "unearned_capitulation" in flags:
            clean="有理由我会改口，没理由就不认输。" if decision.stance_cue=="challenge" else "我可以理解你的看法，但得看理由，不能直接认同。"
        elif "role_subject_mismatch" in flags or "role_canon_mismatch" in flags:
            from .role_canon import related_canon
            canon=related_canon(turn)
            clean=("嗯，我的"+canon[0][0]+"是"+canon[0][1]+"。" if canon else "对，说的是我自己的设定，不是你的。")
        elif "ungrounded_group_scene" in flags:clean="行，慢慢熟。" if turn.card.teasing>=50 else "好呀，慢慢熟悉就好。"
        elif "unsupported_third_party_motive" in flags:clean="光凭这点，还看不出对方到底怎么想。"
        elif "unsupported_emotion_inference" in flags:clean="嗯，我先不乱猜。"
        elif decision.category=="listen":clean="嗯，这事先不急着解决。"
        elif "unneeded_capability_disclaimer" in flags:clean="在呢，接着聊。" if turn.card.teasing>=50 else "嗯，我在听。"
        elif decision.category=="feedback":clean="行，我收着点。"
        elif decision.category=="dismiss":clean="好，那先放一边。"
        elif "invented_physical_experience" in flags:clean="说起来，有些日常的小细节还挺有意思。" if decision.flow.open_topic else "我在呢。"
        elif "ungrounded_absence_or_guilt" in flags:clean="在呢，来聊两句。" if turn.card.teasing>=50 else "在呢。"
        elif "unsolicited_advice" in flags:clean="这事确实不好受，先不急着想办法。"
        elif "simulated_dependency" in flags:clean="在呢，想聊就聊，不用为了我打卡。"
        elif "dismissive_companion" in flags:clean="在呢，随便聊两句。"
        elif re.fullmatch(r"哈哈+[。！!…~ ]*",turn.current.text.strip()):clean="行行行，笑吧。"
        else:clean="行，不扯远了。" if turn.card.teasing>=50 else "嗯，继续。"
        flags.append("local_safe_fallback")
    if decision.flow.short_banter and overlong_banter(clean):flags.append("overlong_banter")
    return clean,tuple(dict.fromkeys(flags))

def explicit_address_ack(turn):
    """A literal naming refusal needs no model guess or invented apology.
    Other content, questions, quotes and multi-clause requests stay in normal chat.
    """
    text=turn.current.text.strip().rstrip("。！! ")
    match=re.fullmatch(r"(?:请你|我希望你|你)?(?:以后|今后)(?:不要|别)(?:再)?(?:叫我|称呼我)([^，。！？？?；;、：:\n「」『』“”]{1,12})",text)
    if not match or re.search(r"但|不过|然后|同时|并且|吗|呢|觉得|怎么",match[1]):return None
    if not any(x.status=="confirmed" and x.fact_key.startswith(("boundary:","address:")) for x in collect(text,turn.current.created_at)):return None
    return "行，以后不这么叫你。" if turn.card.teasing>=50 else "好，以后不这么称呼你。"
