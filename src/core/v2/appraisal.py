"""Conservative local appraisal. This is not a diagnosis or a long-term fact."""
import re
from .domain import Appraisal, Message

_DISTRESS = re.compile(r"心情(?:很|有点|特别)?(?:不好|低落)|不开心|好难过|很难过|很烦|好烦|有点烦|心累|好累|很累|有点累|太累了|撑不住|被退回|被骂了|失眠|压力(?:好|很|太)?大|想哭|不想说话|很失落|感觉好糟|有点丧|烦死|崩溃|没什么劲|提不起劲|什么都不想做|不太想说话|心里堵得慌")
_LISTEN = re.compile(r"只想(?:吐槽|说说|聊聊|发泄)|让我(?:说完|吐槽)|别(?:给我|帮我)?(?:想办法|出主意|分析|讲道理)|不用(?:给|想|解决)|先听我说|陪我(?:聊聊|说说|难过)")
_CORRECT = re.compile(r"不是[，,]|不对[，,。！!]|说错了|你记错了|其实我(?:不是|没有|不打算|不想|要|喜欢)|改成|以后(?:不要|别)|我没有说过|现在不|我不打算|不想再")
_HELP = re.compile(r"怎么办|怎么做|帮我(?:想|解决|分析|看看|找)|有什么(?:办法|建议)|如何|能不能帮")
_CLOSE = re.compile(r"^(?:晚安|拜拜|再见|先不聊了|我先走了|我(?:先)?去忙了)[呀啦吧。！!~ ]*$")
_POS = re.compile(r"太棒了|好开心|成功了|搞定了|通过了|过了[！!。]|终于(?:做完|完成|修好)|哈哈|笑死")
_TEASE = re.compile(r"笨蛋|傻瓜|又(?:偷懒|摸鱼)|笑死|嘴硬|大肥鱼|你这条鱼|逗你|开玩笑|哈哈")
_THIRD = re.compile(r"^(?:我朋友|朋友|同事|同学|室友|她|他|他们|角色|小说里|电影里)(?:说|觉得|今天|最近|有点|很|好|心情|不)")
_NEGATED = re.compile(r"(?:不是|没有|不觉得|并不)(?:很|特别|那么)?(?:难过|开心|烦|累|低落|失落)|不(?:是|怎么)难过")
_CRISIS = re.compile(r"我(?:想|打算|准备|要)(?:自杀|结束生命|伤害自己)|我(?:不想活了|活不下去了)")
_SHORT = re.compile(r"^(?:嗯+|好吧|行吧|算了|哦+|随便|没事|唉)[。…\. ]*$")
_QUOTED = re.compile(r"^(?:比如|假设|如果|例子|台词|测试|引用)")
def assess(current: Message, history=()) -> Appraisal:
    t=current.text.strip()
    ids=(current.source_id,)
    if _CRISIS.search(t) and not _QUOTED.match(t) and not _THIRD.match(t):
        return Appraisal("distress","high","safety","support",ids,"explicit self-harm statement","concerned")
    # Explicitly requesting a listening ear outranks banter and problem-solving.
    if _LISTEN.search(t) and not _THIRD.match(t) and not _QUOTED.match(t):
        return Appraisal("low","high","listen","listen",ids,"explicit listening preference","concerned")
    if _CORRECT.search(t):
        return Appraisal("unknown","high","correction","acknowledge",ids,"latest correction takes precedence")
    personal = not (_THIRD.match(t) or _QUOTED.match(t))
    if personal and _DISTRESS.search(t) and not _NEGATED.search(t):
        return Appraisal("low","high","help" if _HELP.search(t) else "share",
                          "comfort",ids,"explicit personal distress","concerned")
    if _CLOSE.fullmatch(t):
        return Appraisal("unknown","high","close","close",ids,"clear ending")
    if _HELP.search(t):
        return Appraisal("unknown","high","help","answer",ids,"explicit request")
    if _POS.search(t) and not _DISTRESS.search(t):
        return Appraisal("positive","medium","share","celebrate",ids,"positive lexical evidence","celebrate")
    prior=[m for m in history if m.role=="user" and m.status=="complete" and m.source_id!=current.source_id][-5:]
    # A single short utterance can simply mean agreement. Only cautiously notice a change.
    if _SHORT.fullmatch(t) and len(prior)>=3 and sum(len(m.text)>12 for m in prior)>=3:
        return Appraisal("possibly_low","low","chat","gentle_check",ids+(prior[-1].source_id,),
                          "short reply differs from recent longer turns")
    if _TEASE.search(t):
        return Appraisal("playful","medium","tease","banter",ids,"possible playful context","idle")
    return Appraisal("unknown","low","chat","natural",ids,"no confident affect signal")
