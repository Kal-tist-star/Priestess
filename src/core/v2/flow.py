"""Conversation flow policy, separate from character voice and memory.

The local planner identifies explicit high-precision conversational acts and
recent interaction evidence. The language model interprets the actual meaning;
no guessed durable emotion, facts, hidden biography, or external data.
"""
from dataclasses import dataclass
from datetime import timedelta
import hashlib,re
from .memory_v21 import time_of

# A request to stop a subject is not always a request to stop chatting.
_OPEN=re.compile(r"^(?:(?:其实)?我(?:现在)?(?:好(?:多|些|很多)了|没事了|心情好多了|缓过来了)[，,。！! ]+|(?:那|好吧|行吧|算了|那就)[，,。！! ]*)?(?:先)?(?:换(?:个|一个|下)?话题(?:吧|了)?|聊点别的(?:吧)?|说点别的(?:吧)?|我们聊点别的(?:吧)?)[。！!？?… ]*$")
_DELEGATE=re.compile(r"^(?:(?:那|别让我(?:来)?(?:挑|选)(?:话题)?)[，, ]*)?(?:(?:你(?:来|先|主动)?|给我)?(?:讲|聊|说|找|抛|挑)(?:个|一个|点|些)?(?:有意思的(?:事|东西|话题)?|新话题|好玩的(?:事|东西)?|有趣的(?:事|话题|东西)?)|话题你来挑|你来(?:开|起)(?:个|一个)头|你自己先讲)(?:吧|啊|呗)?(?:[，,。！! ]*(?:我(?:也)?不知道(?:聊(?:啥|什么))?|别给我出题|别像采访一样))?[。！!？?… ]*$")
_THIRD=re.compile(r'^(?:假设|比如|引用|翻译|例子|我(?:的)?(?:朋友|同学|同事|室友|家人).{0,12}(?:说|问))|[「『“"]')
_NO_MORE_QUESTIONS=re.compile(r"(?:别|不要|不用|不必)(?:再|总|老|一直|频繁|每次)?(?:是)?(?:问我|追问|问问题)|不想被(?:问|追问)")
# A new topic should contain a thought, not a handoff or activity demand.
_HOLLOW=re.compile(r"^(?:(?:行|好|那|嗯|可以|没事|随你|不知道就)[，,。！!… ]*)*(?:随便(?:聊|说|扯)(?:吧|呗|两句)?|你(?:想|说|来|挑|找).{0,10}(?:聊|话题|什么|哪块)|(?:想|有事|有话).{0,12}(?:再说|再聊|开口|来找)|我(?:也)?没(?:啥|什么)(?:新鲜事|话题)|我(?:就)?(?:跟着|听着|等你)|那(?:就)?换(?:吧|个话题)?|换一个(?:吧)?|聊点(?:什么|啥)|不知道聊(?:什么|啥))[。！!？?… ]*$")
_HOST=re.compile(r"^(?:那[，, ]*)?(?:我(?:来|先|就)?(?:抛|开|找|出|讲)(?:个|一个|道|点)[：:，, ]*(?:新?话题|题|故事|问题)|我说个刚想到的)[：:，, ]*")
_ABSENCE=re.compile(r"好久没(?:聊|见|说话|联系)|久违了|好几天没(?:聊|见|说话)|这么久没(?:聊|见|说话)|(?:终于|总算)(?:又)?(?:想起|记起).{0,12}(?:我|这儿|这里|还有)|(?:我|这儿|这里).{0,8}(?:还是|还有|是个|有个)活人")
_ADVICE_START=re.compile(r"^(?:不过[，, ]*)?(?:你(?:可以|应该|最好|得|需要|不妨)|先别急着|先把|建议你|我建议|不如先|试着|要不先|等.{0,12}再.{0,8}(?:复盘|改|想|解决))")
_OPENERS=("好家伙","行吧","行啊","那就","我猜你","我猜","我觉得","其实","说实话","嗯","可以啊","绷不住","笑死")
# Seeds are topic domains, not canned utterances or invented experiences.
_SEEDS=(
    ("生活中费解的小设计",("设计","界面","按钮","软件","操作")),
    ("游戏里有趣的反常规则",("游戏","玩家","关卡")),
    ("语言和网络梗里的反差",("网络","梗","词语","口头禅")),
    ("声音、音乐或旋律的趣味",("音乐","声音","旋律","歌曲")),
    ("生活物件的奇怪用途",("生活物件","物品","包装")),
    ("假想城市中的交通小点子",("交通","城市","地铁","公交")),
    ("天气与自然现象的一个观察角度",("雨","风","天气","云")),
    ("小型虚构世界的有趣规则",("虚构","世界","奇怪规则")),
    ("日常食物口味的有趣比较",("食物","做饭","茶","咖啡","吃")),
    ("书籍、电影与故事的趣味取舍",("书","电影","故事","剧情")),
)
def explicit_open_topic(text):
    t=text.strip()
    return bool(not _THIRD.search(t) and (_OPEN.fullmatch(t) or _DELEGATE.fullmatch(t)))

def no_more_questions(text):
    return bool(not _THIRD.search(text.strip()) and _NO_MORE_QUESTIONS.search(text))

def continue_without_questions(text):
    t=text.strip()
    return bool(no_more_questions(t) and re.search(r"(?:接着|继续|往下)(?:讲|说|聊)|(?:讲|说|聊)下去",t)
                and not re.search(r"别再说|不要再说|不想聊|不聊了|到此为止|让我静静|不要继续",t))

