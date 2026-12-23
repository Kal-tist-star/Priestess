"""Bounded conversational cues, not a diagnosis or a permanent user profile.

Rules prioritize the user's actual request. Uncertain cues guide the model, do
not decide what a person feels and never become a confirmed memory.
"""
import re
from datetime import datetime
from .domain import Appraisal, Message

_DISTRESS = re.compile(r"心情(?:很|有点|特别)?(?:不好|低落)|不开心|开心不起来|(?:好|很|有点|太|今天|最近|现在|我|真|真的|挺)难过|很烦|好烦|有点烦|心累|好累|很累|有点累|太累了|撑不住|被退回|被骂了|失眠|压力(?:好|很|太)?大|想哭|不想说话|很失落|感觉好糟|有点丧|烦死|崩溃|没什么劲|提不起劲|什么都不想(?:做|干)|不太想说话|心里堵得慌|有点紧张|很紧张|好委屈|很委屈|心里难受|有点难受|很难受|挺难受|特别难受|没人理解我|感觉很孤单")
_SUBTLE = re.compile(r"又没(?:过|成|做好)|又失败了|白忙(?:了|活)|搞不动了|没什么好说的|突然不想说了|其实也没什么|也许我不行吧|感觉自己(?:今天|最近)?(?:好|很|有点)?(?:废|没用)|我(?:真|好|很)没用|我是不是(?:很|好)?没用|算了[。…\. ]*$|唉[。…\. ]*$|随便吧[。…\. ]*$")
_LISTEN = re.compile(r"只想(?:吐槽|说说|聊聊|发泄)|让我(?:说完|吐槽)|别(?:给我|帮我)?(?:想办法|出主意|分析|讲道理|建议)|不用(?:给|想|解决)|先听我说|陪我(?:聊聊|说说|难过)|不要(?:再)?(?:讲道理|分析|给(?:我)?建议)")
_SPACE = re.compile(r"(?:别(?:再)?|不要(?:再)?|不用(?:再)?)(?:追问|问我|问了|提这件事|提了|安慰我|继续问)|(?:别再问|不想再提|不想聊这个|到此为止|让我(?:一个人|自己)(?:静静|待会|待一会)|想一个人(?:静静|待会))")
_CORRECT = re.compile(r"不是[，,]|不对[，,。！!]|说错了|你记错了|其实我(?:不是|没有|不打算|不想|要|喜欢)|改成|以后(?:不要|别)|我没有说过|现在不|我不打算|不想再|我不是这个意思|你误会了")
_HELP = re.compile(r"怎么办|怎么(?:做|办|解决|修|改|处理|写|弄)|帮我(?:想|解决|分析|看看|找|改|写|检查)|有什么(?:办法|建议)|如何|能不能帮|给我(?:一个|点)?建议")
_CLOSE = re.compile(r"^(?:晚安|拜拜|再见|先不聊了|我先走了|我(?:先)?去忙了|我(?:先)?去睡了)[呀啦吧。！!~ ]*$")
_POS = re.compile(r"太棒了|好开心|成功了|搞定了|通过了|过了[！!。]|终于(?:做完|完成|修好)|哈哈|笑死|太好了|我做到了")
_TEASE = re.compile(r"笨蛋|傻瓜|又(?:偷懒|摸鱼)|笑死|嘴硬|大肥鱼|你这条鱼|逗你|开玩笑|哈哈|互怼|开喷|你.{0,4}(?:真菜|菜得|太菜)|破AI|你倒是证明")
_THIRD = re.compile(r"^(?:我(?:的)?朋友|朋友|同事|同学|室友|她|他|他们|角色|小说里|电影里|我(?:的)?同学)(?:说|觉得|今天|最近|有点|很|好|心情|不|跟我说|告诉我|遇到|被|失眠|想哭|撑不住)")
_QUOTED = re.compile(r"^(?:比如|假设|如果|例子|台词|测试|引用|小说|电影|写一句|翻译|分析(?:这句|这段)|这句话)")
_QUOTE_SPAN = re.compile(r'“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|"[^"\n]*"')
_NEGATED = re.compile(r"(?:不是|没有|并非|不觉得|并不|不再|不怎么|一点也不|没那么|不太)(?:很|特别|那么|真的)?(?:难过|难受|开心|烦|累|低落|失落|想哭|心累|害怕|委屈|想死|不想活|不开心)")
_CRISIS = re.compile(r"(?:我(?:真的|现在|可能|已经)?(?:想|打算|准备|要|可能会)(?:自杀|结束生命|伤害自己|死(?:了|掉)?|轻生)|(?:我)?(?:不想活了|活不下去了|想结束自己的生命))")
_SHORT = re.compile(r"^(?:嗯+|好吧|行吧|好|哦+|没事|知道了|谢谢)[。…\. !！~]*$")
_CHECK = re.compile(r"^(?:算了|唉+|随便(?:吧)?|不想说了|没什么好说的)[。…\. !！~]*$")
_STAY = re.compile(r"^(?:嗯+|好吧|没事|不知道|不知道怎么说|说不出来|抱抱|想抱抱|陪陪我|陪我一会儿|先这样吧|有点吧)[。…\. !！~]*$")
_RECOVERY = re.compile(r"(?:好多了|好些了|没事了|已经解决|不难过了|心情(?:恢复|好多了)|现在(?:没事|挺好)|不用担心|已经过去了)")
_SWITCH = re.compile(r"^(?:换个话题|说点别的|不聊这个|我们聊点别的|(?:对了|另外|话说)[，,：: ])")
_FOLLOWUP_REFUSAL = re.compile(r"别再问|别问了|别问我|不要问我|不用问我|不要再问|不用再问|(?:别|不要|不用)(?:再)?(?:回访|跟进)|不想再提|到此为止|不要再提|别追问|别提这件事|别再提|不想聊这个")
_IMMEDIATE_PERSONAL = re.compile(r"^(?:但(?:是)?|不过|而|其实|至于)\s*我(?:自己)?")

