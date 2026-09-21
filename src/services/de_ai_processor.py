"""去AI味后处理器 V2 — 语气词/标点风格/长度随机化/角色瑕疵

在V2的humanize基础上大幅增强：
1. 去除AI套话（继承V2的正则规则）
2. 语气词注入（吧、呢、啊、嘛，根据心情选择）
3. 标点风格化（句号=冷淡，波浪号=亲切，无标点=随意）
4. 长度随机化（不是每条都控制在80字，有时候只回2个字）
5. 角色瑕疵（打错字、说话不完整、省略号结尾）
"""

import re
import random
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


# ── 角色瑕疵参数 ──
PERSONA_QUIRKS = {
    "银狼": {
        "typo_rate": 0,
        "ellipsis_rate": 0.08,
        "incomplete_rate": 0,
        "filler_rate": 0.08,
        "filler_words": ["呃", "嗯", "emmm", "额"],
        "emoji_rate": 0.10,
        "emojis": ["😎", "🎮", "👾", "💤", "🙄", "😤", "🤣", "✨"],
        "max_reply_length": 350,  # 不再硬截断
        "punctuation_style": "casual",
    },
    "普瑞赛斯": {
        "typo_rate": 0,
        "ellipsis_rate": 0.12,
        "incomplete_rate": 0,
        "filler_rate": 0.06,
        "filler_words": ["……", "嗯"],
        "emoji_rate": 0.05,
        "emojis": ["…", "♡"],
        "max_reply_length": 350,
        "punctuation_style": "gentle",
    },
    "凯尔希": {
        "typo_rate": 0,
        "ellipsis_rate": 0.05,
        "incomplete_rate": 0,
        "filler_rate": 0.03,
        "filler_words": ["嗯"],
        "emoji_rate": 0.02,
        "emojis": [],
        "max_reply_length": 350,
        "punctuation_style": "sharp",
    },
    "流萤": {
        "typo_rate": 0,
        "ellipsis_rate": 0.10,
        "incomplete_rate": 0,
        "filler_rate": 0.08,
        "filler_words": ["嗯……", "啊", "呢"],
        "emoji_rate": 0.15,
        "emojis": ["🌸", "💫", "✨", "🌙", "♡"],
        "max_reply_length": 350,
        "punctuation_style": "soft",
    },
}

# ── 心情→语气词映射 ──
MOOD_PARTICLES = {
    "happy":   ["呢", "呀", "哈", "嘛", "啦"],
    "calm":    ["吧", "呢", ""],
    "annoyed": ["哦", "嗯", ""],
    "cold":    ["。", "", ""],
    "lonely":  ["呢", "呀", ""],
}

# ── 打错字映射 ──
TYPO_PAIRS = {
    "真": "针", "的": "地", "在": "再", "很": "狠",
    "好": "号", "是": "事", "了": "乐", "不": "布",
    "就": "旧", "这": "着", "那": "拿", "有": "又",
}

# ── 长度分位数（决定这次回复应该多长） ──
# 基于真人微信聊天的分布：
#   10%概率: 极短回复（1-5字，如"嗯""6""笑死"）
#   30%概率: 短回复（6-20字）
#   40%概率: 中等回复（21-60字）
#   15%概率: 长回复（61-120字）
#   5%概率: 超长回复（120+字，深度分享时）


