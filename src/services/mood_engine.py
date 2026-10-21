"""AI心情状态机 — 状态由"事实 + 时间"推导，不靠定时器写盘

AI不是永远"心情好"的。角色有自己的心情，会随时间和互动变化。

## 落盘契约（2026-10-21 B 路线第一批）

心情是**人设级**状态，不是会话级：她在 QQ 上被逗笑，回到桌面端应该还是
那个好心情。为此本模块遵守三条硬约定：

1. **读前先同步**：任何读操作（``mood`` / ``valence`` / ``describe_for_prompt``）
   都会先看磁盘文件有没有被别的实例（桌面端 / QQ 侧 / 微信桥接）改过，
   改过就采纳。判断依据是 ``st_mtime_ns``，比 read+parse 便宜一个量级。
2. **衰减按真实时间**：``valence *= 0.98 ** (elapsed_hours / 3)``。
   旧实现是"每次 update 乘 0.98"，衰减速率于是绑在调用次数上 ——
   没人找她说话的夜里衰减为零，5 分钟一次的定时器反而在"消耗"心情。
   这是计数器不是情绪。
3. **寂寞是查询不是写入**：``check_loneliness()`` 只回答"现在算不算寂寞"，
   绝不改状态、绝不写盘。旧实现在里面把 ``mood`` 直接赋成 ``lonely`` 并
   落盘，于是"谁先跑定时器谁定义她的心情"，两个实例会互相覆盖。

状态流转：
  calm (平静) ←→ happy (愉悦)
  calm ←→ annoyed (烦躁) ←→ cold (冷淡)
  calm ←→ lonely (寂寞，由"多久没人说话"推导)

心情影响回复：
  happy  → 回复更长、更热情、主动分享
  annoyed → 回复变短、语气变冲、可能怼人
  cold   → 回复敷衍、可能已读不回
  lonely → 主动发消息、追问用户在干嘛
"""

import json
from datetime import datetime, timedelta
from typing import Optional

from ..models.emotion_state import EmotionState, clamp
from ..utils.path_utils import data_root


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

