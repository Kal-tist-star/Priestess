"""去AI味后处理器 V3 — 只去套话 + 安全天花板（2026-10-27 去脚本化）

旧 V2 会随机选目标长度、按句号截断、随机加语气词/省略号/emoji。那等于
系统替她决定说多长、加什么料。V3 只做两件事：

1. 去掉 AI 套话（首先/其次/综上所述……）；
2. 800 字安全天花板：超过才在句末截，低于 800 字原样返回。

长度、语气、emoji、标点都归她自己。`persona` / `mood` / `force_length`
参数保留只为兼容旧调用，不再参与任何改写。

V2 的随机化辅助（PERSONA_QUIRKS / _decide_length / _apply_quirks 等）已移除。
"""

import re
from typing import Optional


# ── 去AI味正则规则（继承V2） ──
_AI_SLOP_PATTERNS = [
    # 结构套话
    (r'首先[，,]?\s*', ''),
    (r'其次[，,]?\s*', ''),
    (r'再次[，,]?\s*', ''),
    (r'最后[，,]?\s*', ''),
    (r'总[之的][，,]?\s*', ''),
    (r'综上[所而]述[，,]?\s*', ''),
    # AI废话
    (r'值得注意的[是事][，,]?\s*', ''),
    (r'在当今社会[背景环]?境?下[，,]?\s*', ''),
    (r'从某种[意角]义?[上来]?说[，,]?\s*', ''),
    (r'不可否认[的的是]?[，,]?\s*', ''),
    (r'不得不说[，,]?\s*', ''),
    (r'众所周[知周][，,]?\s*', ''),
    # 客服语气（只删结尾客服套话，不删句首）
    (r'很高兴[能为能]?[您你][服解]?[务答][。！]\s*$', ''),
    (r'如果[您你]还有[其任]何?[问他疑][题问惑][，,]\s*[请欢]?[随时]?[联咨][系询][我咱][。！]\s*$', ''),
    # 报告句式
    (r'根据[我我]?的?分[析数]?[据显]?[示明][，,]?\s*', ''),
    (r'通过[以对]?上?[分研调]?[析究查][，,]?\s*', ''),
    (r'让我[们来]?深入[分了]?[析解][一以]?下[。！]?\s*', ''),
    # 讨好语
    (r'这是一个[非很]?[常好]的?[问想][题法][！。，]?\s*', ''),
    (r'你说[得的][非很]?[对好][！。，]?\s*', ''),
    (r'你提[出到]的[这个]?[问观][题点][非很]?[有帮]?[意助][义思][。！]?\s*', ''),
    # 幼儿园老师
    (r'让我们[一起]?[共努]?[同力][吧！。]?\s*', ''),
    (r'我[们相]?[信相]?[你您]?[一能]?定[可会]?[以的][！。]?\s*', ''),
    # AI独有标签
    (r'作[为作]?一[个名位]?AI[语助模言手型模]?[型手]?[，,]?\s*', ''),
    (r'我理解[您你]的[感心][受情][，,]?\s*', ''),
    # 结尾总结告别
    (r'总[之的][，,]?(?:希望|祝)[^。！？]{2,20}[。！]?\s*$', ''),
]

# emoji 检测（常用区段: 符号+象形+表情+扩展）—— 只需「有没有」, 不需精确归类
_EMOJI_RE = re.compile(r'[🀀-🫿☀-➿⬀-⯿]')


def _contains_emoji(text: str) -> bool:
    return bool(_EMOJI_RE.search(text or ''))


#: 安全天花板，不是目标长度 —— 低于它的回复一个字都不改。
MAX_REPLY_CHARS = 800


class DeAIPostProcessor:
    """去AI味后处理器

    用法：
        processor = DeAIPostProcessor()
        result = processor.process(text, persona="银狼", mood="happy")
    """

    def process(self, text: str, persona: str = "银狼",
                mood: str = "calm", force_length: Optional[int] = None) -> str:
        """只去 AI 套话 + 安全天花板；不缩短、不加料。

        `persona` / `mood` / `force_length` 保留为兼容旧调用，不再参与改写。
        """
        if not text or not text.strip():
            return text

        # 2026-10-27 去脚本化：长度/语气/emoji/标点归她自己。
        text = self._remove_ai_slop(text)
        text = self._ceiling(text, MAX_REPLY_CHARS)
        text = self._cleanup(text)
        return text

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

    # ── 内部方法 ──

    def _remove_ai_slop(self, text: str) -> str:
        """去除AI味套话"""
        for pattern, replacement in _AI_SLOP_PATTERNS:
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
        return text.strip()

    def _cleanup(self, text: str) -> str:
        """最终清理"""
        # 去多余标点
        text = re.sub(r'[，,]{2,}', '，', text)
        text = re.sub(r'[。！]{2,}', '。', text)
        text = re.sub(r'\s{2,}', ' ', text)
        # 去首尾空白
        text = text.strip()
        return text