class DeAIPostProcessor:
    """去AI味后处理器

    用法：
        processor = DeAIPostProcessor()
        result = processor.process(text, persona="银狼", mood="happy")
    """

    def process(self, text: str, persona: str = "银狼",
                mood: str = "calm", force_length: Optional[int] = None) -> str:
        """完整后处理流程

        Args:
            text: 原始AI回复
            persona: 角色名
            mood: 当前心情状态
            force_length: 强制目标长度（None=自动决定）

        Returns:
            处理后的自然化回复
        """
        if not text or not text.strip():
            return text

        # 1. 去AI味
        text = self._remove_ai_slop(text)

        # 2. 决定目标长度
        quirks = PERSONA_QUIRKS.get(persona, PERSONA_QUIRKS["银狼"])
        if force_length:
            target_length = force_length
        else:
            target_length = self._decide_length(quirks, mood)

        # 3. 长度控制（带随机性）
        text = self._natural_length_control(text, target_length)

        # 4. 语气词注入
        text = self._inject_particles(text, mood)

        # 5. 标点风格化
        text = self._stylize_punctuation(text, quirks)

        # 6. 角色瑕疵（概率性）
        text = self._apply_quirks(text, quirks)

        # 7. 清理
        text = self._cleanup(text)

        return text

    def decide_behavior(self, message_importance: float, mood: str,
                        relationship_stage: str) -> dict:
        """决定回复行为模式

        Returns:
            {"type": "认真/正常/敷衍/热情", "target_length": int, "follow_up": bool}
        """
        # 低重要性 + 烦躁 → 敷衍
        if message_importance < 0.3 and mood in ("annoyed", "cold"):
            if random.random() < 0.4:
                return {"type": "敷衍", "target_length": random.randint(2, 10), "follow_up": False}

        # 高重要性 → 认真
        if message_importance > 0.7:
            return {"type": "认真", "target_length": random.randint(50, 120), "follow_up": True}

        # 好心情 → 可能热情
        if mood == "happy" and random.random() < 0.4:
            return {"type": "热情", "target_length": random.randint(30, 80), "follow_up": True}

        # 默认正常
        return {"type": "正常", "target_length": random.randint(15, 50), "follow_up": False}

    # ── 内部方法 ──

    def _remove_ai_slop(self, text: str) -> str:
        """去除AI味套话"""
        for pattern, replacement in _AI_SLOP_PATTERNS:
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
        return text.strip()

    def _decide_length(self, quirks: dict, mood: str) -> int:
        """基于真人分布决定回复长度"""
        max_len = quirks.get("max_reply_length", 80)

        # 基础分布（更宽松，保留AI完整回复的能力）
        roll = random.random()
        if roll < 0.05:
            base = random.randint(5, 15)      # 极短（降低概率）
        elif roll < 0.25:
            base = random.randint(15, 40)     # 短
        elif roll < 0.65:
            base = random.randint(40, 100)    # 中等
        elif roll < 0.90:
            base = random.randint(100, 180)   # 长
        else:
            base = random.randint(180, 300)   # 超长

        # 心情修正（降低极端系数）
        mood_multipliers = {
            "happy": 1.1, "calm": 1.0, "annoyed": 0.8,
            "cold": 0.7, "lonely": 1.1,
        }
        base = int(base * mood_multipliers.get(mood, 1.0))

        return min(base, max_len)

    def _natural_length_control(self, text: str, target: int) -> str:
        """自然的长度控制——只在有完整句子时截断，绝不在半句截断"""
        if len(text) <= target:
            return text

        # 加随机性（±20%）
        actual_target = int(target * random.uniform(0.9, 1.5))

        if len(text) <= actual_target:
            return text

        # 只在句号、感叹号、问号处截断（完整句子）
        for sep in ["。", "！", "？", "\n"]:
            idx = text[:actual_target].rfind(sep)
            if idx > actual_target * 0.3:  # 至少要在30%位置之后
                return text[:idx + 1]

        # 找不到完整句子断点——返回全文，不截断
        # 宁可不截断，也不能截出半句话
        return text

    def _inject_particles(self, text: str, mood: str) -> str:
        """注入语气词"""
        if random.random() > 0.3:
            return text

        particles = MOOD_PARTICLES.get(mood, ["吧", "呢"])
        particle = random.choice(particles)

        if not particle:
            return text

        # 在句尾加语气词（如果还没有的话）
        if text.endswith(("。", "！", "？")):
            text = text[:-1] + particle
        elif not text.endswith(("呢", "吧", "啊", "嘛", "啦", "呀", "哦", "~")):
            text = text + particle

        return text

    def _stylize_punctuation(self, text: str, quirks: dict) -> str:
        """标点风格化"""
        style = quirks.get("punctuation_style", "casual")

        if style == "casual":
            # 随意风格：偶尔去掉句号，用~代替
            if text.endswith("。") and random.random() < 0.4:
                text = text[:-1]
        elif style == "gentle":
            # 温柔风格：保留省略号
            pass
        elif style == "sharp":
            # 锋利风格：保留句号，去掉多余语气词
            pass
        elif style == "soft":
            # 柔软风格：偶尔加~
            if text.endswith("。") and random.random() < 0.3:
                text = text[:-1] + "~"

        return text

    def _apply_quirks(self, text: str, quirks: dict) -> str:
        """应用角色瑕疵（已精简：去掉了打错字和砍半句，避免回复莫名其妙）"""
        # ~~打错字~~ — 已禁用：随机替换字符导致回复难以理解
        # ~~说话不完整~~ — 已禁用：随机砍半句导致回复残缺

        # 省略号结尾（降低概率）
        if random.random() < quirks.get("ellipsis_rate", 0) * 0.5:
            if not text.endswith(("……", "...")):
                text = text.rstrip("。！？") + "……"

        # 加填充词（降低概率，只在句首加）
        if random.random() < quirks.get("filler_rate", 0) * 0.4:
            filler = random.choice(quirks.get("filler_words", ["嗯"]))
            text = filler + "……" + text

        # emoji（人性化瑕疵）—— 模型自发输出过 emoji 就不再叠加
        # （2026-09-21 用户反馈: 「懒得抬 🎮呢 🎮。🎮」句中+重复三个无逻辑 ——
        #   模型自发 emoji + quirks 叠插 + 0.25 高频三者叠加所致）
        if (random.random() < quirks.get("emoji_rate", 0)
                and not _contains_emoji(text)):
            emojis = quirks.get("emojis", [])
            if emojis:
                text = text + " " + random.choice(emojis)

        return text

    def _introduce_typo(self, text: str) -> tuple:
        """引入打错字"""
        for correct, wrong in TYPO_PAIRS.items():
            if correct in text:
                return text.replace(correct, wrong, 1), correct
        return text, None

    def _truncate_mid_sentence(self, text: str) -> str:
        """说话不完整——在一半截断"""
        if len(text) < 10:
            return text
        mid = len(text) // 2
        # 找一个自然的断点
        for sep in ["，", "、", " "]:
            idx = text[mid:].find(sep)
            if idx >= 0:
                return text[:mid + idx]
        return text[:mid]

    def _cleanup(self, text: str) -> str:
        """最终清理"""
        # 去多余标点
        text = re.sub(r'[，,]{2,}', '，', text)
        text = re.sub(r'[。！]{2,}', '。', text)
        text = re.sub(r'\s{2,}', ' ', text)
        # 去首尾空白
        text = text.strip()
        return text