# 每经过这么多小时，valence 乘一次 0.98
_DECAY_UNIT_HOURS = 3.0
# 多久没人说话算寂寞
_LONELY_GAP = timedelta(hours=1)
# 自己的事把她供得很足时，"没人说话"不必立刻算寂寞（见 _derive_mood）
_LONELY_SHIELD = 0.15
# 但超过这么久没人说话，再开心也会想找人 —— 寂寞是关系状态，不会因为
# 她一个人过得好就消失（否则 P2 之后"她多久都不会想你"）
_LONELY_HARD_GAP = timedelta(hours=3)
# 多久没互动就把连续互动计数清零（旧实现的名字是 _FORGET_GAP，那时它
# 连 valence 一起抹掉 —— 见 _load 里的说明）
_RESET_STREAK_GAP = timedelta(hours=6)
# 事件作用于 valence 的强度（见 her-own-life 设计稿 §5.1）
_EVENT_GAIN = 0.15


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
        self._last_decay_at: datetime = datetime.now()
        self._consecutive_positive: int = 0
        self._consecutive_negative: int = 0
        self._persistence_path = data_root() / "memories" / f"{persona}_mood.json"
        self._file_sig: Optional[int] = None
        self._load()

    @property
    def mood(self) -> str:
        return self.effective_mood()

    @property
    def valence(self) -> float:
        self._refresh()
        return self._mood_valence

    # ── 跨实例同步 ──

    def _refresh(self, now: Optional[datetime] = None) -> None:
        """采纳磁盘上别的实例写过的更新（last-writer-wins），再按时间衰减。

        两个 ChatManager 实例（桌面端 / QQ 侧）各自持有一个 MoodEngine，
        内存各算各的。没有这一步，谁最后落盘谁覆盖，另一边永远看不到。

        ``now`` 允许注入：测试与离线补算会传一个虚构的"现在"，那时用真实
        时间衰减会把时间轴搞乱（先用真实 now 衰减到 2026-10，再写回 2026-09
        的 now，下次就会衰减一整年）。
        """
        now = now or datetime.now()
        try:
            sig = self._persistence_path.stat().st_mtime_ns
        except OSError:
            sig = None
        if sig is not None and sig != self._file_sig:
            # 重读会顺带把 ``_last_decay_at`` 还原成文件里记的那次，而不是"现在"。
            # 千万不要在这之后覆盖它 —— 否则"对方写完之后到现在"这段真实
            # 经过的时间就被白送掉了，两个实例频繁互相刷新时心情几乎不衰减。
            self._load()
        self._decay_to(now)

    def _decay_to(self, now: datetime) -> None:
        """把 valence 按真实经过时间衰减。

        幂等：同一个 ``now`` 重复调用不会再变。这意味着"读"可以随便发生，
        不会因为读了 20 次就把心情读没了 —— 正是旧实现最要命的地方。
        """
        elapsed_h = (now - self._last_decay_at).total_seconds() / 3600.0
        if elapsed_h <= 0:
            # 时间倒流（注入 now 早于 / 时钟被调）不倒扣心情，但也不改起点 ——
            # 改了会让下一次正向衰减的跨度变短，等于偷偷把心情续了命。
            return
        self._mood_valence = clamp(
            self._mood_valence * (0.98 ** (elapsed_h / _DECAY_UNIT_HOURS)),
            -1.0, 1.0,
        )
        self._last_decay_at = now

    # ── 状态更新 ──

    def update(self, user_emotion: EmotionState, interaction_quality: float = 0.5,
               now: Optional[datetime] = None):
        """根据用户情感和互动质量更新心情

        Args:
            user_emotion: 用户当前情感状态
            interaction_quality: 互动质量 0.0~1.0
                - 1.0: 用户很开心、聊得很投机
                - 0.5: 正常对话
                - 0.0: 用户在骂人、或完全敷衍
            now: 注入用的"现在"（测试/补算用），默认真实时间
        """
        now = now or datetime.now()
        self._refresh(now)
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

        # 更新心情效价（衰减已在 _refresh 里按真实时间算过）
        self._mood_valence = clamp(
            self._mood_valence + contagion + quality_effect,
            -1.0, 1.0
        )

        # 映射到心情状态（先把"刚说过话"记下来，否则 _derive_mood 会按
        # 上一次互动算，把刚聊完的人判成 lonely —— 落盘的 mood 与 valence
        # 会互相矛盾，外部读文件的人只能猜哪个算数）
        self._last_interaction = now
        old_mood = self._mood
        self._mood = self._derive_mood(now)

        # 记录心情变化
        if old_mood != self._mood:
            self._last_mood_change = now

        self._save()

    def apply_event(self, valence: float, source: str = "life",
                    weight: float = 1.0, now: Optional[datetime] = None) -> None:
        """生活事件对心情的低强度影响（与 update 的情感传染分开走）

        ``update`` 吃的是"和她说话的人的情绪"，本方法吃的是"她自己经历了
        什么"。强度固定为 ``0.15 * weight``：一件小事不该顶掉一场长谈，
        但连着几件事应该能看出来。

        Args:
            valence: -1.0 ~ +1.0，事件对她而言是好是坏
            source: 事件来源，仅用于日志/排障（life / catchup / game）
            weight: 权重，补算场景传 0.5 防止补齐三天把 valence 顶到极端
            now: 注入用的"现在"
        """
        now = now or datetime.now()
        self._refresh(now)
        delta = clamp(valence, -1.0, 1.0) * _EVENT_GAIN * max(0.0, weight)
        if delta == 0:
            return
        old_mood = self._mood
        self._mood_valence = clamp(self._mood_valence + delta, -1.0, 1.0)
        # 生活事件不算"有人陪她说话"：不改 last_interaction，只用现在的
        # valence 重算一次 mood（所以独自过了半天，心情可能是 happy 但状态
        # 仍是 lonely —— 这正是"一个人过得好但没人分享"的样子）。
        self._mood = self._derive_mood(now)
        if old_mood != self._mood:
            self._last_mood_change = now
        self._save()

    # ── 状态推导 ──

    def _derive_mood(self, now: datetime) -> str:
        """由 valence + 距离上次互动多久，推导出心情名。不写盘。"""
        # 寂寞是"关系状态"，不是情绪效价：超过 1 小时没人说话就算寂寞，
        # 与 valence 高低无关（沿用旧实现的口径，只是改成推导而非赋值）。
        #
        # 但 2026-10-21 P2 加了一道"盾"：valence 明显为正时，一小时的寂寞
        # 先不算 —— 她刚打完一把赢得漂亮的排位（apply_event 推了 +0.45），
        # 只要一小时没人说话，旧规则就把心情盖成 lonely，事件对心情的影响
        # 一次都留不下来。"一个人过得好、只是没人分享"本来就该是
        # "心情不错 + 没人说话"，不是"寂寞"。
        #
        # 盾有上限：超过 _LONELY_HARD_GAP 再开心也会想找人。寂寞是关系
        # 状态，不该因为她一个人过得充实就永久消失 —— 否则 P2 之后她会
        # 多久都不想人，那不是"有自己的生活"，那是"不需要用户"。
        gap = now - self._last_interaction
        if gap > _LONELY_HARD_GAP:
            return "lonely"
        if gap > _LONELY_GAP and self._mood_valence <= _LONELY_SHIELD:
            return "lonely"
        if self._mood_valence > 0.3:
            return "happy"
        if self._mood_valence > -0.15:
            return "calm"
        if self._mood_valence > -0.4:
            return "annoyed"
        return "cold"

    def effective_mood(self, now: Optional[datetime] = None) -> str:
        """当前心情（已按时间衰减 + 寂寞推导），不产生任何写入。"""
        self._refresh()
        return self._derive_mood(now or datetime.now())

    def check_loneliness(self) -> bool:
        """现在算不算寂寞 —— 纯查询，不写盘、不改状态。

        旧实现在这里 ``self._mood = "lonely"`` 并落盘，导致"谁先跑定时器
        谁定义她的心情"。改成查询后，心情完全由 ``last_interaction`` 和
        ``valence`` 推导，两个实例读同一个文件必然得到同一个答案。
        """
        return self.effective_mood() == "lonely"

    def recover_from_loneliness(self):
        """用户回来聊天了 —— 从寂寞里缓过来（这是真的状态变化，会写盘）"""
        now = datetime.now()
        self._refresh(now)
        if self._derive_mood(now) != "lonely":
            return
        self._mood_valence = max(self._mood_valence, 0.1)  # 轻微正面（开心有人来了）
        self._last_interaction = now
        self._last_mood_change = now
        self._mood = self._derive_mood(now)
        self._save()

    def get_modifiers(self) -> dict:
        """获取当前心情对回复的修正参数"""
        return MOOD_MODIFIERS.get(self.effective_mood(), MOOD_MODIFIERS["calm"])

    def get_description(self) -> str:
        """获取心情的自然语言描述（注入system prompt）"""
        mood = self.effective_mood()
        return MOOD_DESCRIPTIONS.get(mood, MOOD_DESCRIPTIONS["calm"])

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

    # ── 持久化 ──

    def _load(self) -> bool:
        """从磁盘读心情状态。返回 True 表示读到了内容。"""
        if not self._persistence_path.exists():
            self._file_sig = None
            return False
        try:
            sig = self._persistence_path.stat().st_mtime_ns
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._mood = data.get("mood", "calm")
            self._mood_valence = data.get("valence", 0.0)
            self._last_interaction = datetime.fromisoformat(
                data.get("last_interaction", datetime.now().isoformat())
            )
            changed = data.get("last_mood_change")
            if changed:
                self._last_mood_change = datetime.fromisoformat(changed)
            decay_at = data.get("last_decay_at")
            # 老文件没有 last_decay_at：不能拿"现在"当起点（会白送一次衰减），
            # 用 last_interaction 兜底，那也是它最后一次被真实改变的时刻。
            self._last_decay_at = (
                datetime.fromisoformat(decay_at) if decay_at else self._last_interaction
            )
            self._consecutive_positive = int(data.get("consecutive_positive", 0) or 0)
            self._consecutive_negative = int(data.get("consecutive_negative", 0) or 0)
            self._file_sig = sig
            # 睡一觉清掉的应该是"连续互动计数"，不是 valence 本身。
            #
            # 旧实现在这里把 valence 直接归零（`_FORGET_GAP`），依据是"没人
            # 说话就忘掉"—— 那是"心情只由对话驱动"时代的写法。P2 之后
            # valence 还承载她自己生活事件的意义：她一个人过了三天，中间
            # 赢了几把排位，构造实例时一读文件就被清零，等于生活对心情的
            # 影响在每次启动时被抹一次。衰减已经由 `_decay_to` 按真实时间
            # 做了，这里不再重复惩罚。
            if datetime.now() - self._last_interaction > _RESET_STREAK_GAP:
                self._consecutive_positive = 0
                self._consecutive_negative = 0
            return True
        except (OSError, ValueError, TypeError):
            self._file_sig = None
            return False

    def _save(self):
        """保存心情状态到磁盘"""
        try:
            self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
            now = datetime.now()
            data = {
                "mood": self._mood,
                "valence": round(self._mood_valence, 3),
                "last_interaction": self._last_interaction.isoformat(),
                "last_mood_change": self._last_mood_change.isoformat(),
                "last_decay_at": self._last_decay_at.isoformat(),
                "consecutive_positive": self._consecutive_positive,
                "consecutive_negative": self._consecutive_negative,
                "saved_at": now.isoformat(),
            }
            # 原子写：tmp + fsync + os.replace（见 utils/atomic_json.py）
            from ..utils.atomic_json import save_json_atomic
            save_json_atomic(self._persistence_path, data)
            try:
                self._file_sig = self._persistence_path.stat().st_mtime_ns
            except OSError:
                self._file_sig = None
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
        self._last_decay_at = self._last_interaction
        self._save()
