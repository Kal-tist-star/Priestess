"""内稳态 —— 她的"身体需求"，按真实时间自己涨落。

为什么需要
----------
心情（`MoodEngine`）回答"她现在高不高兴"，性格（`PersonalityCore`）回答"她天生
是什么人"。两者都是**事件驱动**的：没人找她说话，两条曲线就静止 —— 她可以连续
十二小时保持"平静"，这在人身上不会发生。

真实的人有底层的生理节律：饿、困、闷、乏。它不依赖你说过什么，只依赖时间流逝。
你把程序关三天再打开，她该饿还是饿。这一层就是内稳态。

四维（都按**真实流逝时间**演化，不按 tick 次数）
    energy   能量   —— 睡觉回，熬夜掉
    social   社交   —— 聊天回，无人理掉
    novelty  新鲜感 —— 学新东西回，重复对话掉
    fatigue  疲劳   —— 熬夜涨，休息掉（**方向相反：越高越差**）

为什么按真实时间而不是按 tick
----------------------------
`MoodEngine` 的模块注释里已经踩过这个坑：旧实现"每次 update 乘 0.98"，衰减速率
于是绑在调用次数上 —— 没人找她的夜里衰减为零，5 分钟一次的定时器反而在"消耗"
心情。那是计数器不是情绪。这里同样处理：`tick()` 只接受"现在几点"，用
`now - _last_tick` 算真实间隔，进程没开的那段时间照样补算（设 72 小时上限，
防止关机一个月回来全部见底）。

落盘契约（与 `MoodEngine` 同一套）
    · 读前先 `_refresh()`：QQ 侧喂过她，桌面端要看得见
    · 写前也要 `_refresh()`：这些状态全是"读旧 + 改 + 整份覆盖"
    · `tick()` 不落盘，只标脏；由心跳每 5 分钟 `flush()` 一次 —— 20 秒一写
      是没必要的 IO，而丢几分钟的衰减无所谓
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Dict, Optional

from ..models.emotion_state import clamp
from ..utils.atomic_json import save_json_atomic
from ..utils.path_utils import data_root
from ..utils.synced_json import SyncedJsonState

__all__ = ["Homeostasis", "HOMEOSTASIS_EVENTS", "HOMEOSTASIS_LABELS"]

# 事件 -> 一次喂多少。amount 可被调用方缩放（例如"聊了三轮"传 3.0）。
HOMEOSTASIS_EVENTS: Dict[str, Dict[str, float]] = {
    # 用户跟她说了话：有人陪（社交上升），但也在消耗一点精力
    "chat":     {"social": +0.060, "novelty": +0.020, "energy": -0.005},
    # 她的话被接住了（用户回了她主动发的消息）：这一格最补社交
    "reply":    {"social": +0.080, "novelty": +0.010},
    # 学到了/看到了新东西
    "novelty":  {"novelty": +0.150},
    # 休息 / 睡觉
    "rest":     {"energy": +0.150, "fatigue": -0.250},
    # 被连续打扰（半夜连发、狂戳）
    "disturb":  {"energy": -0.030, "fatigue": +0.020},
}

HOMEOSTASIS_LABELS = {
    "energy": "能量",
    "social": "社交",
    "novelty": "新鲜感",
    "fatigue": "疲劳",
}


class Homeostasis(SyncedJsonState):
    """四维身体需求。所有公开方法都可从桌面端 / QQ 侧任意实例安全调用。"""

    SETPOINTS: Dict[str, float] = {
        "energy": 0.80,
        "social": 0.60,
        "novelty": 0.50,
        "fatigue": 0.10,
    }

    # 每小时变化率。疲劳为正（越攒越累），其余为负（越用越少）。
    RATES_PER_HOUR: Dict[str, float] = {
        "energy": -0.012,
        "social": -0.030,
        "novelty": -0.050,
        "fatigue": +0.020,
    }

    # 深夜只加速"体力类"两条。社交连接和新鲜感不该因为她睡了而掉得更快。
    NIGHT_SENSITIVE = ("energy", "fatigue")
    NIGHT_START_HOUR = 23
    NIGHT_END_HOUR = 6
    NIGHT_MULTIPLIER = 2.0

    # 补算上限：关机一个月回来，不该一睁眼就是 0
    MAX_GAP_HOURS = 72.0

    # 缺口低于这个值不算"有需求"，避免每句话都提示"她有点饿"
    NEED_EPSILON = 0.12

    # ── 两条自恢复 ──
    #
    # 纯衰减会给两个坑：新鲜感只掉不涨，一周后就永远停在"缺新鲜感"，那句
    # prompt 提示变成噪音；能量同理，会永久见底。所以给两处翻转：
    #
    # ① 新鲜感见底时她会自己找乐子（翻旧照片、戳桌宠、听歌）—— 独处本来
    #    就有一点微小输入，不是零。
    # ② 深夜且能量见底，她真的会睡着 —— 此时能量回升、疲劳下降。
    #    注意这与"深夜加速衰减"不矛盾：在聊天的夜里她在陪你熬（衰减 ×2），
    #    没人理她的夜里她会睡（翻正）。两件事靠能量值本身区分。
    SELF_ENTERTAIN_BELOW = 0.20
    SELF_ENTERTAIN_RATE = +0.010
    SLEEP_BELOW = 0.30
    SLEEP_ENERGY_RATE = +0.030
    SLEEP_FATIGUE_RATE = -0.030

    _sync_path_attr = "_persistence_path"

    def __init__(self, persona: str):
        self._persona = persona
        self._values: Dict[str, float] = dict(self.SETPOINTS)
        self._last_tick: datetime = datetime.now()
        self._persistence_path = data_root() / "memories" / f"{persona}_homeostasis.json"
        self._file_sig: Optional[int] = None
        self._dirty = False
        self._load()
        self._note_signature()

    # ── 读 ──

    def __str__(self) -> str:
        return f"Homeostasis({self._persona}: {self.state()})"

    def state(self) -> Dict[str, float]:
        """当前四维取值（0..1）。读前同步别人的写入。"""
        self._refresh()
        return dict(self._values)

    def needs(self) -> Dict[str, float]:
        """返回**缺口**：值离开设定点、且超过 `NEED_EPSILON` 的那几维。

        疲劳的方向与另外三维相反 —— 高于设定点才算缺。
        """
        self._refresh()
        out: Dict[str, float] = {}
        for key, setpoint in self.SETPOINTS.items():
            gap = (self._values[key] - setpoint) if key == "fatigue" else (setpoint - self._values[key])
            if gap > self.NEED_EPSILON:
                out[key] = round(gap, 3)
        return out

    def dominant_need(self) -> Optional[str]:
        """最缺的那一维。没有明显缺口时返回 None（别硬编一个需求出来）。"""
        needs = self.needs()
        if not needs:
            return None
        return max(needs, key=lambda k: needs[k])

    def describe_for_prompt(self) -> str:
        """给 system prompt 用的一段话。没有明显需求时返回空串。

        刻意不写数值 —— 数字会让模型开始复述"我的能量是 0.37"，
        要的是她**表现**出累，不是**汇报**累。
        """
        need = self.dominant_need()
        if need is None:
            return ""
        state = self.state()
        if need == "energy":
            text = "你现在有点没精神，说话会更短、更懒。"
        elif need == "social":
            text = "你已经挺久没跟人说话了，有点想找人聊两句。"
        elif need == "novelty":
            text = "最近聊的东西有点重复，你有点提不起劲，想换点新鲜的。"
        else:  # fatigue
            text = "你现在很累，反应会慢半拍，不想多费脑子。"
        # 两条都缺时补一句，最多说两个，再多就变成念账单
        others = [k for k in self.needs() if k != need]
        if others:
            extra = HOMEOSTASIS_LABELS.get(others[0], "")
            if extra:
                text += f"（另外{extra}也不足）"
        _ = state  # 保留：将来若要把数值写进调试面板，这里就是入口
        return text

    # ── 写 ──

    def tick(self, now: Optional[datetime] = None) -> Dict[str, float]:
        """按真实流逝时间推进四维。幂等：同一时刻调两次不会多掉。"""
        self._refresh()
        now = now or datetime.now()
        last = self._last_tick
        if now <= last:
            return dict(self._values)

        gap_hours = (now - last).total_seconds() / 3600.0
        gap_hours = min(gap_hours, self.MAX_GAP_HOURS)

        # 逐四分之一小时步进：夜里那段要乘倍数，跨午夜时才算得准。
        # 步长比 1 小时更细，是为了让"两处自恢复"的翻转点落在更接近的位置 ——
        # 大步 vs 小步的差异只在翻转点附近有一小时级的误差，实际运行是
        # 20 秒一拍（≈1/180 小时），永远走不到那个尺度。
        remaining = gap_hours
        cursor = last
        while remaining > 1e-9:
            step = min(remaining, 0.25)
            night = self._is_night(cursor)
            for key in self.RATES_PER_HOUR:
                mult = self.NIGHT_MULTIPLIER if (night and key in self.NIGHT_SENSITIVE) else 1.0
                rate = self._effective_rate(key, night)
                self._values[key] = clamp(self._values[key] + rate * step * mult, 0.0, 1.0)
            cursor += timedelta(hours=step)
            remaining -= step

        self._last_tick = now
        self._dirty = True
        return dict(self._values)

    def satisfy(self, kind: str, amount: float = 1.0) -> Dict[str, float]:
        """喂一次。`kind` 取 `HOMEOSTASIS_EVENTS` 的键。

        未知事件不抛异常（调错不该让聊天链路挂），只当没喂。
        """
        self._refresh()
        self.tick()
        deltas = HOMEOSTASIS_EVENTS.get(kind)
        if deltas:
            for key, delta in deltas.items():
                if key in self._values:
                    self._values[key] = clamp(self._values[key] + delta * amount, 0.0, 1.0)
            self._dirty = True
        return dict(self._values)

    def flush(self) -> bool:
        """把积攒的脏状态落盘。心跳每 5 分钟调一次；退出时调一次。"""
        if not self._dirty:
            return False
        self._save()
        return True

    # ── 内部 ──

    @classmethod
    def _is_night(cls, moment: datetime) -> bool:
        hour = moment.hour
        return hour >= cls.NIGHT_START_HOUR or hour < cls.NIGHT_END_HOUR

    def _effective_rate(self, key: str, night: bool) -> float:
        """这一小时该用哪个速率。两处自恢复见类常量的注释。"""
        if key == "novelty" and self._values[key] < self.SELF_ENTERTAIN_BELOW:
            return self.SELF_ENTERTAIN_RATE
        if night and self._values["energy"] < self.SLEEP_BELOW:
            if key == "energy":
                return self.SLEEP_ENERGY_RATE
            if key == "fatigue":
                return self.SLEEP_FATIGUE_RATE
        return self.RATES_PER_HOUR[key]

    def _load(self) -> bool:
        if not self._persistence_path.exists():
            self._file_sig = None
            return False
        try:
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            values = data.get("values") or {}
            for key, setpoint in self.SETPOINTS.items():
                raw = values.get(key, setpoint)
                try:
                    self._values[key] = clamp(float(raw), 0.0, 1.0)
                except (TypeError, ValueError):
                    self._values[key] = setpoint
            stamp = data.get("last_tick")
            self._last_tick = datetime.fromisoformat(stamp) if stamp else datetime.now()
        except Exception:
            # 文件坏了就当没存过；内稳态丢一份不影响聊天
            self._values = dict(self.SETPOINTS)
            self._last_tick = datetime.now()
            self._file_sig = None
            return False
        try:
            self._file_sig = self._persistence_path.stat().st_mtime_ns
        except OSError:
            self._file_sig = None
        return True

    def _save(self) -> None:
        try:
            save_json_atomic(self._persistence_path, {
                "persona": self._persona,
                "values": {k: round(v, 4) for k, v in self._values.items()},
                "last_tick": self._last_tick.isoformat(),
                "saved_at": datetime.now().isoformat(),
            })
            self._note_signature()
            self._dirty = False
        except Exception:
            # 落盘失败不该打断心跳
            pass
