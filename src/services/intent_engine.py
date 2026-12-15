"""意图识别引擎 — 识别用户消息的意图，指导回复策略

意图类型：
  chat    — 闲聊（日常寒暄、无明确目的）
  vent    — 倾诉（发泄情绪、吐槽、抱怨）
  ask     — 求助（要建议、要方案、要帮助）
  share   — 分享（分享经历、见闻、感受）
  tease   — 调侃（开玩笑、互怼、玩梗）
  goodbye — 告别（结束对话的信号）
  comfort — 求安慰（需要情感支持）
  curious — 好奇（问问题、想了解什么）
"""

import re
from typing import Dict
from ..utils.logger import get_logger

logger = get_logger(__name__)


# 意图关键词规则（按优先级排列，先匹配到的优先）
_INTENT_RULES = [
    # 告别（最高优先级，避免误判）
    ("goodbye", {
        "keywords": ["再见", "拜拜", "晚安", "睡了", "下次见", "先走了",
                      "不聊了", "我先去", "挂了", "下了", "去睡了", "晚安啦"],
        "patterns": [r"^(拜|再见|晚安|睡了|下了|挂了)"],
        "weight": 3.0,
    }),
    # 求助
    ("ask", {
        "keywords": ["怎么办", "怎么弄", "怎么搞", "帮帮我", "帮我", "教我",
                      "有没有办法", "怎么解决", "怎么处理", "能帮我吗",
                      "建议", "推荐", "怎么办才好", "不知道怎么办"],
        "patterns": [r"(怎么|怎样|如何).{0,6}(办|弄|搞|解决|处理)",
                     r"(有没有|有没有什么)(办法|方法|建议)"],
        "weight": 2.5,
    }),
    # 倾诉
    ("vent", {
        "keywords": ["好烦", "烦死了", "气死我了", "受不了", "崩溃", "压力大",
                      "太难了", "好累", "心累", "累死了", "不想", "讨厌",
                      "为什么总是", "凭什么", "不公平", "好委屈", "气死了"],
        "patterns": [r"(好|太|真|真他妈|贼).{0,2}(烦|累|气|难|委屈|无语)",
                     r"(受不了|崩溃|炸了|裂开|破防)"],
        "weight": 2.5,
    }),
    # 求安慰
    ("comfort", {
        "keywords": ["难过", "伤心", "哭", "心疼", "失落", "孤独", "寂寞",
                      "不开心", "好难受", "想哭", "委屈", "伤心了",
                      "心里不舒服", "情绪低落", "感觉不好"],
        "patterns": [r"(好|好想?).{0,2}(哭|难过|伤心)",
                     r"(心里|感觉).{0,4}(不舒服|难受|不好|堵)"],
        "weight": 2.5,
    }),
    # 分享
    ("share", {
        "keywords": ["告诉你", "跟你说", "你知道吗", "今天我", "刚才我",
                      "我今天", "我昨天", "我刚", "居然", "竟然", "没想到",
                      "搞笑的是", "笑死", "最离谱的是", "好玩的是"],
        "patterns": [r"(告诉|跟你说|你知道吗|我跟你说)",
                     r"(今天|昨天|刚才|刚刚).{0,8}(我|居然|竟然)"],
        "weight": 2.0,
    }),
    # 调侃
    ("tease", {
        "keywords": ["哈哈", "笑死", "逗你", "开玩笑", "你这", "绝了",
                      "笑不活了", "绷不住了", "乐了", "典", "孝",
                      "6", "666", "nb", "牛逼", "逆天"],
        "patterns": [r"(哈哈|笑死|绷|乐了|6+|哈哈+)",
                     r"(你|这).{0,4}(绝了|离谱|逆天|抽象|典)"],
        "weight": 1.5,
    }),
    # 好奇
    ("curious", {
        "keywords": ["是什么", "什么意思", "为什么", "啥意思", "咋回事",
                      "怎么回事", "真的吗", "真的假的", "是不是",
                      "你觉得", "你认为", "你怎么看", "你呢"],
        "patterns": [r"(什么|啥|怎么|为什么|哪).{0,4}(意思|回事|原因|区别)",
                     r"(你觉得|你认为|你怎么看|你说呢)"],
        "weight": 1.5,
    }),
]

