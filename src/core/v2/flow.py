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
# Imperatives that turn an emotion disclosure into homework, including a
# preamble followed by a concrete instruction within the same sentence.
_ADVICE_DIAGNOSE=re.compile(r"(?:^|[，,：:])\s*(?:先(?:停一下[，, ]*)?|停一下[，, ]*|不妨|要不)?(?:把.{1,38}(?:说清楚|列出来|整理一下|找出来|拆开|写下来|分析一下|复盘)|(?:说说|告诉我|想想|分析一下|复盘一下).{0,30}(?:卡在|原因|具体|问题|怎么|哪里|哪一步)|(?:我们|咱们)(?:先|来)(?:把|分析|梳理|看看|找找)|(?:先|再)(?:去|来)?(?:检查|排查|考虑|调整|修改|制定|复盘|分析|整理|试试|看看.{0,12}(?:问题|原因|卡在|哪里))).{0,80}")
_BANTER_CUE=re.compile(r"嘴硬|就这|这套|来反驳|别客气|哈哈|你.{0,8}水平|你还不服|你.{0,12}重来|你(?:说的|这话).{0,16}(?:没道理|没.{0,3}道理|重来)|(?:像|和|跟).{0,15}(?:狗|猫).{0,5}(?:名字|同名)")
_BANTER_CONTINUE=re.compile(r"^(?:啧[，, ]*)?(?:重来|不服(?:气)?|就这|你还不服气(?:呢)?|再来|你说的一点道理都没有[，, ]*重来)[。！!？?…~ ]*$")
_SERIOUS=re.compile(r"请解释|详细|论证|证据|严肃|认真说|为什么|怎么解决|代码|算法|技术|推导|数学|证明过程|产品|方案|实际|观点|主张|事实")
_SENSORY_SCENE=re.compile(r"(?:^|[，,。！？；;\n])\s*(?:(?:我)?(?:今天|现在|刚才|刚刚|昨晚|昨天|早上|下午|今晚|此刻)(?:的|我)?[，, ]*)?(?:(?:我(?:这边|这里|身边|眼前)?(?:正|刚|在|也|能|还)?(?:看到|看见|听见|听到|闻到|尝到|摸到|望着|看着)(?!你(?:说|提|发|写)|你的(?:消息|文字)|这(?:张图|段话|句话)|你刚才的(?:话|消息)|这条消息)|(?:窗外|屋外|外面|楼下|街上|我(?:这边|这里|房间里|身边|眼前))[^。！？；;\n]{0,22}(?:光|雨|风|雪|阳光|天色|天气|声音|鸟|车|云|气温|气味)|(?:今天|现在|此刻|刚才|刚刚)(?:的)?(?:阳光|天气|天色|晚霞|月光|雨声|风声|空气|外面)[^。！？；;\n]{0,20}(?:真|很|好|特别|挺|有点|柔和|温暖|冷|热|美|亮)))")
_FALSE_HABIT=re.compile(r"(?:别告诉我|不会|该不会|难道)(?:你)?(?:又是|又在|又吃|又喝|又熬|又去|又用|又没)")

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

def topic_fragment(text, *, pruned_question=False):
    # Ignore purely conversational scene-setting; it is not a topic premise.
    # A new topic whose only premise was removed by the question guard must
    # be repaired, not published as a dangling conclusion.
    t=text.strip()
    preamble=re.compile(r"^(?:(?:行|好|嗯|那|好吧|行吧)[，, ]*)*(?:那(?:就)?|就)?(?:翻篇|换(?:个|一?个)?(?:轻松点的|有趣点的|别的|新话题|话题|轻松的(?:话题)?|别的聊聊)|聊点别的|换一下)(?:吧|了)?[。！!…\n ]+")
    had_preamble=False
    while True:
        rest=preamble.sub("",t,count=1).strip()
        if rest==t:break
        had_preamble=True;t=rest
    if not t:return had_preamble
    if re.match(r"^(?:于是|结果|所以|然后|反正|这(?:个)?(?:设计逻辑|件事|个东西|个问题)|这种(?:做法|设定)|那(?:个|种|件)(?:东西|设计|事))",t):return True
    if (pruned_question or had_preamble) and re.match(r"^(?:当然|不过|但是|而且|话虽如此|这样一来|这么一来|说是这么说|至于(?:这个|那件))",t):return True
    return False

