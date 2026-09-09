"""情感状态数据模型 — VAD三维情感空间 + 离散标签 + 轨迹趋势"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List
import math


@dataclass
class EmotionState:
    """单条消息的情感状态

    使用 VAD (Valence-Arousal-Dominance) 三维情感空间：
    - valence (效价): -1.0 悲伤 ←→ +1.0 快乐
    - arousal (唤醒): -1.0 平静 ←→ +1.0 激动
    - dominance (支配): -1.0 无助 ←→ +1.0 掌控
    """
    valence: float = 0.0       # -1.0 ~ +1.0
    arousal: float = 0.0       # -1.0 ~ +1.0
    dominance: float = 0.0     # -1.0 ~ +1.0
    discrete: str = "中性"     # 主要离散标签
    secondary: str = ""        # 次要标签（复杂情感）
    confidence: float = 0.5    # 0.0 ~ 1.0 分析置信度
    intensity: float = 0.0     # 情感强度 0.0 ~ 1.0
    triggers: List[str] = field(default_factory=list)  # 触发情感的关键词
    timestamp: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict:
        return {
            "v": round(self.valence, 3),
            "a": round(self.arousal, 3),
            "d": round(self.dominance, 3),
            "discrete": self.discrete,
            "secondary": self.secondary,
            "confidence": round(self.confidence, 3),
            "intensity": round(self.intensity, 3),
            "triggers": self.triggers,
        }

    def describe(self) -> str:
        """自然语言描述当前情感（供system prompt注入）"""
        parts = [self.discrete]
        if self.secondary:
            parts.append(f"兼有{self.secondary}")
        if self.intensity > 0.7:
            parts[0] = f"强烈的{parts[0]}"
        elif self.intensity < 0.3:
            parts[0] = f"轻微的{parts[0]}"
        return "、".join(parts)


@dataclass
class EmotionTrend:
    """情感变化趋势——不是单点，而是走势"""
    current: EmotionState = field(default_factory=EmotionState)
    trend: str = "平稳"           # "上升" / "下降" / "平稳" / "波动"
    velocity: float = 0.0         # 情感变化速度（越大变化越剧烈）
    turning_point: Optional[str] = None  # "跌落" / "反弹" / None
    dominant_recent: str = "中性"  # 最近的主要情感

    def describe_trend(self) -> str:
        """自然语言描述情感走势（供system prompt注入）"""
        parts = [f"当前{self.current.describe()}"]
        if self.trend == "上升":
            parts.append("情绪在好转")
        elif self.trend == "下降":
            parts.append("情绪在走低")
        elif self.trend == "波动":
            parts.append("情绪起伏较大")
        if self.turning_point == "跌落":
            parts.append("刚刚从好心情跌入低谷")
        elif self.turning_point == "反弹":
            parts.append("刚刚从低落中振作起来")
        return "，".join(parts)

    def get_prompt_text(self) -> str:
        """详细的 prompt 注入文本"""
        parts = ["## 用户情感趋势"]
        parts.append(f"当前{self.current.describe()}")

        if self.turning_point == "跌落":
            parts.append("刚刚从好心情跌入低谷，需要安慰")
        elif self.turning_point == "反弹":
            parts.append("刚刚从低落中振作起来，可以轻松一些")
        elif self.trend == "上升":
            parts.append("情绪在好转，可以适当轻松")
        elif self.trend == "下降":
            parts.append("情绪在走低，需要更温柔")
        elif self.trend == "波动":
            parts.append("情绪波动较大，需要稳定陪伴")

        if self.velocity > 0.4:
            parts.append("用户情绪不太稳定，注意察言观色")

        return "\n".join(parts)


def clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    """限制值在范围内"""
    return max(low, min(high, value))


def vad_to_discrete(valence: float, arousal: float, dominance: float) -> str:
    """VAD值映射到离散情感标签

    基于 Russell 的情感环形模型 + 扩展社交情感
    """
    # 高唤醒区
    if arousal > 0.3:
        if valence > 0.3:
            return "开心"
        elif valence < -0.3:
            return "生气"
        else:
            return "惊讶"
    # 低唤醒区
    elif arousal < -0.3:
        if valence > 0.3:
            return "满足"
        elif valence < -0.3:
            return "难过"
        else:
            return "疲惫"
    # 中等唤醒区
    else:
        if valence > 0.5:
            return "愉悦"
        elif valence > 0.2:
            return "平静"
        elif valence < -0.5:
            return "沮丧"
        elif valence < -0.2:
            return "低落"
        else:
            return "中性"
