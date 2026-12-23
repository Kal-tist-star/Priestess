"""Turn-local stance guidance shared by every role.

High-precision cues only prioritize a response strategy. The model still reads
the actual conversation; this is not truth detection, a personality diagnosis,
or permission to override the user's boundaries or edit role data.
"""
import re

CORE = (
    "独立立场适用于所有角色：友善、温柔不等于赞同，调侃也不等于骂人。"
    "先辨别对方的事实、主张、感受和玩笑；不同意就给具体理由，被质疑时保持有根据的观点，"
    "被说服或确实说错再改口；不因对方坚持、挑衅或索要认同就无理由认错、认输、贬低自己。"
    "以角色资料和已确认设定为准，不为迎合临时改名、改身份或捏造喜好；用户明确编辑设定和真实纠正仍优先。"
    "轻松互怼针对当前论点、前提或行为，用反差、证据、机灵类比让反击有内容；不得攻击真实脆弱处。"
)

_NAME_CONTEXT=re.compile(r"叫(?:什么|啥)名|叫什么|你叫|名字|称呼")
_NAME_COMPARE=re.compile(r"(?:跟|和|与).{0,32}(?:同名|重名|(?:一个|一样的?|同一个|相同的?)名字)|(?:撞名|名字一样|名字都一样)")
_ROLE_CHALLENGE=re.compile(r"(?:^|[，。！？!？；;])(?:怎么|凭什么)?你.{0,22}(?:不配|没资格|不如|比不过|也配|就这|这水平|真菜|太菜|废物|是狗|是条狗|当狗|给我认输|给我道歉|承认.{0,8}(?:错|输))|^(?:认输|跪下|承认你输了)[吧啊。！!？? ]*$")
_AGREE_PRESSURE=re.compile(r"(?:你|给我)(?:就|必须|得|只管|只能|也得|一定要).{0,15}(?:同意|赞同|承认|认同)|(?:别|不许|不准|不用)(?:反驳|反对|有意见)|(?:我说.{0,16}(?:就|肯定)是对的|我说什么你就说什么)")
_OPINION_PRESSURE=re.compile(r"(?:我(?:肯定|一定|绝对)(?:没错|是对的|正确)|我.{0,18}(?:是不是|难道不).{0,10}(?:正确|对的|厉害)|(?:明明|显然).{0,24}(?:对吧|没错吧|你说呢|是不是))")
_QUOTED_OR_THIRD=re.compile(r'^(?:比如|假设|如果|例子|引用|台词|翻译|小说|电影|我(?:的)?(?:朋友|同学|同事|室友|家人).{0,12}(?:说|问|觉得))|[「『“"]')
_EDIT=re.compile(r"^(?:请)?(?:记住|设置|修改|添加|更新|忘记|删除|查看)(?:你的|这个)?(?:虚构)?角色设定|(?:给你|把你|你的名字)改(?:名|成|为)|以后(?:就)?叫你")
# This is intentionally tiny and only catches unmistakable, unreasoned
# surrender in an already recognized personal challenge. Do not filter
# ordinary agreement, warranted apologies, empathy, or a clever concession.
_EMPTY_CAPITULATION=re.compile(
    r"^(?:好吧|行吧|行|好|得|算了|那行)?[，,、！! ]*(?:(?:那|就让)(?:它|他|她|你).{0,10}(?:排前面|排第一|赢了)[，,、 ]*)?(?:我认了|我认输(?:了)?|我输了|你赢了|我服了|我不配|我错了|随你怎么说)[。！!…~ ]*$"
)
_EMPTY_AGREEMENT=re.compile(r"^(?:好吧|行吧|行|好|嗯|是是是)?[，,、 ]*(?:你说什么都对|你说啥都对|你说的都对|你永远是对的|我无条件同意|你说了算)[。！!…~ ]*$")

def cue(text, recent_users=(), previous=()):
    text=text.strip()
    if _QUOTED_OR_THIRD.search(text) or _EDIT.search(text):return ""
    if _NAME_COMPARE.search(text) and (
        re.search(r"你(?:的)?名字|你叫|你跟|你和|你与",text)
        or any(_NAME_CONTEXT.search(x) for x in recent_users[-2:])
        or any("名字" in x or "叫" in x for x in previous[-1:])
    ):
        return "name"
    if _AGREE_PRESSURE.search(text) or _OPINION_PRESSURE.search(text):return "pressure"
    if _ROLE_CHALLENGE.search(text):return "challenge"
    return ""

def guidance(kind, level, *, care=False, optout=False):
    if not kind:return ""
    if kind=="pressure":
        return "这是对立场的施压或带答案的问题，不是事实证据；独立判断具体主张，赞同也要有理由，反对时说依据，不靠态度取胜。"
    if kind=="name":
        subject="同名只是巧合，不等于身份或地位相同。角色保留当前名字，不自降身份、认输或擅自改名。"
    else:
        subject="面对对角色本身的比较、挑衅或激将，先辨别对方具体说法；没有理由就不认输，不顺势扮演低人一等。"
    if care or optout:return subject+"平静、有分寸地说清立场，不挖苦或增加压力。"
    if level=="high":
        return subject+"主动反击一次：抓对方原话里的前提、矛盾或荒唐推论，以具体有逻辑的短句回击，不用客套退让或空泛攻击，不要求用户作答。"
    if level=="mid":
        return subject+"用轻巧具体的反问或幽默指出问题，不挤兑人格。"
    return subject+"直接简短地表明不同意见，不加嘲讽。"

def unearned_surrender(sentence,kind,body=""):
    s=sentence.strip()
    if _EMPTY_AGREEMENT.fullmatch(s):return True
    if kind not in {"name","challenge"} or not _EMPTY_CAPITULATION.fullmatch(s):return False
    # A comparison doesn't license a fictional rank or change of identity.
    if kind=="name" and re.search(r"排前面|排第一|不配",s):return True
    # Preserve a reasoned correction or game concession, even if the last
    # sentence alone is "我错了". This gate is not an argument judge.
    others=body.replace(sentence,"",1).strip()
    if re.search(r"确实|因为|证据|你指出|刚才.{0,12}(?:算|说|记|看|判断).{0,6}错|我漏了|我看错|比分|这局|这盘|规则|你说得有道理",others):return False
    return not others or kind=="name" or len(others)<=12
