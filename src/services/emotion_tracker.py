"""情感轨迹追踪器 — 滑动窗口 + 趋势 + 转折点检测

追踪用户的情感变化趋势，识别情感转折点。
类似心电图——不是看单个点，而是看波形。
"""

from typing import List, Optional
from ..models.emotion_state import EmotionState, EmotionTrend


class EmotionTracker:
    """情感轨迹追踪器

    用法：
        tracker = EmotionTracker(window_size=20)
        trend = tracker.update(emotion_state)
        print(trend.trend)        # "下降"
        print(trend.turning_point)  # "跌落"
    """

    def __init__(self, window_size: int = 20):
        self._history: List[EmotionState] = []
        self._window_size = window_size

    def update(self, emotion: EmotionState) -> EmotionTrend:
        """更新情感状态，返回情感趋势"""
        self._history.append(emotion)
        if len(self._history) > self._window_size:
            self._history.pop(0)

        return EmotionTrend(
            current=emotion,
            trend=self._calculate_trend(),
            velocity=self._calculate_velocity(),
            turning_point=self._detect_turning(),
            dominant_recent=self._dominant_emotion(),
        )

    def get_recent(self, n: int = 5) -> List[EmotionState]:
        """获取最近n条情感状态"""
        return self._history[-n:]

    @property
    def current(self) -> EmotionState:
        """最近一次的情感状态；还没更新过时给中性默认值。

        存在理由：`PromptBuilder.build()` 拿 `emotion_trend.current.discrete`
        做情绪标签，而 QQ 那条路传进来的是 tracker 本身（见
        `chat_parts/contact_view.py` 的 `build_contact_context`）。没有这个
        属性时那句会 AttributeError 并**静默进 except**，情绪标签永远是空串。
        """
        if self._history:
            return self._history[-1]
        return EmotionState()

    def snapshot(self) -> EmotionTrend:
        """按当前历史算一次趋势，**不**追加新状态。

        与 `update()` 的区别只有一条：`update()` 会先 append 再算。这里给
        只读消费者用（系统提示构建每轮都跑，不能因为拼提示就污染轨迹）。
        """
        return EmotionTrend(
            current=self.current,
            trend=self._calculate_trend(),
            velocity=self._calculate_velocity(),
            turning_point=self._detect_turning(),
            dominant_recent=self._dominant_emotion(),
        )

    def describe_trend(self) -> str:
        """自然语言描述走势 —— 与 `EmotionTrend.describe_trend()` 同接口。

        历史不足两条时返回空串：那时说不出任何有信息量的走势，编一句
        "情绪平稳" 只是噪声。
        """
        if len(self._history) < 2:
            return ""
        return self.snapshot().describe_trend()

    def clear(self):
        """清空历史（切换会话时用）"""
        self._history.clear()

    def _calculate_trend(self) -> str:
        """计算情感趋势

        基于最近的valence值线性回归斜率：
        - 斜率 > 0.05 → "上升"
        - 斜率 < -0.05 → "下降"
        - 方差 > 0.15 → "波动"
        - 否则 → "平稳"
        """
        if len(self._history) < 3:
            return "平稳"

        values = [e.valence for e in self._history[-6:]]

        # 计算方差（波动性）
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / len(values)

        if variance > 0.15:
            return "波动"

        # 简单线性回归斜率
        n = len(values)
        x_mean = (n - 1) / 2
        numerator = sum((i - x_mean) * (v - mean) for i, v in enumerate(values))
        denominator = sum((i - x_mean) ** 2 for i in range(n))

        if denominator == 0:
            return "平稳"

        slope = numerator / denominator

        if slope > 0.05:
            return "上升"
        elif slope < -0.05:
            return "下降"
        return "平稳"

    def _calculate_velocity(self) -> float:
        """计算情感变化速度

        相邻两条消息的valence差值的平均绝对值。
        0.0 = 完全没变化，1.0 = 剧烈变化
        """
        if len(self._history) < 2:
            return 0.0

        diffs = []
        for i in range(1, len(self._history)):
            diff = abs(self._history[i].valence - self._history[i - 1].valence)
            diffs.append(diff)

        return sum(diffs) / len(diffs)

    def _detect_turning(self) -> Optional[str]:
        """检测情感转折点

        跌落：连续正面 → 突然负面
        反弹：连续负面 → 突然正面
        """
        if len(self._history) < 4:
            return None

        recent = self._history[-4:]
        v_values = [e.valence for e in recent]

        # 跌落：前半正面，后半负面
        if all(v > 0.15 for v in v_values[:2]) and all(v < -0.1 for v in v_values[2:]):
            return "跌落"

        # 反弹：前半负面，后半正面
        if all(v < -0.1 for v in v_values[:2]) and all(v > 0.15 for v in v_values[2:]):
            return "反弹"

        return None

    def _dominant_emotion(self) -> str:
        """获取最近的主要情感（出现最多的离散标签）"""
        if not self._history:
            return "中性"

        recent = self._history[-6:]
        counts = {}
        for e in recent:
            counts[e.discrete] = counts.get(e.discrete, 0) + 1

        return max(counts, key=counts.get)

    def get_volatility(self) -> float:
        """计算情感波动度 0-1"""
        if len(self._history) < 2:
            return 0.0
        values = [e.valence for e in self._history]
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / len(values)
        return min(1.0, variance ** 0.5 * 2)

    def get_prompt_text(self) -> str:
        """获取详细的 prompt 注入文本"""
        if len(self._history) < 2:
            return ""

        trend = self._calculate_trend()
        turning = self._detect_turning()
        dominant = self._dominant_emotion()
        volatility = self.get_volatility()
        recent = self._history[-3:]

        parts = ["## 用户情感趋势"]

        # 最近几轮的情感标签
        recent_labels = [e.discrete for e in recent]
        if len(set(recent_labels)) == 1:
            parts.append(f"最近几轮持续{recent_labels[0]}")
        else:
            parts.append(f"最近情感变化：{' → '.join(recent_labels)}")

        # 趋势
        if turning:
            if turning == "跌落":
                parts.append("刚刚从好心情跌入低谷，需要安慰")
            elif turning == "反弹":
                parts.append("刚刚从低落中振作起来，可以轻松一些")
        elif trend == "上升":
            parts.append("情绪在好转，可以适当轻松")
        elif trend == "下降":
            parts.append("情绪在走低，需要更温柔")
        elif trend == "波动":
            parts.append("情绪波动较大，需要稳定陪伴")

        # 波动度
        if volatility > 0.5:
            parts.append("用户情绪不太稳定，注意察言观色")

        return "\n".join(parts)
