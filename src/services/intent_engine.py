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
from typing import Dict, Tuple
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

# 闲聊是兜底，不设关键词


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


def _make_result(intent: str, confidence: float, sub_intents: list = None) -> Dict:
    """构建意图结果"""
    strategies = {
        "chat":    "正常聊天，轻松随意，可以主动延续话题",
        "vent":    "认真倾听，不要急着给建议，先认同他的感受，共情为主",
        "ask":     "给出具体建议或方案，实在不确定就说不知道",
        "share":   "积极回应，追问细节，表现出兴趣",
        "tease":   "接梗回怼，不要认真，保持幽默感",
        "goodbye": "自然告别，不要太啰嗦，留个尾巴下次接",
        "comfort": "温柔安慰，不要说教，让他感受到关心",
        "curious": "认真回答，表达自己的看法，可以反问",
    }
    return {
        "intent": intent,
        "confidence": confidence,
        "strategy": strategies.get(intent, "正常聊天"),
        "sub_intents": sub_intents or [],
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

    hints = {
        "vent": "用户在发泄情绪。先共情，说'确实''我懂'之类的话。不要急着给建议。",
        "ask": "用户在求助。如果知道答案就给具体建议，不知道就说不知道。",
        "share": "用户在分享经历。追问细节，表现出兴趣，比如'然后呢''真的吗'。",
        "tease": "用户在调侃/玩梗。接梗回怼，保持轻松幽默。",
        "goodbye": "用户在告别。简短自然地告别，比如'嗯''拜'。",
        "comfort": "用户需要安慰。温柔关心，不要说教，比如'抱抱''心疼'。",
        "curious": "用户在问问题。认真回答，表达自己的看法。",
    }
    hint = hints.get(result["intent"], "")
    if hint and result["confidence"] > 0.4:
        return f"\n[意图提示: {hint}]"
    return ""