# 明确说出的交谈方式优先于词频。「别给建议」里同样有「建议」。
# 用分句开头限定主语，减少把别人说过的话当成对她的要求的机会。
_CLAUSES = re.compile(r"[，,。.!！?？；;\n]+")
_PREFACE = re.compile(r"^(?:但是|不过|可是|算了|那|还是|现在|其实|这次|今天|就)\s*")
_LISTEN = re.compile(
    r"我?(?:就|只|只是|就是)?想(?:跟你|和你)?(?:吐(?:个|一下)?槽|发(?:个|一下)?牢骚|说(?:两句|会儿|一会儿)|说说$)"
    r"|(?:你?先?(?:别|不用|不要|不需要)|我不(?:想让|需要))(?:你)?(?:再|急着)?"
    r"(?:给(?:我)?(?:什么|任何|一点)?建议|提(?:什么|任何)?建议|支招|分析|出主意|教我|帮我想办法)"
    r"|你?(?:就|只要)?先?听我(?:说|讲|吐槽)"
    r"|你?先?让我(?:把话)?(?:说完|讲完)(?:就好|就行|再说|再回答)?$"
    r"|(?:我)?(?:只想|就想)抱怨(?:两句|一下|一会儿?)"
    r"|(?:你)?(?:先)?陪我(?:难过|安静|待)(?:一会儿?|会儿)"
    r"|我?(?:不是(?:想|要|让)|没(?:有)?(?:想|让))你(?:来)?(?:帮我|给建议|出主意)"
)
_HELP = re.compile(
    r"你?(?:能不能|可不可以|可以|能|请|来)?(?:帮我|给我|替我)(?:看|想|挑|选|改|写|分析|找|拿|出|整理|推荐|讲|说说|提)"
    r"|你?(?:能不能|可不可以|可以|能|请)?给我(?:一句|一段|一版|一个|两句).{0,12}(?:开头|标题|文案|草稿|提纲|回复|说法|改法)"
    r"|我?(?:想|需要)(?:听听)?你(?:帮我|给(?:点|个|我)?建议|出主意)"
    r"|(?:请)?(?:帮我)?把(?:这|那)(?:段|句|份|篇)(?:话|文字|文案|介绍|文章)?(?:润色|改写|翻译|精简|缩短)"
    r"|(?:帮我|替我)(?:定|设|设置)(?:一?个)?.{0,16}(?:提醒|闹钟)"
    r"|(?:有(?:没有|什么)|给(?:点|个))建议|怎么办(?:才好)?|我(?:该|应该)怎么"
)
_CORRECTION = re.compile(
    r"(?:^|[，,。；;\n])\s*(?:说错了|记错了|你(?:听|记|弄|搞)错了|(?:我|你)说的是)"
    r"|(?:^|[，,。；;\n])\s*(?:我说的)?不是[^，,。！？!?\n]{1,24}[，,、 ]+\s*(?:而?是|应该是)"
    r"|(?:[零〇一二两三四五六七八九十\d]+[点号日月]|(?:周|星期)[一二三四五六日天])[^，,。\n]{0,8}[，,]\s*不是"
)
_ACK = re.compile(r"(?:嗯+|好(?:的|啊|呀|吧|嘞)?|可以(?:啊)?|行(?:啊|吧)?|对(?:啊|的)?|是(?:的|啊)?|没错|明白(?:了)?|知道了|收到|ok)[。！!~～\s]*", re.I)
_CLOSING = re.compile(r"(?:你先忙(?:你的)?|那(?:就)?先这样|先聊到这(?:儿|里)?|(?:回头|下次|改天|明天)再聊|晚安|回头见|明天见|下次见)[吧啦呀哦哈啊了。！!~～\s]*$")
_OFFER = re.compile(
    r"(?:要不(?:要)?我|用不用我|需要我|要我)(?:先)?(?:来|帮|替|陪|给|带).{0,32}$"
    r"|我(?:来|可以|帮你|陪你|给你)[^。！？!?\n]{0,32}(?:吗|么|嘛|怎么样|好不好|要不要|[？?])[？?。！!\s]*$"
)
_REFERENCE = re.compile(r"^(?:刚(?:才|刚)(?:的|说的)?)?(?:那个(?:事|时间|安排)?|那件事|这件事)(?:啊|呀)?[，, ]*(?:又|已经|后来|现在)?(?:改|推迟|取消|提前|定|换到)")


