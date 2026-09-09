"""对话模式管理器 — BASE/DEEP双模式 + 防抖动(Hysteresis)

BASE模式（日常闲聊）:
  - 短回复、接梗、有情绪
  - 像微信聊天

DEEP模式（深入对话）:
  - 更认真、更长、更有深度
  - 当话题深入或用户情绪强烈时触发

防抖动机制:
  - 进入DEEP需要1个强信号
  - 回到BASE需要3个强信号
  - 防止在模式间快速切换（乒乒球效应）
"""

from enum import Enum
from datetime import datetime
from typing import Optional


class ConversationMode(Enum):
    BASE = "base"
    DEEP = "deep"


class ConversationModeManager:
    """双模式对话管理器 + 防抖动

    模式切换规则：

    BASE → DEEP 触发条件（任一满足）:
      - 用户消息 > 80字（在认真说话）
      - 用户情绪强度 > 0.6（有强烈情感）
      - 用户问开放性问题（"你觉得…"、"你怎么看…"）
      - 默契度(chemistry) > 50

    DEEP → BASE 触发条件（需3个连续信号）:
      - 用户消息 < 15字
      - 用户发送敷衍回复（"嗯"、"哦"、"行吧"、"好吧"、"…"）
      - 用户发纯表情

    防抖动:
      - deep_signal 计数：每次有强信号+1，达到阈值(1)进入DEEP
      - base_signal 计数：每次有弱信号+1，达到阈值(3)回到BASE
      - 任何反方向信号重置对方计数器
    """

    # DEEP模式触发关键词
    DEEP_TRIGGER_PHRASES = [
        "你觉得", "你怎么看", "我想听听你的", "认真说", "说真的",
        "我有个问题", "帮我分析", "你怎么理解", "你的想法",
        "我好难受", "我很难过", "我受不了", "我压力好大",
        "我失恋", "我被开了", "我分手", "家里出事了",
    ]

    # BASE模式触发关键词（敷衍/结束信号）
    BASE_TRIGGER_PHRASES = ["嗯", "哦", "行吧", "好吧", "好滴", "okk", "ok", "知道了", "懂了"]

    def __init__(self, persona: str):
        self._persona = persona
        self._mode = ConversationMode.BASE
        self._deep_signals = 0   # 连续强信号计数
        self._base_signals = 0   # 连续弱信号计数
        self._last_mode_change = datetime.now()
        self._min_mode_duration = 3  # 最少维持3轮才允许切换（防快速抖）
        self._rounds_in_mode = 0     # 当前模式持续轮数

    @property
    def mode(self) -> ConversationMode:
        return self._mode

    @property
    def is_deep(self) -> bool:
        return self._mode == ConversationMode.DEEP

    @property
    def is_base(self) -> bool:
        return self._mode == ConversationMode.BASE

    def update(self, user_msg: str, user_emotion=None,
               chemistry: float = 0) -> ConversationMode:
        """根据最新用户消息更新对话模式

        Args:
            user_msg: 用户消息文本
            user_emotion: 用户情感状态（EmotionState或None）
            chemistry: 默契度 0-100

        Returns:
            新的对话模式
        """
        msg = user_msg.strip()
        msg_len = len(msg)
        emotion_intensity = getattr(user_emotion, 'intensity', 0.0) if user_emotion else 0.0

        # 检测强信号（倾向DEEP）
        deep_signal = False
        if msg_len > 80:
            deep_signal = True
        elif emotion_intensity > 0.6:
            deep_signal = True
        elif any(phrase in msg for phrase in self.DEEP_TRIGGER_PHRASES):
            deep_signal = True
        elif chemistry > 50 and msg_len > 40:
            deep_signal = True

        # 检测弱信号（倾向BASE）
        base_signal = False
        if msg_len < 15 and not any(p in msg for p in ["?", "？", "!", "！"]):
            base_signal = True
        elif msg in self.BASE_TRIGGER_PHRASES:
            base_signal = True
        elif msg_len < 5 and not any(c.isalpha() for c in msg if ord(c) > 127):
            base_signal = True  # 纯符号/数字的极短消息

        # 更新信号计数
        rounds_since_change = getattr(self, '_rounds_in_mode', 0)
        if rounds_since_change < self._min_mode_duration:
            # 还在最小维持期内，不切换
            self._rounds_in_mode += 1
            return self._mode

        if deep_signal:
            self._deep_signals += 1
            self._base_signals = 0  # 强信号出现，重置BASE计数
        elif base_signal:
            self._base_signals += 1
            self._deep_signals = 0  # 弱信号出现，重置DEEP计数
        else:
            # 中性信号：两个计数器都衰减（不重置）
            self._deep_signals = max(0, self._deep_signals - 1)
            self._base_signals = max(0, self._base_signals - 1)

        old_mode = self._mode

        # 防抖动切换
        if self._mode == ConversationMode.BASE and self._deep_signals >= 1:
            self._mode = ConversationMode.DEEP
            self._deep_signals = 0
            self._base_signals = 0
            self._last_mode_change = datetime.now()
            self._rounds_in_mode = 0
        elif self._mode == ConversationMode.DEEP and self._base_signals >= 3:
            self._mode = ConversationMode.BASE
            self._deep_signals = 0
            self._base_signals = 0
            self._last_mode_change = datetime.now()
            self._rounds_in_mode = 0

        if not deep_signal and not base_signal:
            self._rounds_in_mode += 1

        return self._mode

    def get_prompt_modifier(self) -> str:
        """获取当前模式的提示词修饰

        注入到系统提示词中，让LLM知道当前应该用什么深度来回复。
        """
        if self._mode == ConversationMode.BASE:
            return (
                "## 当前对话深度：浅聊\n"
                "他在随便聊。你的回复也随意一点，不用太认真。"
                "短回复、接梗、有情绪就好。别长篇大论。"
            )
        else:
            return (
                "## 当前对话深度：深聊\n"
                "他在认真说话，或者情绪比较深。你可以更投入地回应。"
                "可以稍微多说几句，用心回应他的情绪或问题。"
                "但仍然保持你的角色风格，不要变成心理咨询师。"
            )