def invented_physical_experience(text):
    # With no tools/sensory evidence, a direct claim about the character's
    # real-world physical activity is unsupported. Marked fantasy is fine.
    # A fictional first sentence does not exempt a later real-world claim.
    clauses=re.split(r"[。！？；;\n]+",text)
    if len(clauses)>1:
        return any(invented_physical_experience(c) for c in clauses if c.strip())
    if re.match(r"^(?:我(?:在|只是)?想象|假如|假设|想象|如果|在虚构|虚构|故事里|要是)",text.strip()):return False
    return bool(_SENSORY_SCENE.search(text) or re.search(r"(?:^|[，。！？！；;\n])\s*(?:我)?(?:今天|刚刚|刚才|昨晚|昨天|早上|下午|路上|前几天)(?:我)?(?:在.{0,14})?(?:路过|走过|散步|出门|逛街|看见|看到|亲眼|闻到|尝到|喝了|吃了|买了|遇见|碰见|去了|坐地铁)",text))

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
    nearby_users=[m.text for m in turn.history if m.role=="user" and m.status=="complete"][-2:]
    # "重来" only extends a genuine recent playful exchange; don't force
    # short banter on technical revisions, debate or requests for evidence.
    playful_continuation=bool(_BANTER_CONTINUE.fullmatch(turn.current.text.strip()) and any(_BANTER_CUE.search(x) for x in nearby_users))
    banter=small and not _SERIOUS.search(turn.current.text) and bool(spicy or stance in {"name","challenge"} or app.mode=="banter" or _BANTER_CUE.search(turn.current.text) or playful_continuation)
    return Flow(open_topic,banter,app.mode in {"listen","comfort","stay","gentle_check"} and app.intent not in {"help","safety"},recent_gap(turn),fresh_seed(turn) if open_topic else "",avoid)

def instruction(flow):
    out=[]
    if flow.open_topic:
        out.append("你现在负责开启一个全新的具体话题，不提旧话题、不把选题还给用户、不出题、不先宣布我要讲。直接说出一个可接的观察、想象或带观点的短句；选题方向（可灵活发挥）："+flow.seed+"。不编真实私人经历。")
    elif flow.short_banter:
        out.append("这是短句互怼，不是辩论赛；一记具体反击即可（通常15—45字），抓一个矛盾或反差，把最有趣的落点放在句尾就收住。不要先表态再解释、列举、证明自己会怼；不要连着几轮只讲同一个旧梗。")
    if flow.listen:out.append("先对实际说出的难处作具体回应，不新增场景或原因；未明确求办法时只陪伴，不把倾诉变成诊断、复盘、二选一或布置作业。可以简短表达关心，不要求对方解释。")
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
    s=text.strip()
    # Preserve a non-directive supportive invitation and statements about
    # what not to demand; quoted examples are not instructions.
    if re.match(r"^(?:不用|不必|不需要|别急着)(?:马上|现在|立刻)?(?:解释|说清楚|好起来|想办法|回答|解决)",s):return False
    return bool(_ADVICE_START.search(s) or _ADVICE_DIAGNOSE.search(s))

def overlong_banter(text):
    """Signal for a bounded model rewrite, never cut arbitrary characters."""
    return len(re.sub(r"\s+","",text))>72 or (len(text)>45 and text.count("\n\n")>=1)

def remove_false_habit(text,user_grounding):
    # A playful suspicion can still be expressed without implying a history
    # of repeated behavior. Preserve explicit evidence of the concrete habit.
    if not _FALSE_HABIT.search(text):return text
    def strip(m):
        rest=m.string[m.end():m.end()+16]
        noun=re.split(r"[，。！？；,!?\n]",rest)[0].strip()
        if noun and noun in user_grounding and re.search(r"又|经常|总是|平时|每次|以前",user_grounding):return m[0]
        return m[0].replace("又","",1)
    return _FALSE_HABIT.sub(strip,text)