# 只看当事人的当下感受，不能把“服务器撑不住了”也判成倾诉。
_DISTRESS = re.compile(
    r"(?:(?:最近|这阵子|这几天|说实话|其实)?我(?:其实|现在|最近|真的?|有点|已经|感觉|一直在){0,4}"
    r"(?:快要?|都快|要)?(?:撑不住|撑不下去|扛不住|扛不下去|崩溃|垮|硬撑)"
    r"|(?:我)?心里(?:挺|特别|有点|好|很|真|总是)?(?:慌|发慌|没底|不安)|感觉快(?:垮|撑不住)了)"
    r"(?:了|的|啊|啦|呢|…)*"
)
_UPDATE = re.compile(
    r"我(?:现在|最近|已经|上个?月|这周|上周|今年|刚)(?:搬(?:到|去|回)|改住|转(?:到|行|岗)?|换(?:了|成)).{1,16}了$"
    r"|(?:早就?|已经)?送人了[，,]\s*现在(?:改)?养.{1,8}$"
)


def _explicit_turn(text: str, previous: str):
    """只让明确的接话关系决定本轮是否开口；一般闲聊沿用原先的意愿判断。"""
    # 取最后一个明确要求，允许在一条消息内自我修正。
    for clause in reversed(_CLAUSES.split(text)):
        clause = _PREFACE.sub("", clause.strip(), count=1)
        if _LISTEN.match(clause):
            return _make_result("vent", 1.0, reply=True)
        if _HELP.match(clause):
            return _make_result("ask", 1.0, reply=True)
    if _CORRECTION.search(text):
        return _make_result("correct", 1.0, reply=True)
    if not text.endswith(("?", "？")):
        if (not re.search(r"(?:他说|她说|别人说|朋友说|同事说)[，,：:]", text)
                and any(_DISTRESS.fullmatch(c.strip()) for c in _CLAUSES.split(text))):
            return _make_result("vent", 1.0, reply=True)
        if _UPDATE.fullmatch(text.rstrip("。！!")):
            return _make_result("share", 1.0, reply=True)
    # 上一轮的夸张比喻有明确呼应时才按接梗处理，不抢普通请求。
    if (re.search(r"坟头|上坟|入土", previous)
            and re.fullmatch(r"那你(?:就)?帮我(?:上[一二两三几]?炷?香|烧点纸)[啊吧。！!]*", text)):
        return _make_result("tease", 1.0, reply=True)
    if previous and _ACK.fullmatch(text):
        if _CLOSING.search(previous.rstrip("？?")):
            return _make_result("goodbye", 1.0, reply=False)
        if "还是" not in previous and _OFFER.search(previous):
            return _make_result("accept", 1.0, reply=True)
        if previous.endswith(("?", "？", "吗", "么", "嘛")):
            return _make_result("answer", 1.0, reply=True)
    if previous and _REFERENCE.search(text):
        return _make_result("reference", 1.0, reply=True)
    return None


