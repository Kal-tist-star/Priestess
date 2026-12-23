"""Typed, source-backed memory operations and retrieval intents.

No model calls: this layer labels explicit user facts and makes precise
scope-safe recall queries. Unrecognized or ambiguous language is left to
ordinary dialogue, not silently converted into a memory mutation.
"""
from dataclasses import dataclass
import re

_DAY=r"(?:每周|每星期|周)([一二三四五六日天])"
_RECUR_DAY=r"(?:每周|每星期)([一二三四五六日天])"
_PERIOD=r"(早上|上午|中午|下午|晚上|夜里)?"
_NAME=r"([^，。！？；、：:\n]{1,16})"
_ADDR_POS=re.compile(r"^(?:我(?:现在|以后)?(?:喜欢(?:别人|你)?叫我|希望你叫我)|(?:请|以后请)?叫我)"+_NAME+r"$")
_ADDR_NEG=re.compile(r"^(?:我希望你|请你|你)?(?:以后|今后)(?:别|不要)(?:再)?(?:叫我|称呼我)"+_NAME+r"$")
_ROUTINE=re.compile(r"^我(?:现在|以后)?(不再|不)?"+_RECUR_DAY+_PERIOD+r"(不再|不)?([^。！？；，,]{2,35})$")
_MOVE=re.compile(r"^我(?:现在|以后)?(?:不再|不)"+_RECUR_DAY+_PERIOD+r"([^。！？；，,]{2,35}?)(?:了)?[，,。；;]\s*(?:改成|改到|换成|改为|改在)"+_DAY+_PERIOD+r"(?:了)?$")
_RECALL_NAME=re.compile(r"(?:怎么|如何|怎样|什么)(?:来)?称呼我|(?:以后)?(?:叫我|称呼我)什么|我(?:的)?(?:昵称|名字)(?:是|叫)?什么")
_RECALL_TASTE=re.compile(r"(?:不喜欢|喜欢|爱吃|不爱吃|讨厌)(?:吃|喝)?(?:什么|啥|哪些|哪种)")
_RECALL_ROUTINE=re.compile(r"(?:每周|每星期)[一二三四五六日天].{0,12}(?:什么|干嘛|活动|还做|还练|安排|有没有)")
_RECALL_PROJECT=re.compile(r"(?:我(?:的|那个|之前那个|之前的)?|(?:那个|之前的))[^，。！？；]{0,25}(?:软件|小程序|应用|项目|程序|[Aa][Pp][Pp])")
@dataclass(frozen=True)
class Address:
    name:str
    active:bool
    @property
    def key(self):return "address:"+self.name.casefold()

def address_detail(text):
    t=text.strip(" ！!。")
    for regex,active in ((_ADDR_NEG,False),(_ADDR_POS,True)):
        m=regex.fullmatch(t)
        if m:
            name=m[1].strip().removesuffix("了")
            if name and not re.search(r"吗|呢|觉得|但是|不过|可能|什么|怎么|[？?]|朋友|同学",name):
                return Address(name,active)
    return None

@dataclass(frozen=True)
class Routine:
    day:str
    period:str
    activity:str
    active:bool=True
    previous_day:str=""
    previous_period:str=""
    @property
    def key(self):return "routine:每周"+self.day+self.period+":"+self.activity
    @property
    def previous_key(self):
        return "routine:每周"+self.previous_day+self.previous_period+":"+self.activity if self.previous_day else ""

def _activity(value):
    value=value.strip().removesuffix("了")
    return value if value and not re.search(r"朋友|同学|同事|家人|他|她|取消|没|不|可能|想要|打算|什么|怎么|[？?]",value) else ""

def routine_detail(text):
    t=text.strip(" ！!。")
    m=_MOVE.fullmatch(t)
    if m:
        old_day,old_period,task,new_day,new_period=m.groups()
        task=_activity(task)
        if task:return Routine(new_day.replace("天","日"),new_period or "",task,True,old_day.replace("天","日"),old_period or "")
    m=_ROUTINE.fullmatch(t)
    if m:
        pre,day,period,post,task=m.groups();task=_activity(task)
        if task:return Routine(day.replace("天","日"),period or "",task,not bool(pre or post))
    return None

def query_facets(text):
    # These are requests for known information, not general conversations that
    # happen to mention a domain. Multiple facets can coexist in one turn.
    if not (re.search(r"记得|记不记得|之前|现在|以后|我(?:的|那个)|什么|[？?]",text)):return ()
    found=[]
    if _RECALL_NAME.search(text):found.append("address")
    taste=_RECALL_TASTE.search(text)
    if taste:
        matched=taste.group()
        found.append("drink" if "喝" in matched else "food" if ("吃" in matched) else "taste")
    if _RECALL_ROUTINE.search(text):found.append("routine")
    if _RECALL_PROJECT.search(text) or re.search(r"我那个[^，。！？；]{1,20}(?:能不能|功能|怎么改|支持)",text):found.append("project")
    return tuple(dict.fromkeys(found))

def taste_facet(text):
    if address_detail(text):return ""
    if re.search(r"喜欢(?:吃|喝)|不爱吃|爱吃|讨厌(?:吃|喝)",text):
        return "drink" if re.search(r"(?:喜欢|讨厌)喝",text) else "food"
    if re.search(r"(?:茶|咖啡|果汁|牛奶|饮料|可乐|奶茶)$",text.strip("。！! ")):return "drink"
    return "taste"

def project_facet(text):
    return bool(re.search(r"我(?:刚刚|刚|今天|最近|已经)?(?:做完了?|完成了?|开发完了?|做了|开发了|在搭|在做|正在开发).{1,60}(?:软件|小程序|应用|程序|项目|工具|[Aa][Pp][Pp])",text))

def evidence_facet(text,kind):
    if address_detail(text):return "address"
    if routine_detail(text):return "routine"
    if project_facet(text):return "project"
    if kind in {"preference","fact"} and re.search(r"喜欢|讨厌|爱吃|不爱吃",text) and not re.search(r"叫我|称呼我|叫法|说话|追问",text):
        return taste_facet(text)
    return "other"

def facet_matches(facet,text,kind,stored=""):
    actual=stored or evidence_facet(text,kind)
    return actual in {"food","drink","taste"} if facet=="taste" else actual==facet

def explicit_mutation(text):
    return bool(re.match(r"^(?:请)?记住[：:，, ]*",text) or routine_detail(text) and (routine_detail(text).previous_day or not routine_detail(text).active)
        or address_detail(text) and not address_detail(text).active
        or re.match(r"^(?:不对|刚(?:才)?说错了|你记错了|纠正一下)[，,。！!]",text)
        or re.search(r"我(?:现在|以后)?(?:不再|不)(?:每周|每星期|周).{1,35}(?:改成|改到|换成|改为)",text))
