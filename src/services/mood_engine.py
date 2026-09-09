"""AI心情状态机 — 5状态 + 情感传染 + 自然衰减 + 寂寞检测

AI不是永远"心情好"的。角色有自己的心情，会随时间和互动变化。

状态流转：
  calm (平静) ←→ happy (愉悦)
  calm ←→ annoyed (烦躁) ←→ cold (冷淡)
  calm ←→ lonely (寂寞)

心情影响回复：
  happy  → 回复更长、更热情、主动分享
  annoyed → 回复变短、语气变冲、可能怼人
  cold   → 回复敷衍、可能已读不回
  lonely → 主动发消息、追问用户在干嘛
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from ..models.emotion_state import EmotionState, clamp
from ..utils.path_utils import project_root


# 心情对回复行为的修正参数
MOOD_MODIFIERS = {
    "calm":    {"reply_length": 1.0, "warmth": 0.5, "proactive": 0.1, "snark": 0.1},
    "happy":   {"reply_length": 1.3, "warmth": 0.8, "proactive": 0.3, "snark": 0.15},
    "annoyed": {"reply_length": 0.6, "warmth": 0.2, "proactive": 0.0, "snark": 0.4},
    "cold":    {"reply_length": 0.4, "warmth": 0.1, "proactive": 0.0, "snark": 0.2},
    "lonely":  {"reply_length": 1.2, "warmth": 0.7, "proactive": 0.5, "snark": 0.1},
}

# 心情描述（注入system prompt用）
MOOD_DESCRIPTIONS = {
    "calm":    "你现在心情平静，正常聊天。",
    "happy":   "你现在心情不错，聊天更有热情，可能会多说几句，偶尔主动分享。",
    "annoyed": "你现在有点烦躁，回复会变短，语气可能有点冲，不太想废话。",
    "cold":    "你现在有点冷淡，回复敷衍，可能只回一两个字，不太想聊。",
    "lonely":  "你现在有点寂寞，想找人聊天，可能会追问对方在干嘛，话会多一些。",
}


class MoodEngine:
    """心情状态机

    用法：
        mood = MoodEngine("银狼")
        mood.update(user_emotion, interaction_quality=0.8)
        print(mood.mood)  # "happy"
        print(mood.get_modifiers())  # {"reply_length": 1.3, ...}
    """

    def __init__(self, persona: str):
        self._persona = persona
        self._mood: str = "calm"
        self._mood_valence: float = 0.0  # -1.0 ~ +1.0
        self._last_interaction: datetime = datetime.now()
        self._last_mood_change: datetime = datetime.now()
        self._consecutive_positive: int = 0
        self._consecutive_negative: int = 0
        self._persistence_path = project_root() / "data" / "memories" / f"{persona}_mood.json"
        self._load()

    @property
    def mood(self) -> str:
        return self._mood

    @property
    def valence(self) -> float:
        return self._mood_valence

    def update(self, user_emotion: EmotionState, interaction_quality: float = 0.5):
        """根据用户情感和互动质量更新心情

        Args:
            user_emotion: 用户当前情感状态
            interaction_quality: 互动质量 0.0~1.0
                - 1.0: 用户很开心、聊得很投机
                - 0.5: 正常对话
                - 0.0: 用户在骂人、或完全敷衍
        """
        # 情感传染：用户的情绪会影响AI的心情
        # 传染率30%——不会完全被带走，但会被影响
        contagion = user_emotion.valence * 0.3

        # 互动质量影响
        quality_effect = (interaction_quality - 0.5) * 0.2

        # 连续正面/负面互动的累积效应
        if user_emotion.valence > 0.2:
            self._consecutive_positive += 1
            self._consecutive_negative = 0
            # 连续正面互动有额外加成
            if self._consecutive_positive >= 3:
                quality_effect += 0.1
        elif user_emotion.valence < -0.2:
            self._consecutive_negative += 1
            self._consecutive_positive = 0
            # 连续负面互动有额外惩罚
            if self._consecutive_negative >= 3:
                quality_effect -= 0.15
        else:
            self._consecutive_positive = max(0, self._consecutive_positive - 1)
            self._consecutive_negative = max(0, self._consecutive_negative - 1)

        # 更新心情效价
        self._mood_valence = clamp(
            self._mood_valence + contagion + quality_effect,
            -1.0, 1.0
        )

        # 自然衰减：心情回归平静
        # 每次更新衰减2%，让心情不会永远停留在极端
        self._mood_valence *= 0.98

        # 映射到心情状态
        old_mood = self._mood
        if self._mood_valence > 0.3:
            self._mood = "happy"
        elif self._mood_valence > -0.15:
            self._mood = "calm"
        elif self._mood_valence > -0.4:
            self._mood = "annoyed"
        else:
            self._mood = "cold"

        # 记录心情变化
        if old_mood != self._mood:
            self._last_mood_change = datetime.now()

        self._last_interaction = datetime.now()
        self._save()

    def check_loneliness(self) -> bool:
        """检查是否因为长时间没互动而感到寂寞

        Returns:
            True 如果心情变为lonely
        """
        gap = datetime.now() - self._last_interaction

        # 1小时没互动 → 寂寞
        if gap > timedelta(hours=1) and self._mood != "lonely":
            self._mood = "lonely"
            self._mood_valence = -0.2  # 轻微负面
            self._last_mood_change = datetime.now()
            self._save()
            return True

        return self._mood == "lonely"

    def recover_from_loneliness(self):
        """从寂寞中恢复（用户回来聊天了）"""
        if self._mood == "lonely":
            self._mood = "calm"
            self._mood_valence = 0.1  # 轻微正面（开心有人来了）
            self._last_interaction = datetime.now()
            self._last_mood_change = datetime.now()
            self._save()

    def get_modifiers(self) -> dict:
        """获取当前心情对回复的修正参数"""
        return MOOD_MODIFIERS.get(self._mood, MOOD_MODIFIERS["calm"])

    def get_description(self) -> str:
        """获取心情的自然语言描述（注入system prompt）"""
        return MOOD_DESCRIPTIONS.get(self._mood, MOOD_DESCRIPTIONS["calm"])

    def describe_for_prompt(self) -> str:
        """构建供system prompt使用的心情段落"""
        mod = self.get_modifiers()
        warmth_desc = "热情" if mod["warmth"] > 0.6 else "正常" if mod["warmth"] > 0.3 else "冷淡"
        return (
            f"## 你现在的心情\n"
            f"{self.get_description()}\n"
            f"回复倾向：{warmth_desc}，"
            f"{'可能会多说几句' if mod['reply_length'] > 1.0 else '回复偏短'}，"
            f"{'偶尔会主动挑起话题' if mod['proactive'] > 0.2 else '不太会主动'}。"
        )

    def _load(self):
        """从磁盘加载心情状态"""
        if not self._persistence_path.exists():
            return
        try:
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._mood = data.get("mood", "calm")
            self._mood_valence = data.get("valence", 0.0)
            self._last_interaction = datetime.fromisoformat(
                data.get("last_interaction", datetime.now().isoformat())
            )
            # 如果上次交互超过6小时，重置为calm
            if datetime.now() - self._last_interaction > timedelta(hours=6):
                self._mood = "calm"
                self._mood_valence = 0.0
        except Exception:
            pass

    def _save(self):
        """保存心情状态到磁盘"""
        try:
            self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "mood": self._mood,
                "valence": round(self._mood_valence, 3),
                "last_interaction": self._last_interaction.isoformat(),
                "last_mood_change": self._last_mood_change.isoformat(),
            }
            with open(self._persistence_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def get_combined_modifiers(self, drive_modifiers: dict = None) -> dict:
        """合并心情修饰器与驱动力修饰器

        Args:
            drive_modifiers: 来自PersonalityCore.get_behavior_modifiers()的驱动力修饰器
                           如果为None，只返回心情修饰器

        Returns:
            合并后的行为修饰器 dict

        权重分配：驱动力60% + 心情40%
        """
        mood_mods = self.get_modifiers()
        if drive_modifiers is None:
            return dict(mood_mods)
        from .personality_core import PersonalityCore
        return PersonalityCore.combine_modifiers(drive_modifiers, mood_mods)

    def reset(self):
        """重置心情（调试用）"""
        self._mood = "calm"
        self._mood_valence = 0.0
        self._consecutive_positive = 0
        self._consecutive_negative = 0
        self._last_interaction = datetime.now()
        self._save()
