"""Conservative on-device memory candidates, not an emotion diagnosis or model inference."""
from dataclasses import dataclass
import re
@dataclass(frozen=True)
class Candidate:
    text: str
    kind: str
    status: str
    fact_key: str=""
    sensitive: bool=False
_SENSITIVE=re.compile(r"密码|密钥|API\s*key|身份证|银行卡|手机号|住址|病历|诊断|药物|性取向|信用卡|验证码|私密",re.I)
_UNCERTAIN=re.compile(r"可能|也许|大概|好像|假设|如果|比如|不确定|猜|听说")
_QUOTED=re.compile(r"^(?:别人|朋友|同事|室友|同学|她|他|角色|小说|电影|引用|测试)")
def extract(text):
    text=text.strip()
    if not text or len(text)>400 or _QUOTED.match(text) or re.search(r"[？?]",text):return []
    explicit=re.fullmatch(r"(?:请)?记住[：:，, ]*(.+)",text)
    if explicit:
        value=explicit.group(1).strip()
        if not value:return []
        sensitive=bool(_SENSITIVE.search(value))
        return [Candidate(value,"fact","unverified" if sensitive or _UNCERTAIN.search(value) else "confirmed",
                          sensitive=sensitive)]
    # Treat explicit personal tastes as long-term; never infer from a one-time plan or emotional cue.
    pref=re.fullmatch(r"我(?:以后|现在|一直|平时)?(很喜欢|喜欢|不喜欢|讨厌|最喜欢|不爱|爱吃|不爱吃)([^。！？；，,]{1,40})[。！!]?",text)
    if pref:
        target=pref.group(2).strip()
        if not target or _UNCERTAIN.search(text) or _SENSITIVE.search(text):return []
        return [Candidate(text,"preference","confirmed","preference:"+target.casefold())]
    fact=re.fullmatch(r"我(?:现在|目前|以后)(住在|在读|在学|在|就读于)([^。！？；，,]{1,45})[。！!]?",text)
    if fact and not _UNCERTAIN.search(text):
        return [Candidate(text,"fact","unverified","current:"+fact.group(1),bool(_SENSITIVE.search(text) or fact.group(1)=="住在"))]
    event=re.fullmatch(r"我(?:今天|昨天|明天|后天|下周)(?:要|准备|有|参加|完成|通过|提交|结束)([^。！？；，,]{2,80})[。！!]?",text)
    if event and not _SENSITIVE.search(text):
        return [Candidate(text,"episode","unverified")]
    return []
