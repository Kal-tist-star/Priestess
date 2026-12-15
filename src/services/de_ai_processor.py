"""去AI味后处理器 V3 — 只去套话 + 安全天花板（2026-10-27 去脚本化）

旧 V2 会随机选目标长度、按句号截断、随机加语气词/省略号/emoji。那等于
系统替她决定说多长、加什么料。V3 只做两件事：

1. 去掉 AI 套话（首先/其次/综上所述……）；
2. 800 字安全天花板：超过才在句末截，低于 800 字原样返回。

长度、语气、emoji、标点都归她自己。`persona` / `mood` / `force_length`
参数保留只为兼容旧调用，不再参与任何改写。

V2 的随机化辅助（PERSONA_QUIRKS / _decide_length / _apply_quirks 等）已移除。
"""

import logging
import re
from typing import Optional

from ..utils.text_cleaner import extract_pet_emotion

logger = logging.getLogger(__name__)


# 只移除句首完整的提示语。标点是边界，“最后一班车”不是“最后，”。
_AI_SLOP_PATTERNS = (
    r"(?:首先|其次|再次|最后|总之|综上所述|总的来说|简单来说)[，,：:]",
    r"\A(?:好的|明白了?)[，,]",
    r"(?:值得注意的是|从某种意义上说|不可否认的是|众所周知)[，,：:]",
    r"(?:根据我的分析|根据数据显示|通过以上分析|让我来分析一下)[，,：:]",
    r"作为(?:一个|一名)?AI(?:语言模型|助手)?[，,：:]",
    r"我理解[您你]的(?:感受|心情)[，,。！!]",
    r"(?:这是一个(?:非常)?好的问题|你说得(?:非常|很)?对)[，,。！!]",
    r"(?:您好[，,])?请问有什么可以帮助[您你]的吗[？?]",
    r"很高兴(?:能)?为[您你]服务[。！!]",
    r"(?:希望(?:这)?(?:对[你您]有(?:所)?帮助|能帮到[你您])|祝[你您](?:生活|工作|使用)愉快)[。！!]\Z",
    r"(?:还有(?:什么|其他)问题[，,]?|如果[你您]需要(?:帮助)?[，,])(?:请)?随时(?:告诉|联系|咨询)我[。！!]\Z",
    r"如果[您你]还有(?:其他|任何)问题[，,]请随时(?:联系|咨询)我[。！!]",
)
_SLOP = re.compile(
    r"(?:^|(?<=[。！？!?\n]))(?:(?:" + "|".join(_AI_SLOP_PATTERNS) + r")[ \t]*)+",
    re.IGNORECASE,
)

# emoji 检测（常用区段: 符号+象形+表情+扩展）—— 只需「有没有」, 不需精确归类
_EMOJI_RE = re.compile(r'[🀀-🫿☀-➿⬀-⯿]')


def _contains_emoji(text: str) -> bool:
    return bool(_EMOJI_RE.search(text or ''))


#: 安全天花板，不是目标长度 —— 低于它的回复一个字都不改。
MAX_REPLY_CHARS = 800


_FORMAL = re.compile(r"^(?:非常感谢您的提问|感谢您的咨询|很荣幸为您解答)[。！!]")


def has_formal_opener(text):
    return bool(_FORMAL.match(text) or _SLOP.match(text))


class DeAIPostProcessor:
    """去AI味后处理器

    用法：
        processor = DeAIPostProcessor()
        result = processor.process(text, persona="银狼", mood="happy")
    """

    def __init__(self, *, aggressive=False):
        self.aggressive = aggressive

    def process(self, text: str, persona: str = "银狼",
                mood: str = "calm", force_length: Optional[int] = None,
                *, trace: Optional[dict] = None) -> str:
        """只去 AI 套话 + 安全天花板；不缩短、不加料。

        `persona` / `mood` / `force_length` 保留为兼容旧调用，不再参与改写。
        """
        if not text or not text.strip():
            return text

        original = text.strip()
        fallback = False
        try:
            cleaned = self._remove_ai_slop(original)
            if self.aggressive and not any(c in original for c in ('`', '"', '“', '「', '『', '‘')):
                cleaned = _FORMAL.sub("", cleaned).strip()
            if cleaned != original:
                # 标签随后还会被剥离，不能拿它们充当正文。
                from .sticker_service import strip_sticker_tags
                body, _ = extract_pet_emotion(strip_sticker_tags(cleaned))
                if not re.search(r"\w", body):
                    cleaned = original
                    fallback = True
        except Exception:
            # 不把原文或可能含原文的异常写进日志。
            logger.warning("回复清理失败，保留原文")
            cleaned = original
            fallback = True
        output = self._ceiling(cleaned, MAX_REPLY_CHARS)
        if trace is not None:
            trace.update(length_before=len(text), length_after=len(output),
                         slop_removed=cleaned != original, truncated=output != cleaned,
                         fallback=fallback)
        return output

    @staticmethod
    def _ceiling(text: str, limit: int) -> str:
        """安全天花板：低于 limit 原样返回；超过才在句末截。"""
        if len(text) <= limit:
            return text
        cut = text[:limit]
        for sep in ("。", "！", "？", "\n"):
            idx = cut.rfind(sep)
            if idx > limit * 0.5:
                return cut[:idx + 1]
        return cut

    @staticmethod
    def _remove_ai_slop(text: str) -> str:
        # 不在引述或代码内部推测哪些字来自用户。
        if any(ch in text for ch in ('`', '"', '“', '「', '『', '‘')):
            return text
        return _SLOP.sub("", text).strip()

    @staticmethod
    def can_speak_early(prefix: str) -> bool:
        """只提前朗读不会被清理或被安全上限截去的完整前缀。"""
        return (len(prefix) <= MAX_REPLY_CHARS // 2
                and prefix.endswith(("。", "！", "？", "!", "?"))
                and not re.search(r"[\[【［]|[ \t]{2,}", prefix)
                and not _FORMAL.match(prefix) and not _SLOP.search(prefix))