def topic_fragment(text):
    # A standalone new thought must have its own subject. These leading
    # references are almost always missing a premise when the filter removed
    # the introductory sentence. Do not treat normal "这个世界..." as an error.
    return bool(re.match(r"^(?:于是|结果|所以|然后|反正|这(?:个)?(?:设计逻辑|件事|个东西|个问题)|这种(?:做法|设定)|那(?:个|种|件)(?:东西|设计|事))",text.strip()))

def invented_physical_experience(text):
    # With no tools/sensory evidence, a direct claim about the character's
    # real-world physical activity is unsupported. Marked fantasy is fine.
    if re.search(r"假如|假设|想象|如果|虚构|故事里|要是",text):return False
    return bool(re.search(r"(?:^|[，。！？！；;\n])\s*(?:我)?(?:今天|刚刚|刚才|昨晚|昨天|早上|下午|路上|前几天)(?:我)?(?:在.{0,14})?(?:路过|走过|散步|出门|逛街|看见|看到|亲眼|闻到|尝到|喝了|吃了|买了|遇见|碰见|去了|坐地铁)",text))

def recent_gap(turn):
    at=time_of(turn.current.created_at) or time_of(turn.timestamp)
    previous=[time_of(m.created_at) for m in turn.history if m.role=="user" and m.status=="complete"]
    previous=[t for t in previous if t is not None and at and t<=at]
    if not previous:return "unknown"
    elapsed=at-max(previous)
    if elapsed<timedelta(hours=2):return "recent"
    if elapsed<timedelta(days=1):return "today"
    if elapsed<timedelta(days=3):return "days"
    return "long"

def fresh_seed(turn):
    recent="\n".join(m.text for m in turn.history[-12:] if m.status=="complete")
    options=[a for a,words in _SEEDS if not any(w in recent for w in words)]
    # Existing role-specific interests can inspire a fresh domain only if not
    # mentioned recently, not by injecting user memories into a new topic.
    options=[x for x in turn.role_interests if x and x not in recent]+options
    options=options or [a for a,_ in _SEEDS]
    return options[int(hashlib.sha256(turn.turn_id.encode()).hexdigest()[:8],16)%len(options)]

@dataclass(frozen=True)
class Flow:
    open_topic: bool=False
    short_banter: bool=False
    listen: bool=False
    gap: str="unknown"
    seed: str=""
    avoid_openers: tuple[str,...]=()

def plan(turn,app,*,open_topic=False,stance="",spicy=False):
    recent=[m.text.strip() for m in turn.history if m.role=="assistant" and m.status=="complete"][-6:]
    avoid=tuple(x for x in _OPENERS if sum(s.startswith(x) for s in recent)>=2)
    # Routine short playful turns favor a single pointed response, while real
    # debate/help may need longer explanation. Do not force a char limit.
    small=len(turn.current.text.strip())<=42 and app.mode in {"natural","banter","celebrate"} and app.intent not in {"help","safety","correction"}
    banter=small and bool(spicy or stance in {"name","challenge"} or app.mode=="banter" or re.search(r"嘴硬|就这|这套|来反驳|别客气|哈哈|你.{0,8}水平",turn.current.text))
    return Flow(open_topic,banter,app.mode in {"listen","comfort","stay","gentle_check"} and app.intent not in {"help","safety"},recent_gap(turn),fresh_seed(turn) if open_topic else "",avoid)

def instruction(flow):
    out=[]
    if flow.open_topic:
        out.append("你现在负责开启一个全新的具体话题，不提旧话题、不把选题还给用户、不出题、不先宣布我要讲。直接说出一个可接的观察、想象或带观点的短句；选题方向（可灵活发挥）："+flow.seed+"。不编真实私人经历。")
    elif flow.short_banter:
        out.append("这是短句互怼，不是辩论赛；一记具体反击即可，通常一两句（约15—55字），不逐句追责、不拉旧梗、不要长段复盘或解释自己有多会怼。")
    if flow.listen:out.append("先对实际说出的难处作具体回应，不新增场景或原因；未明确求办法时不要主动布置行动或复盘。")
    if flow.avoid_openers:out.append("近几轮重复开场："+ "、".join(flow.avoid_openers)+"。这轮直接说内容或自然换一种表达，不强行换成另一个口癖。")
    if flow.gap in {"recent","today"}:out.append("刚有过交流，不说好久没见/终于想起我；不要让对方为来聊天负责任。")
    elif flow.gap=="unknown":out.append("未知间隔，不自称久别、等了很久或被遗忘。")
    return "".join(out)

def disallowed_absence(text,gap):
    if re.search(r"假设|假如|小说|剧本|引用|假装",text):return False
    m=_ABSENCE.search(text)
    if not m:return False
    phrase=m[0]
    return gap!="long" or bool(re.search(r"想起|记起|活人",phrase))

def hollow(text):
    t=text.strip()
    return bool(_HOLLOW.fullmatch(t) or re.fullmatch(r"(?:那)?你(?:说|想|挑|决定)(?:要)?聊(?:哪块|什么|啥|哪个话题)[，,、 ]*(?:我(?:就)?(?:跟着|听着|陪你|接着聊))?[。！!？?… ]*",t) or re.fullmatch(r"(?:好的?|好吧|行(?:吧|啊)?|嗯+|可以|没问题|换吧|那就换|随你)[。！!…~ ]*",t))

def host_intro(text):
    return _HOST.sub("",text,1)

def unsolicited_advice(text):
    return bool(_ADVICE_START.search(text.strip()))
