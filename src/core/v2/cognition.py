"""Bounded turn-local cognition. Model suggestions are not facts or instructions."""
import json, re
from .memory_v21 import Item, NO_RECORD, UNSAFE_SOURCE, sensitive_text, _UNCERTAIN

MARKER="\n<PRIESTESS_META>"
MAX_META=800
GUIDANCE=("优先理解对方话里的具体对象、隐含意思和前文指代，不能只按本轮情绪标签回复。"
          "标签是本地弱线索，若和原话不一致以原话为准。反驳观点要有理由，不要每轮骂人或硬套傲娇。"
          "刚安慰过就别重复类似安慰；对方说没事、换话题或结束时自然跟上。"
          "不假装拥有真实感官、意识或线下经历；说话像角色，不是在扮演心理咨询客服。")
META_GUIDANCE=("正文照常输出；仅在最新用户明确陈述值得长期记住的新事实、习惯或计划时，"
               "可在正文后另起一行写 <PRIESTESS_META> 再接一个 JSON 对象 "
               '{"memory":"最新用户的一整句原文"}。必须逐字引用最新用户自己的完整句子，不概括、不推断、不引用第三方；'
               "无合适内容就不输出标签。模型建议仅供用户核实。")

class ReplyTail:
    """Withhold potential separator across arbitrary SSE chunk boundaries."""
    def __init__(self, sink=None):
        self.sink=sink
        self.pending=""
        self.hidden=False
    def feed(self, chunk):
        if self.hidden:return
        self.pending+=chunk
        i=self.pending.find(MARKER)
        if i>=0:
            self._emit(self.pending[:i]);self.pending="";self.hidden=True;return
        # Keep longest suffix that could begin a separator.
        n=next((n for n in range(min(len(self.pending),len(MARKER)-1),0,-1)
                if self.pending.endswith(MARKER[:n])),0)
        if n:
            self._emit(self.pending[:-n]);self.pending=self.pending[-n:]
        else:
            self._emit(self.pending);self.pending=""
    def _emit(self,text):
        if text and self.sink:self.sink(text)
    def finish(self):
        if not self.hidden and self.pending:
            # A malformed/incomplete metadata marker should not appear in UI.
            if not self.pending.strip().startswith("<PRIESTESS_"):
                self._emit(self.pending)
        self.pending=""

def split_reply(raw):
    if not isinstance(raw,str):return raw,""
    words,sep,tail=raw.partition(MARKER)
    if not sep:return raw,""
    if len(tail)>MAX_META:return words,""
    try:
        obj=json.loads(tail.strip())
        proposal=obj.get("memory","") if isinstance(obj,dict) and set(obj)=={"memory"} else ""
        return words,proposal if isinstance(proposal,str) else ""
    except (ValueError,TypeError):return words,""

def candidate(text, proposal, existing=()):
    """At most one exact complete literal sentence; never automatically confirm."""
    text=text.strip()
    if not (isinstance(proposal,str) and 5<=len(proposal)<=160 and 0<len(text)<=400):return None
    if (NO_RECORD.search(text) or UNSAFE_SOURCE.match(text) or sensitive_text(text) or _UNCERTAIN.search(text)
        or re.search(r'[？?「」『』“”"<>]|忘记|忘掉|删除|不要保存|记错|不是这个意思',text)):
        return None
    # A whole first-person sentence prevents substring extraction from a denial
    # or altering who said a statement. User review is still mandatory.
    if not re.match(r"^我(?:的|在|从|每|平时|一直|最近|是|有|会|打算|通常|习惯|曾|学|用|住|做|喜欢|讨厌|不喜欢)",proposal):
        return None
    clauses=[s.strip() for s in re.split(r"[。！？；;\n]",text) if s.strip()]
    if proposal not in clauses or any(item.text==proposal for item in existing):return None
    if re.search(r"朋友|同学|同事|家人|他说|她说|别人|密码|密钥|验证码|身份证|银行卡",proposal):return None
    return Item(proposal,"fact","unverified")

def continuity_guidance(turn, appraisal):
    """No inferred private facts, no extra provider call."""
    modes={"comfort","listen","stay","gentle_check","support"}
    recent=[m.text for m in turn.history if m.role=="assistant" and m.status=="complete"][-2:]
    if appraisal.mode in modes and recent:
        return "如果前面已回应过同一件事，这轮接新的信息；不要重复同一个安慰句式。"
    if appraisal.mode in {"natural","banter","celebrate"}:
        return "当前可以轻松交流，认真接当下的话；不要把上轮情绪当成现在的事实。"
    return ""
