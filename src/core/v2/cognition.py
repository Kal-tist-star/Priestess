"""Bounded turn-local cognition. Model suggestions are not facts or instructions."""
import json, re
from .memory_v21 import Item, NO_RECORD, UNSAFE_SOURCE, sensitive_text, _UNCERTAIN

MARKER="\n<PRIESTESS_META>"
MAX_META=800
GUIDANCE=("优先理解对方话里的具体对象、隐含意思和前文指代，不能只按本轮情绪标签回复。"
          "标签是本地弱线索，若和原话不一致以原话为准。反驳观点要有理由，不要每轮骂人或硬套傲娇。"
          "刚安慰过就别重复类似安慰；对方说没事、换话题或结束时自然跟上。默认用陈述句收尾，不连续问问题，不把分享变成问卷；用户没求建议时少讲道理。不要编造昨天、上周等时间。"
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
    if recent and re.search(r'[？?]|(?:吗|没|呢|吧)$',recent[-1].strip().rstrip('。！？!')) and appraisal.intent not in {'help','safety'}:
        return '上轮已经追问过；本轮优先陈述式接话，不要再用问句收尾，也不要罗列选项。'
    if appraisal.mode in modes and recent:
        return "如果前面已回应过同一件事，这轮接新的信息；不要重复同一个安慰句式。"
    if appraisal.mode in {"natural","banter","celebrate"}:
        return "当前可以轻松交流，认真接当下的话；不要把上轮情绪当成现在的事实。"
    return ""

# Explicit topic boundary, distinct from casual "对了" transitions. The
# optional material following the punctuation begins a new thread.
_TOPIC_CUT=re.compile(r"^(?:(?:算了|算啦|那算了)[，,。！!；;：:\s]+)?(?:先)?(?:不聊这个(?:了)?|不聊这件事(?:了)?|不想(?:再)?聊这个|换个话题|不提这个(?:了)?|说点别的)[，,。！!；;：:\s]*(.*)$",re.S)
def topic_cut(text):
    from .flow import explicit_open_topic
    if explicit_open_topic(text):return ""
    m=_TOPIC_CUT.match(text.strip())
    return m[1].strip() if m else None

def boundary_reply(text, card):
    """Explicit request to stop talking/comforting is enforced locally."""
    if re.search(r"陪我(?:待|坐|安静|静静|一会|会儿|待一会|呆)(?:会儿|一会儿)?",text):
        return "行，不问了。我就在这儿，陪你待会儿。" if card.teasing>=50 else "好，不追问了。陪你安静待会儿。"
    if re.search(r"陪我(?:说|聊)(?:两句|会儿|一会儿|聊天)?",text):
        return "行 不劝了，随便聊两句。" if card.teasing>=50 else "好，我们随便聊聊。"
    return "行，不提了。" if card.teasing>=50 else "好，不再提了。"

def role_reality_reply(text,card):
    """Precise direct questions about actual sentience/absence; ordinary
    fantasy or roleplay isn't interrupted by a canned disclaimer."""
    if re.search(r"^(?:假如|假设|比如|写一段|角色设定)",text):return None
    explicit_truth=bool(re.search(r"你.{0,10}(?:真的|说实话|实际|现实).{0,18}(?:难受|孤单|孤独|想我|不开心|有感情|有意识|没人理|没人陪|没人在)|你.{0,12}(?:没人理|没人在|没人陪|不找你).{0,12}(?:会不会|会|难受|孤单|不开心|生气)",text))
    absence=bool(re.search(r"(?:我.{0,10}(?:不找你|不理你|不来|没找你)|几天不找你).{0,16}(?:会不会|会|不开心|生气|难受|想我|孤独)",text))
    if not (explicit_truth or absence):return None
    if absence:
        return "你几天没来也没关系，忙你的。回来想聊，我照样接话；我不会真的因为你不在而难过。"
    return ("不会真的难受。我是虚拟伙伴，角色里的惦记是模拟表达，你想聊就来，不欠我打卡。" if card.teasing>=50
            else "我不会真实感到孤独或难过；我是虚拟伙伴。你可以按自己的节奏回来聊天。")