def detect_intent(text: str, history: list = None) -> Dict:
    """识别用户消息意图

    Args:
        text: 用户消息
        history: 最近消息历史 (list of {"role": str, "content": str})

    Returns:
        {
            "intent": str,          # 意图类型
            "confidence": float,    # 置信度 0-1
            "strategy": str,        # 建议的回复策略
            "sub_intents": list,    # 次要意图
        }
    """
    if not text or not text.strip():
        return _make_result("chat", 0.5)

    text = text.strip()
    prior = history or []
    if prior and prior[-1].get("role") == "user" and prior[-1]["content"].strip() == text:
        prior = prior[:-1]
    previous = ""
    if prior and prior[-1].get("role") == "assistant":
        previous = prior[-1]["content"].strip()
    explicit = _explicit_turn(text, previous)
    if explicit:
        return explicit
    scores = {}

    for intent, rules in _INTENT_RULES:
        score = 0.0

        # 关键词匹配
        for kw in rules["keywords"]:
            if kw in text:
                score += 1.0
                break

        # 正则匹配
        for pattern in rules.get("patterns", []):
            if re.search(pattern, text):
                score += 1.0
                break

        if score > 0:
            scores[intent] = score * rules["weight"]

    # 上下文修正
    if history:
        scores = _adjust_by_context(scores, history)

    if not scores:
        return _make_result("chat", 0.5)

    # 排序，取最高分
    sorted_intents = sorted(scores.items(), key=lambda x: -x[1])
    primary = sorted_intents[0]
    secondary = [k for k, v in sorted_intents[1:3] if v > 0.5]

    confidence = min(1.0, primary[1] / 3.0)

    return _make_result(primary[0], confidence, secondary)


def _make_result(intent: str, confidence: float, sub_intents: list = None, *, reply=None) -> Dict:
    """构建意图结果"""
    strategies = {
        "chat":    "正常聊天，轻松随意，可以主动延续话题",
        "vent":    "第一句接住对方刚说的具体遭遇，用自己的口吻回应，再留出继续说的空间。按对方主动提到的细节接话，把作息和别的话题留到之后。此刻先听，等对方开口要建议再给。",
        "ask":     "直接交付这轮要的东西，遵守对方指定的长度。要一句能直接用的文字时，整条回复只发那一句成稿。以已给事实为准，未知的对象、数字和期限用有名称的占位符。缺了关键材料才简短问。",
        "share":   "接住对方最在意的一个细节，按你们的交情回应。",
        "tease":   "接梗回怼，不要认真，保持幽默感",
        "goodbye": "自然告别，不要太啰嗦，留个尾巴下次接",
        "comfort": "回应对方此刻在意的事，给他继续说话的空间。",
        "curious": "认真回答，表达自己的看法，可以反问",
        "accept":  "对方答应了你上一句的提议。现在接着做你提出的事。",
        "answer":  "这是对你刚才问题的回应。沿着那个问题继续。",
        "correct": "对方补正了刚才的人、时间或事情。按更正后的说法接下去。",
        "reference": "沿着最近谈及的事情接话。只有两个指代都说得通时，才简短确认对方指哪件事。",
    }
    return {
        "intent": intent,
        "confidence": confidence,
        "strategy": strategies.get(intent, "正常聊天"),
        "sub_intents": sub_intents or [],
        "reply": reply,
    }


def _adjust_by_context(scores: Dict[str, float], history: list) -> Dict[str, float]:
    """基于上下文调整意图分数"""
    if not history:
        return scores

    recent_user = [h["content"] for h in history[-6:] if h.get("role") == "user"]
    if not recent_user:
        return scores

    # 如果最近几轮都是短消息，降低"分享"和"求助"的分数
    avg_len = sum(len(m) for m in recent_user[-3:]) / max(len(recent_user[-3:]), 1)
    if avg_len < 10:
        for intent in ("share", "ask"):
            if intent in scores:
                scores[intent] *= 0.6

    # 如果连续几轮都在聊一个话题，提升"闲聊"的分数
    if len(recent_user) >= 3:
        scores["chat"] = scores.get("chat", 0) + 0.3

    return scores


def intent_to_prompt_hint(result: Dict) -> str:
    """将意图结果转为 prompt 提示（注入到 style_hint 中）"""
    if result["intent"] == "chat":
        return ""  # 闲聊不需要特殊提示

    hint = result.get("strategy", "")
    if hint and result["confidence"] > 0.4:
        return f"\n[意图提示: {hint}]"
    return ""
