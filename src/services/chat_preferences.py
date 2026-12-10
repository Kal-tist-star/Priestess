"""Infer a private contact's conversational preference from recent user turns."""
import re
import sqlite3

from ..utils.logger import get_logger
from .memory_feedback import matches


logger = get_logger(__name__)
_MORE_BANTER = re.compile(
    r"(?:以后|平时|平常)(?:跟我)?(?:闲聊|聊天)?[，, ]*你?(?:可以)?(?:就|多)?接梗吧?"
    r"|我(?:更)?喜欢你(?:这样)?接梗(?:的样子)?"
)
_LESS_BANTER = re.compile(
    r"(?:以后|平时|平常)(?:跟我)?(?:闲聊|聊天)?[，, ]*(?:你)?(?:别|不要|不用|少)接梗(?:了|吧)?"
    r"|我(?:不太|不)喜欢你(?:这样)?接梗"
)
_BANTER_SIGNALS = (
    re.compile(r"鉴定为|节目效果|(?:^|[，。！\s])好活|绷不住|搁这(?:儿)?"),
    re.compile(r"今日开播|上演.{0,8}名场面|付费彩蛋|给这集写标题|(?:这|本)届评委"),
    re.compile(r"颁(?:个|一[个项])?(?:[^，。！？\n]{0,8})奖|评先进|起个奖名|好消息[：:].{0,24}坏消息[：:]"),
)
_MENTION_ONLY = re.compile(r"原话是|(?:他|她|新闻里)说|引用|翻译|什么意思")
_DIRECT_QUESTION = re.compile(
    r"(?:你?(?:还|能)记得|从你记得的内容|只(?:回答|给)(?:我)?(?:结果|答案)"
    r"|等于(?:几|多少)|现在几点|今天(?:几号|星期几))"
)
_CASUAL_INTENTS = {"chat", "share", "tease"}
_BANTER_HINT = (
    "你们平常会互相接梗。遇到轻松的小事，先接住眼下的一个细节，再用自己的口吻抖一下包袱。"
    "有自然的笑点时，可以顺势起个夸张的小称号，或假装一本正经评一句，挑一种就够。"
    "笑点落在事情上。只用对方已经给出的细节，不另编时间、数字或经历。换着说，避免重复前面的套路。"
    "涉及诉苦、办事或认真提问就直接回应。"
)
_PLAIN_HINT = "对方希望平时少接梗。用你自己的口吻平实地接住他刚说的细节。"


def explicit_preference_hint(text):
    """显式偏好设定的固定提示；不是设定句就返回空串。

    2026-12-10 从 `_explicit_preference` 提为公开：回复决策层也要用它 ——
    「以后闲聊别接梗了」这种设定句必须被接住（沉默等于没听见，偏好也就
    无从确认），但它是短句，`should_reply` 的长度保底（>10 字）兜不到它。
    """
    text = text.strip().rstrip("。！!~～")
    if _LESS_BANTER.fullmatch(text):
        return _PLAIN_HINT
    if _MORE_BANTER.fullmatch(text):
        return _BANTER_HINT
    return ""


def casual_reply_hint(storage, persona, contact, message, intent, *, gentle, rules=()):
    """Use fixed guidance only. Historical user text stays in local storage."""
    if (gentle or intent not in _CASUAL_INTENTS or (contact or "").startswith("qq:group:")
            or (message.metadata or {}).get("is_group") or _DIRECT_QUESTION.search(message.content)):
        return ""

    explicit = explicit_preference_hint(message.content)
    if explicit:
        return explicit

    try:
        history = storage.load_recent_private_inputs(
            persona, contact, before=message.timestamp.isoformat(), limit=64,
        )
    except sqlite3.Error:
        logger.debug("读取聊天偏好历史失败", exc_info=True)
        return ""
    evidence = set()
    signal_groups = set()
    for row in history:
        text = row["content"].strip()
        if any(matches(text, rule) or (row["session_id"] == rule["session_id"]
                                       and row["timestamp"] == rule["message_time"]) for rule in rules):
            continue
        explicit = explicit_preference_hint(text)
        if explicit:
            return explicit
        if _MENTION_ONLY.search(text):
            continue
        signals = {index for index, pattern in enumerate(_BANTER_SIGNALS) if pattern.search(text)}
        if signals:
            evidence.add(re.sub(r"\W+", "", text))
            signal_groups.update(signals)

    return _BANTER_HINT if len(evidence) >= 4 and len(signal_groups) >= 2 else ""
