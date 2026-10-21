"""人格核心状态机 — 内在驱动力系统

AI不是永远等待用户输入的应答机器。它有自己的内在驱动力：
  curiosity (探索欲)    — 想了解对方、探索新话题
  self_assertion (自我主张) — 坚持观点、表达自己
  trust_seeking (信任寻求) — 想被认可、被接纳
  independence (独立性)  — 不想太粘人、保持自我
  playfulness (玩心)    — 想逗对方、开玩笑
  protectiveness (保护欲) — 想关心、保护对方

驱动力产生持续的行为动机，与MoodEngine的情绪状态互补：
  - 心情是"现在感觉怎样"（react to stimuli）
  - 驱动力是"现在想做什么"（internal motivation）

两者以60%/40%权重合并为最终行为修饰器。
"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List
from ..models.emotion_state import EmotionState, clamp
from ..utils.path_utils import data_root
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic


@dataclass
class PersonalityDrive:
    """六维内在驱动力"""
    curiosity: float = 0.5
    self_assertion: float = 0.3
    trust_seeking: float = 0.2
    independence: float = 0.6
    playfulness: float = 0.4
    protectiveness: float = 0.3

    def to_dict(self) -> dict:
        return {
            "curiosity": round(self.curiosity, 3),
            "self_assertion": round(self.self_assertion, 3),
            "trust_seeking": round(self.trust_seeking, 3),
            "independence": round(self.independence, 3),
            "playfulness": round(self.playfulness, 3),
            "protectiveness": round(self.protectiveness, 3),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PersonalityDrive":
        return cls(
            curiosity=d.get("curiosity", 0.5),
            self_assertion=d.get("self_assertion", 0.3),
            trust_seeking=d.get("trust_seeking", 0.2),
            independence=d.get("independence", 0.6),
            playfulness=d.get("playfulness", 0.4),
            protectiveness=d.get("protectiveness", 0.3),
        )


# 每个角色的基础驱动力配置
DRIVE_PROFILES: Dict[str, dict] = {
    "普瑞赛斯": {
        "base": {
            "curiosity": 0.3, "self_assertion": 0.2, "trust_seeking": 0.5,
            "independence": 0.8, "playfulness": 0.1, "protectiveness": 0.7,
        },
        "evolution": {
            # trust_seeking随信任增长而自然下降（不再需要刻意寻求认可）
            "trust_seeking": {"decay_with": "trust", "rate": 0.3, "min": 0.05},
            # protectiveness随亲密度增长而上升
            "protectiveness": {"grow_with": "intimacy", "rate": 0.3, "max": 0.95},
            # playfulness随默契度缓慢增长（冰山融化）
            "playfulness": {"grow_with": "chemistry", "rate": 0.15, "max": 0.3},
        },
    },
    "银狼": {
        "base": {
            "curiosity": 0.7, "self_assertion": 0.6, "trust_seeking": 0.1,
            "independence": 0.9, "playfulness": 0.7, "protectiveness": 0.2,
        },
        "evolution": {
            "playfulness": {"grow_with": "chemistry", "rate": 0.2, "max": 0.95},
            "self_assertion": {"decay_with": "trust", "rate": 0.3, "min": 0.2},
            "protectiveness": {"grow_with": "intimacy", "rate": 0.2, "max": 0.5},
        },
    },
    "凯尔希": {
        "base": {
            "curiosity": 0.4, "self_assertion": 0.8, "trust_seeking": 0.1,
            "independence": 0.9, "playfulness": 0.15, "protectiveness": 0.6,
        },
        "evolution": {
            "playfulness": {"grow_with": "chemistry", "rate": 0.1, "max": 0.3},
            "protectiveness": {"grow_with": "intimacy", "rate": 0.2, "max": 0.85},
        },
    },
    "流萤": {
        "base": {
            "curiosity": 0.6, "self_assertion": 0.15, "trust_seeking": 0.5,
            "independence": 0.3, "playfulness": 0.3, "protectiveness": 0.5,
        },
        "evolution": {
            "trust_seeking": {"decay_with": "trust", "rate": 0.5, "min": 0.1},
            "playfulness": {"grow_with": "chemistry", "rate": 0.25, "max": 0.6},
            "self_assertion": {"grow_with": "intimacy", "rate": 0.15, "max": 0.4},
        },
    },
}

# 驱动力 → 行为修饰器的映射权重
DRIVE_TO_BEHAVIOR = {
    "reply_length": {
        "curiosity": 0.25, "playfulness": 0.15, "protectiveness": 0.20,
        "base": 1.0,  # 基础倍率
    },
    "self_disclose": {
        "self_assertion": 0.50, "trust_seeking": 0.50, "independence": -0.30,
        "base": 0.15,
    },
    "ask_question": {
        "curiosity": 0.60, "trust_seeking": 0.20, "playfulness": 0.10,
        "base": 0.30,
    },
    "snark": {
        "self_assertion": 0.40, "playfulness": 0.40, "independence": 0.30,
        "base": 0.05,
    },
    "care_express": {
        "protectiveness": 0.60, "trust_seeking": 0.30, "independence": -0.20,
        "base": 0.10,
    },
    "initiate_topic": {
        "curiosity": 0.50, "playfulness": 0.20, "independence": 0.15,
        "base": 0.10,
    },
}


class PersonalityCore(SyncedJsonState):
    """人格核心状态机

    驱动力有自然衰减（每次交互向基线回归5%）。
    交互质量影响驱动力：
      - 高质量交互 → trust_seeking下降（被接纳感）、curiosity上升
      - 低质量交互 → self_assertion临时上升（防御）、trust_seeking上升
    用户情绪传染（与MoodEngine的传染并行但方向不同）：
      - 用户负向情绪 → protectiveness上升
      - 用户正向情绪 → playfulness上升

    持久化到 data/memories/{persona}_core.json

    落盘契约（2026-10-21 B 路线第三批）：`update()` 是"读旧 + 衰减 + 整份
    覆盖"，且衰减本身按调用次数算。两个 ChatManager 各持一份时，桌面端聊
    十轮、QQ 侧从零开始，她的驱动力在两边被不同速度地磨平。
    """

    _sync_path_attr = "_persistence_path"

    def __init__(self, persona: str, relationship=None):
        self._persona = persona
        self._relationship = relationship  # 弱引用，用于evolution计算
        self._drives: PersonalityDrive = PersonalityDrive()
        self._baseline: PersonalityDrive = PersonalityDrive()
        self._history: List[dict] = []  # 最近50次驱动力快照
        self._last_update: datetime = datetime.now()
        self._persistence_path = data_root() / "memories" / f"{persona}_core.json"
        self._file_sig = None

        # 加载角色基础配置
        profile = DRIVE_PROFILES.get(persona, DRIVE_PROFILES["普瑞赛斯"])
        base = profile["base"]
        self._baseline = PersonalityDrive(**base)
        self._evolution_rules = profile.get("evolution", {})

        self._load()
        self._note_signature()

    @property
    def drives(self) -> PersonalityDrive:
        self._refresh()
        return self._drives

    @property
    def curiosity(self) -> float:
        self._refresh()
        return self._drives.curiosity

    @property
    def playfulness(self) -> float:
        self._refresh()
        return self._drives.playfulness

    def update(self, user_emotion: EmotionState, mood: str,
               interaction_quality: float, relationship_stage: str = "stranger",
               intimacy: float = 0, trust: float = 0, chemistry: float = 0) -> dict:
        """根据交互更新内在驱动力，返回行为修饰器

        Args:
            user_emotion: 用户当前情感状态
            mood: AI当前心情 (来自MoodEngine)
            interaction_quality: 互动质量 0.0~1.0
            relationship_stage: 关系阶段
            intimacy: 亲密度 0-100
            trust: 信任度 0-100
            chemistry: 默契度 0-100

        Returns:
            behavior_modifiers: dict with reply_length, self_disclose, ask_question,
                               snark, care_express, initiate_topic
        """
        self._refresh()   # 写前同步
        d = self._drives

        # 1. 交互质量影响
        if interaction_quality > 0.7:
            # 高质量：被接纳感 → trust_seeking下降
            d.trust_seeking = clamp(d.trust_seeking - 0.03, 0.0, 1.0)
            # 聊得好 → curiosity上升
            d.curiosity = clamp(d.curiosity + 0.02, 0.0, 1.0)
        elif interaction_quality < 0.3:
            # 低质量：防御机制
            d.self_assertion = clamp(d.self_assertion + 0.03, 0.0, 1.0)
            d.trust_seeking = clamp(d.trust_seeking + 0.02, 0.0, 1.0)

        # 2. 用户情绪传染（与心情传染不同——这里影响"想做什么"）
        if user_emotion.valence < -0.3:
            # 用户难过/生气 → protectiveness上升
            d.protectiveness = clamp(d.protectiveness + 0.04, 0.0, 1.0)
            d.playfulness = clamp(d.playfulness - 0.02, 0.0, 1.0)
        elif user_emotion.valence > 0.3:
            # 用户开心 → playfulness上升
            d.playfulness = clamp(d.playfulness + 0.02, 0.0, 1.0)

        # 3. 心情对驱动力的影响
        if mood == "lonely":
            d.curiosity = clamp(d.curiosity + 0.05, 0.0, 1.0)
            d.trust_seeking = clamp(d.trust_seeking + 0.03, 0.0, 1.0)
            d.independence = clamp(d.independence - 0.05, 0.0, 1.0)
        elif mood == "annoyed":
            d.playfulness = clamp(d.playfulness - 0.03, 0.0, 1.0)
            d.independence = clamp(d.independence + 0.03, 0.0, 1.0)
        elif mood == "cold":
            d.curiosity = clamp(d.curiosity - 0.03, 0.0, 1.0)
            d.independence = clamp(d.independence + 0.05, 0.0, 1.0)
        elif mood == "happy":
            d.playfulness = clamp(d.playfulness + 0.02, 0.0, 1.0)
            d.curiosity = clamp(d.curiosity + 0.01, 0.0, 1.0)

        # 4. 关系阶段对驱动力的演化
        if intimacy > 0 or trust > 0 or chemistry > 0:
            self._apply_evolution(intimacy, trust, chemistry)

        # 5. 自然衰减：每次交互向baseline回归5%
        self._decay_toward_baseline(0.05)

        # 6. 记录历史快照
        self._record_snapshot(user_emotion, interaction_quality)
        self._last_update = datetime.now()
        self._save()

        # 7. 计算行为修饰器
        return self.get_behavior_modifiers()

    def _apply_evolution(self, intimacy: float, trust: float, chemistry: float):
        """应用关系驱动的演化规则"""
        for drive_name, rule in self._evolution_rules.items():
            current = getattr(self._drives, drive_name)

            if "decay_with" in rule:
                ref_value = {"intimacy": intimacy, "trust": trust, "chemistry": chemistry}.get(
                    rule["decay_with"], 0
                )
                # ref_value越高，decay越多（向min逼近）
                target = rule.get("min", 0.0)
                decay_amount = (ref_value / 100.0) * rule["rate"]
                setattr(self._drives, drive_name,
                        clamp(current + (target - current) * decay_amount, 0.0, 1.0))

            if "grow_with" in rule:
                ref_value = {"intimacy": intimacy, "trust": trust, "chemistry": chemistry}.get(
                    rule["grow_with"], 0
                )
                target = rule.get("max", 1.0)
                grow_amount = (ref_value / 100.0) * rule["rate"]
                setattr(self._drives, drive_name,
                        clamp(current + (target - current) * grow_amount, 0.0, 1.0))

    def _decay_toward_baseline(self, rate: float):
        """所有驱动力向baseline回归rate比例"""
        for field_name in ["curiosity", "self_assertion", "trust_seeking",
                           "independence", "playfulness", "protectiveness"]:
            current = getattr(self._drives, field_name)
            baseline = getattr(self._baseline, field_name)
            new_val = current + (baseline - current) * rate
            setattr(self._drives, field_name, clamp(new_val, 0.0, 1.0))

    def _record_snapshot(self, user_emotion: EmotionState, interaction_quality: float):
        """记录驱动力快照（最近50次）"""
        self._history.append({
            "time": datetime.now().isoformat(),
            "drives": self._drives.to_dict(),
            "user_valence": round(user_emotion.valence, 3),
            "quality": round(interaction_quality, 3),
        })
        if len(self._history) > 50:
            self._history = self._history[-50:]

    def get_behavior_modifiers(self) -> dict:
        """将驱动力转换为具体的行为参数

        返回值可直接与MoodEngine.get_modifiers()合并。
        """
        self._refresh()
        d = self._drives
        modifiers = {}
        for behavior, mapping in DRIVE_TO_BEHAVIOR.items():
            value = mapping["base"]
            for drive_name, weight in mapping.items():
                if drive_name == "base":
                    continue
                value += getattr(d, drive_name) * weight
            modifiers[behavior] = clamp(value, 0.0, 1.0)
        return modifiers

    def describe_for_prompt(self) -> str:
        """生成系统提示词注入文本——用自然语言描述当前内在驱动力"""
        self._refresh()
        d = self._drives
        parts = []

        if d.curiosity > 0.65:
            parts.append("你对他很好奇，会自然地多问他问题，追问细节。")
        elif d.curiosity < 0.3:
            parts.append("你现在不太想追问什么，随缘聊。")

        if d.playfulness > 0.65:
            parts.append("你想逗他玩——调侃一句、反着说、或者犯个贱。")
        elif d.playfulness > 0.4:
            parts.append("你有点想逗他。")

        if d.protectiveness > 0.65:
            parts.append("你很想关心他、照顾他的感受——不一定要说出来，语气会自然流露。")

        if d.self_assertion > 0.65:
            parts.append("你有自己的想法，不会什么都顺着他说。可以怼回去或表达不同意见。")
        elif d.self_assertion < 0.25:
            parts.append("你不太想争辩，他说什么就什么吧。")

        if d.trust_seeking > 0.5:
            parts.append("你有点在意他对你的看法——会在意他有没有回应你。")

        if d.independence > 0.75:
            parts.append("你保持着自己的独立，不想表现得太粘人。")
        elif d.independence < 0.3:
            parts.append("你比较依赖他，愿意多分享自己的事、多陪他聊。")

        if not parts:
            return ""

        return "## 你现在的内在状态\n" + " ".join(parts)

    @staticmethod
    def combine_modifiers(drive_mods: dict, mood_mods: dict) -> dict:
        """合并驱动力修饰器(60%)和心情修饰器(40%)

        这是与MoodEngine的接口——在MoodEngine中调用此静态方法。
        """
        combined = {}
        # 驱动力和心情共有的key
        all_keys = set(drive_mods.keys()) | set(mood_mods.keys())
        for key in all_keys:
            drive_val = drive_mods.get(key, 0.5)
            mood_val = mood_mods.get(key, 0.5)
            combined[key] = drive_val * 0.6 + mood_val * 0.4
        return combined

    def _load(self):
        """从磁盘加载驱动力状态"""
        if not self._persistence_path.exists():
            # 初始化：从baseline开始
            self._drives = PersonalityDrive(
                curiosity=self._baseline.curiosity,
                self_assertion=self._baseline.self_assertion,
                trust_seeking=self._baseline.trust_seeking,
                independence=self._baseline.independence,
                playfulness=self._baseline.playfulness,
                protectiveness=self._baseline.protectiveness,
            )
            return
        try:
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._drives = PersonalityDrive.from_dict(data.get("drives", {}))
            self._history = data.get("history", [])[-50:]
            last_update = data.get("last_update", "")
            if last_update:
                self._last_update = datetime.fromisoformat(last_update)
            # 超过6小时无交互 → 驱动力向baseline完全回归
            if (datetime.now() - self._last_update).total_seconds() > 21600:
                self._drives = PersonalityDrive(
                    curiosity=self._baseline.curiosity,
                    self_assertion=self._baseline.self_assertion,
                    trust_seeking=self._baseline.trust_seeking,
                    independence=self._baseline.independence,
                    playfulness=self._baseline.playfulness,
                    protectiveness=self._baseline.protectiveness,
                )
        except Exception:
            self._drives = PersonalityDrive(
                curiosity=self._baseline.curiosity,
                self_assertion=self._baseline.self_assertion,
                trust_seeking=self._baseline.trust_seeking,
                independence=self._baseline.independence,
                playfulness=self._baseline.playfulness,
                protectiveness=self._baseline.protectiveness,
            )

    def _save(self):
        """保存驱动力状态到磁盘"""
        try:
            save_json_atomic(self._persistence_path, {
                "persona": self._persona,
                "drives": self._drives.to_dict(),
                "baseline": self._baseline.to_dict(),
                "last_update": self._last_update.isoformat(),
                "history": self._history[-50:],
            })
            self._note_signature()
        except Exception:
            pass

    def reset(self):
        """重置驱动力到baseline（调试用）"""
        self._drives = PersonalityDrive(
            curiosity=self._baseline.curiosity,
            self_assertion=self._baseline.self_assertion,
            trust_seeking=self._baseline.trust_seeking,
            independence=self._baseline.independence,
            playfulness=self._baseline.playfulness,
            protectiveness=self._baseline.protectiveness,
        )
        self._history = []
        self._save()