def _clauses(text):
    """Ignore quoted text, hypothetical opening, and most third-person clauses.
    A contrast explicitly returning to 'I' is still eligible."""
    if _QUOTED.match(text):
        return []
    parts=[x.strip() for x in re.split(r"[，,。！？!?；;\n]+",_QUOTE_SPAN.sub("",text)) if x.strip()]
    if not parts:
        return []
    if _THIRD.match(parts[0]):
        return [p for p in parts[1:] if _IMMEDIATE_PERSONAL.match(p)]
    return [p for p in parts if not _THIRD.match(p) and not _QUOTED.match(p)]

def _hits(text, pattern):
    # Negation is handled per clause, so "没那么累，但很难过" is not lost.
    return any(pattern.search(p) and not _NEGATED.search(p) for p in _clauses(text))

def followup_refused(text):
    return any(_FOLLOWUP_REFUSAL.search(p) for p in _clauses(text))

def _recent(current, item):
    if not current.created_at:
        return True  # isolated synthetic/legacy caller without timestamps
    try:
        age=(datetime.fromisoformat(current.created_at)-datetime.fromisoformat(item.created_at)).total_seconds()
        return 0 <= age <= 1800
    except (ValueError,TypeError):
        return False

def assess(current: Message, history=()) -> Appraisal:
    t=current.text.strip()
    ids=(current.source_id,)
    prior=[m for m in history if m.role=="user" and m.status=="complete" and m.source_id!=current.source_id and _recent(current,m)][-5:]
    personal=_clauses(t)
    # Only local evidence; current user correction or request always takes priority.
    if _hits(t,_CRISIS):
        return Appraisal("distress","high","safety","support",ids,"explicit safety concern","concerned")
    if _CLOSE.fullmatch(t):
        return Appraisal("unknown","high","close","close",ids,"clear ending")
    if any(_SPACE.search(p) for p in personal) or followup_refused(t):
        return Appraisal("unknown","high","space","space",ids,"explicit boundary")
    if any(_LISTEN.search(p) for p in personal):
        return Appraisal("unknown","high","listen","listen",ids,"explicit listening preference","concerned")
    if personal and _CORRECT.search(_QUOTE_SPAN.sub("",t)) and not _hits(t,_DISTRESS):
        return Appraisal("unknown","high","correction","acknowledge",ids,"latest correction takes precedence")
    if personal and _RECOVERY.search(t) and not _hits(t,_DISTRESS):
        return Appraisal("improving","medium","share","recovered",ids,"user reports improvement")
    if _hits(t,_DISTRESS):
        return Appraisal("low","high","help" if _HELP.search(t) else "share",
                         "comfort",ids,"explicit personal difficulty","concerned")
    if _HELP.search(t):
        return Appraisal("unknown","high","help","answer",ids,"explicit request")
    if _SWITCH.match(t):
        return Appraisal("unknown","medium","chat","natural",ids,"user changes topic")
    # Continue an immediately preceding, explicit difficulty without reopening it.
    last=prior[-1] if prior else None
    if last and _STAY.fullmatch(t) and _hits(last.text,_DISTRESS):
        return Appraisal("possibly_low","low","chat","stay",ids+(last.source_id,),
                         "brief continuation after explicit difficulty","concerned")
    if _hits(t,_SUBTLE) and not _hits(t,_DISTRESS):
        # A concrete setback is a stronger clue than a standalone sigh, never high certainty.
        if _CHECK.fullmatch(t):
            if last and (_hits(last.text,_DISTRESS) or _hits(last.text,_SUBTLE)):
                return Appraisal("possibly_low","low","chat","gentle_check",ids+(last.source_id,),"sigh after related difficulty")
            if len(prior)>=3 and sum(len(m.text)>12 for m in prior)>=3:
                return Appraisal("possibly_low","low","chat","gentle_check",ids+(last.source_id,),"sigh and change in conversational rhythm")
            return Appraisal("unknown","low","chat","natural",ids,"isolated ambiguous cue")
        return Appraisal("possibly_low","low","share","gentle_check",ids,"concrete setback or uncertain cue")
    # '嗯/好/谢谢' after long messages are commonly ordinary acknowledgement.
    if _SHORT.fullmatch(t):
        return Appraisal("unknown","low","chat","natural",ids,"ordinary brief acknowledgement")
    if personal and _POS.search(t) and not _DISTRESS.search(t) and not re.fullmatch(r"哈哈+|笑死[了啊]?[！!。 ]*",t):
        return Appraisal("positive","medium","share","celebrate",ids,"positive lexical evidence","celebrate")
    if personal and _TEASE.search(t):
        return Appraisal("playful","medium","tease","banter",ids,"possible playful context","idle")
    return Appraisal("unknown","low","chat","natural",ids,"no confident affect signal")
