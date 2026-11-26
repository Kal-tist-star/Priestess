# -*- coding: utf-8 -*-
"""生活模拟层（批次 6, B 方案 → her-own-life P1 骨架）

设计:
· 懒触发: 每轮对话检查距上次模拟 ≥ _MIN_GAP_HOURS(默认 4h) → 后台跑一次;
  开关 PURESIS_LIFE_SIM(默认 1, 判定在调用方); 仅 API 提供商(同 fact_extractor);
· 日程表: config/persona_life_schedules.py 按角色人设定制时段活动池,
  采样排除上次活动(连续性), 未登记角色走 default 兜底;
· 生成: LLM 以「时段+事件+她的心情+最近对话」写一两句第一人称生活片段,
  贴人设口吻;
· 产出: {persona}_life.json(schema 2: events + recent 兼容 + last_activity
  + last_sim), 注入 prompt「你最近的生活 / 你现在」段(空 → 零预算);
· 失败静默; 测试路径可注入(不碰真实 data/)。

## 落盘契约（2026-10-21 B 路线第二批）

生活是**人设级**状态, 不是会话级: 她在 QQ 上过了一个下午, 桌面端应该知道。
两个 ChatManager 实例各持一个 LifeSimulator, 所以:

1. **读前先同步**: `_refresh()` 比 `st_mtime_ns`, 文件比内存新就重读。没有这一步,
   桌面端那份缓存会一直显示"上次对话时"的旧片段, 而 QQ 侧早就过了三段生活。
2. **写前先同步**: `append_event()` / `apply()` 在追加前也要 `_refresh()`。它是
   "读旧 + 追加 + 整份覆盖", 不先重读就会把另一实例刚写进去的片段直接覆盖掉
   —— 这不只是"看不到", 是**真的丢了**。

## schema 2（2026-10-21 her-own-life P1）

旧版只有 `recent`（5 条纯字符串）, 没有时间轴、没有效价、没有"这条说过没说"
的标记 —— 于是"她有自己生活"只能靠对话触发, 关机那几天在她那边等于没发生。

schema 2 新增 `events`（结构化, cap 50）, 每条带 `ts/slot/activity/text/say/
valence/duration_min/source/shared`:

- `text`: 陈述句, 进系统提示（她跟自己说话的口吻）。
- `say`: **对他说的话**, 预生成 —— `ProactiveSystem.check()` 是同步的, 不能 await。
- `shared`: 一次性标记, 分享过就不再挑（防复读）。
- `duration_min`: 用于"她现在在忙吗"; 0 表示不知道时长, 不参与判定。

旧文件不迁移也能读: `_load()` 遇到 schema<2 时把 `recent` 逐条补成 events
（`ts=last_sim`, `source="migrated"`, `shared=True` —— 旧片段不该被当成新事
分享出去）, 首次保存时写 `schema: 2`。
"""
import json
import random
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from config.persona_life_schedules import get_slot, valence_from_text

_MIN_GAP_HOURS = 4
_RECENT_CAP = 5
_EVENTS_CAP = 50
_FRAG_MIN, _FRAG_MAX = 8, 80
_SCHEMA_VERSION = 2

# 需要"做完这一把才理人"的活动（命中任一子串即不可打断）
_NON_INTERRUPTIBLE = ("排位", "推图", "赶报告", "入侵", "调试", "开会", "加班")

# 时段名 → 更自然的口语后缀（"昨天" + "夜晚" = "昨晚"，不是"昨天夜晚"）
_SLOT_WORD = {
    "深夜": "凌晨", "早晨": "早上", "上午": "上午", "中午": "中午",
    "下午": "下午", "傍晚": "傍晚", "夜晚": "晚上",
}
# "今天" + 时段 的口语缩写
_TODAY_SHORT = {"早晨": "今早", "早上": "今早", "晚上": "今晚"}


def _new_event_id(ts: datetime) -> str:
    """事件 id：时间戳可读 + 4 位随机（同一秒补算多条时不撞）"""
    return f"ev_{ts:%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:4]}"


def _parse_ts(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@dataclass
class LifeEvent:
    """一条生活事件。

    刻意做成 dict 可往返（`to_dict` / `from_dict`）而不是自定义 JSON 编解码：
    落盘文件要能被人直接 `cat` 看懂，排障时不用猜字段名。
    """

    ts: str
    text: str
    activity: str = ""
    slot: str = ""
    say: str = ""
    valence: float = 0.0
    duration_min: int = 0
    source: str = "tick"
    shared: bool = False
    shared_at: Optional[str] = None
    interrupted: bool = False
    id: str = ""

    def __post_init__(self):
        if not self.id:
            ts = _parse_ts(self.ts)
            self.id = _new_event_id(ts or datetime.now())

    def to_dict(self) -> dict:
        # `ts` 统一落成 ISO 字符串：构造函数允许传 datetime（调用方顺手），
        # 但 `json.dump` 不认 datetime —— 让它漏下去，整条 `append_event`
        # 会在 `_write` 里被 `except Exception` 吞成 False，表现成"事件写了
        # 但没写进去"，极难查。
        ts = self.ts
        if isinstance(ts, datetime):
            ts = ts.isoformat()
        return {
            "id": self.id,
            "ts": ts,
            "slot": self.slot,
            "activity": self.activity,
            "text": self.text,
            "say": self.say,
            "valence": self.valence,
            "duration_min": self.duration_min,
            "source": self.source,
            "shared": self.shared,
            "shared_at": self.shared_at,
            "interrupted": self.interrupted,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "LifeEvent":
        return cls(
            ts=raw.get("ts") or "",
            text=raw.get("text") or "",
            activity=raw.get("activity") or "",
            slot=raw.get("slot") or "",
            say=raw.get("say") or "",
            valence=float(raw.get("valence") or 0.0),
            duration_min=int(raw.get("duration_min") or 0),
            source=raw.get("source") or "tick",
            shared=bool(raw.get("shared")),
            shared_at=raw.get("shared_at"),
            interrupted=bool(raw.get("interrupted")),
            id=raw.get("id") or "",
        )


def build_prompt(persona_name: str, slot: dict, activity: str,
                 mood_desc: str, recent_dialog: str) -> str:
    """构造生活片段生成提示词: 第一人称 + 人设口吻 + 具体不空泛"""
    hh = datetime.now().strftime("%H:%M")
    lines = [
        f"你是{persona_name}。用一两句话写下你刚才在做什么、顺带在想什么。",
        "要求：第一人称、贴合你的说话习惯、写具体的事（别空泛）、不超过 60 字。",
        "只输出正文，不要引号，不要任何其他内容。\n",
        f"[当前时段] {slot['label']} {hh}",
        f"[日程事件] 你{activity}",
    ]
    if mood_desc:
        lines.append(f"[你的心情] {mood_desc}")
    if recent_dialog:
        lines.append(f"[最近你和他的对话]\n{recent_dialog[:200]}")
    return "\n".join(lines)


def build_catchup_prompt(persona_name: str, gap_hours: float, slot_label: str,
                         activity: str, count: int, now: datetime) -> str:
    """离线补算提示词 —— 一次调用产出多条锚点（成本上限 §4.2 硬约束）。

    诚实性约束（§4.3）：空白期长时只许写"这几天大概在……"，**不得编造具体
    时间点、具体对话、具体人名**。这条不是道德洁癖: 空白期她确实什么都没经历,
    编出来的细节一旦被你追问就会露馅, 比"记混了"更假。
    """
    if gap_hours >= 72:
        span = f"大概 {gap_hours / 24:.0f} 天"
        honesty = ("这段时间太久，你记不清细节了 —— 只能写个大概的概括，"
                   "绝对不要编造具体的时间点、具体说过的话、具体的人名。"
                   "允许承认记混了。")
    elif gap_hours >= 6:
        span = f"差不多 {gap_hours / 24:.1f} 天"
        honesty = "你可以写这几段时间大概在做什么，别编具体对话和人名。"
    else:
        span = f"{gap_hours:.1f} 小时"
        honesty = "写这段时间里大概做了什么，自然一点就行。"

    lines = [
        f"你是{persona_name}。你刚回来 / 刚醒过来，中间空了{span}没跟人说话。",
        f"现在是 {now:%m月%d日 %H:%M}（{slot_label}）。",
        f"请写 {count} 条这段时间的生活片段，从现在往回排。",
        "每条一行，格式严格是：`时间|第一人称正文`，时间是相对说法"
        "（如 `刚刚` / `今天下午` / `昨天晚上` / `3天前`）。",
        "正文一到两句话、不超过 60 字、贴合你的说话习惯、写具体的事。",
        honesty,
        "只输出这几行，不要编号，不要任何其他内容。\n",
        f"[你最近可能在做的事] {activity}",
    ]
    return "\n".join(lines)


def parse_fragment(text: str) -> str:
    """鲁棒清洗: 剥围栏/引号 → 校验长度(_FRAG_MIN.._FRAG_MAX) → 不合格返回 """""
    if not text:
        return ""
    t = re.sub(r"```[a-zA-Z]*", "", text).strip()
    t = t.strip().strip("\"'“”‘’「」『』").strip()
    if not (_FRAG_MIN <= len(t) <= _FRAG_MAX):
        return ""
    return t


def parse_catchup(text: str) -> list:
    """解析补算输出: `时间|正文` 每行一条 → [(时间说法, 正文)]

    宽松解析: 没有 `|` 的行整行当正文; 正文过短/过长的行丢掉（沿用
    `parse_fragment` 的口径, 不因为一条坏行废掉整次补算）。
    """
    out = []
    for raw in (text or "").splitlines():
        line = re.sub(r"^\s*(?:[-*·]|\d+[.、)])\s*", "", raw.strip())
        if not line:
            continue
        if "|" in line:
            when, _, body = line.partition("|")
            body = parse_fragment(body)
            when = when.strip().strip("[]【】")
            if body:
                out.append((when, body))
        else:
            body = parse_fragment(line)
            if body:
                out.append(("", body))
    return out


def pick_activity(slot: dict, exclude: str = None) -> str:
    """从时段池采样, 排除上次活动(连续性); 池单元素时直接返回"""
    pool = [a for a in slot["activities"] if a != exclude] or list(slot["activities"])
    return random.choice(pool)


def _slot_word(slot_label: str) -> str:
    return _SLOT_WORD.get(slot_label, slot_label or "")


def _event_label(ts: datetime, slot_label: str, now: datetime) -> str:
    """事件的时间标签："昨晚" / "今天下午" / "3天前"。

    日期部分**委托** `utils.relative_time.relative_time_cn`（全仓唯一一把尺，
    与情景记忆同口径）；只在"今天/昨天"这两种能定位到时段的情况下补时段后缀。
    更早的事件不补 —— "3天前的下午"没有信息量，反而像在硬凑细节。
    """
    from ..utils.relative_time import relative_time_cn
    base = relative_time_cn(ts.isoformat(), now=now)
    # `relative_time_cn` 的粒度是"经过了多少天"(delta.days)，不是自然日。
    # 昨晚 22 点到今天下午只过了 17 小时 → 它会说"今天"，于是"昨晚看漫画"
    # 变成"今天看漫画"。这里只补自然日这一层：跨了午夜就说昨天。
    if base == "今天" and ts.date() != now.date():
        base = "昨天"
    if base not in ("今天", "昨天"):
        return base
    word = _slot_word(slot_label) or _slot_word(
        get_slot("", ts.hour)["label"])
    if not word:
        return base
    if base == "今天":
        return _TODAY_SHORT.get(word, "今天" + word)
    # 昨天 + 晚上 / 凌晨
    if word == "晚上":
        return "昨晚"
    if word == "凌晨":
        return "昨晚"
    return "昨天" + word


def _trim_events(events: list) -> list:
    """容量裁剪: 超 50 条时**优先丢已分享的**（未分享的先留着, 那才是素材）。

    从旧往新扫，已分享的先丢；已分享的不够丢时再从最旧的开始丢。
    顺序始终保留 —— 交换两条事件的时间序会让"最近一条"变成随机结果。
    """
    if len(events) <= _EVENTS_CAP:
        return events
    drop = len(events) - _EVENTS_CAP
    keep = []
    for ev in events:
        if drop > 0 and ev.get("shared"):
            drop -= 1
            continue
        keep.append(ev)
    if drop > 0:
        keep = keep[drop:]
    return keep


from ..utils.state_lock import locked_state


class LifeSimulator:
    """per-persona 生活事件管理器: 装载/落盘/注入文本/冷却判定/在忙判定"""

    def __init__(self, persona: str, path=None):
        from ..utils.path_utils import data_root
        self._persona = persona
        self._path = path or (data_root() / "memories" / f"{persona}_life.json")
        self._data = self._empty_data()
        self._file_sig: int = None
        self._taps = None            # A 线 P4: 连续被打扰计数 (event_id, n), 只活这一次
        self._load()

    @staticmethod
    def _empty_data() -> dict:
        return {
            "schema": _SCHEMA_VERSION,
            "recent": [],
            "last_activity": None,
            "last_sim": None,
            "events": [],
        }

    @property
    def data(self) -> dict:
        self._refresh()
        return self._data

    @property
    def path(self):
        return self._path

    @property
    def persona(self) -> str:
        return self._persona

    def _refresh(self, force=False) -> None:
        """采纳磁盘上别的实例写过的事件（人设级状态，多实例共用）。

        桌面端和 QQ 侧各持一个 LifeSimulator。没有这一步，两边都在"读旧 +
        追加 + 整份覆盖"，先写的那份会被后写的静默盖掉 —— 不是看不到，是丢了。
        写之前也必须先刷新，理由同上。

        `_path` 缺失（`__new__` 造的半对象 / 纯逻辑单测）时直接跳过：这类对象
        没有落点，也就没有"别人的写入"要采纳。
        """
        path = getattr(self, "_path", None)
        if path is None:
            return
        if force:
            self._load()
            return
        try:
            sig = path.stat().st_mtime_ns
        except OSError:
            return
        if sig != getattr(self, "_file_sig", None):
            self._load()

    def should_run(self, now: datetime = None, min_gap_hours: int = _MIN_GAP_HOURS) -> bool:
        """懒触发判定: 首次(无 last_sim)必跑; 距上次 ≥ min_gap_hours 才跑"""
        self._refresh()
        if not self._data.get("last_sim"):
            return True
        last = _parse_ts(self._data["last_sim"])
        if last is None:
            return True
        now = now or datetime.now()
        return (now - last).total_seconds() >= min_gap_hours * 3600

    def _events(self) -> list:
        evs = self._data.get("events")
        return evs if isinstance(evs, list) else []

    @locked_state
    def append_event(self, event, now: datetime = None) -> bool:
        """落盘一条事件（唯一写入口）: 先刷新 → 追加 → 裁剪 → 原子覆盖。

        所有入口（`LifeClock.tick` / `catch_up` / 旧 `apply`）都走这里，
        保证"原子写 + 容量裁剪"只有一处实现。`now` 缺省取事件的 ts。
        """
        if isinstance(event, LifeEvent):
            ev = event.to_dict()
        elif isinstance(event, dict):
            ev = LifeEvent.from_dict(event).to_dict()
        else:
            return False
        if not ev.get("text"):
            return False
        now = now or _parse_ts(ev.get("ts")) or datetime.now()
        # 先采纳别人的写入再追加，否则整份覆盖会把对方刚写的那条盖掉
        self._refresh(force=True)
        events = list(self._events())
        events.append(ev)
        events = _trim_events(events)
        recent = list(self._data.get("recent") or [])
        recent.append(ev["text"])
        data = {
            "schema": _SCHEMA_VERSION,
            "recent": recent[-_RECENT_CAP:],
            "last_activity": ev.get("activity") or self._data.get("last_activity"),
            "last_sim": now.isoformat(),
            "events": events,
        }
        return self._write(data)

    @locked_state
    def delete_entry(self, index: int) -> str:
        """删除真实事件，同时重建兼容 recent，避免已删除内容再次被召回。"""
        self._refresh(force=True)
        events = list(self._events())
        if not 0 <= index < len(events):
            raise IndexError("索引越界")
        removed = events.pop(index)
        data = dict(self._data)
        data["events"] = events
        data["recent"] = [event["text"] for event in events][-_RECENT_CAP:]
        if not self._write(data):
            raise OSError("生活片段保存失败")
        return removed["text"]

    @locked_state
    def clear(self) -> None:
        if not self._write(self._empty_data()):
            raise OSError("生活片段保存失败")

    def apply(self, fragment: str, activity: str, now: datetime = None) -> bool:
        """老入口（对话触发的懒模拟）—— 转成一条事件, 语义不再是"整份覆盖"。

        与时钟产的事件有一处刻意的不同: `shared=True` 且 `say=""`。
        它在**你刚说完话之后**生成, 拿去主动分享就成了"刚聊完又回来说我刚
        打完排位"的复读; `say` 为空则 §7.2 的兜底会直接跳过它。
        """
        if not fragment:
            return False
        now = now or datetime.now()
        ev = LifeEvent(
            ts=now.isoformat(),
            text=fragment,
            activity=activity or "",
            slot=get_slot(self._persona, now.hour)["label"],
            say="",
            valence=valence_from_text(fragment, 0.0),
            duration_min=0,          # 不知道时长 → 不参与"在忙"判定
            source="chat",
            shared=True,
        )
        return self.append_event(ev, now=now)

    @locked_state
    def mark_shared(self, event_id: str, now: datetime = None) -> bool:
        """标记一条事件已被分享（一次性, 防复读）"""
        self._refresh(force=True)
        now = now or datetime.now()
        hit = False
        events = []
        for ev in self._events():
            if ev.get("id") == event_id and not ev.get("shared"):
                ev = dict(ev)
                ev["shared"] = True
                ev["shared_at"] = now.isoformat()
                hit = True
            events.append(ev)
        if not hit:
            return False
        data = dict(self._data)
        data["schema"] = _SCHEMA_VERSION
        data["events"] = events
        return self._write(data)

    @locked_state
    def mark_interrupted(self, event_id: str = None, now: datetime = None) -> bool:
        """她被"打断"了（你连着发了几条, 她放下手里的事）—— 打标记, 不改调度。

        `event_id` 缺省取最近一条。不改 `duration_min`：被打断是事实,
        抹掉反而让"她刚才在忙什么"无从追溯。
        """
        self._refresh(force=True)
        events = self._events()
        if not events:
            return False
        target = event_id or events[-1].get("id")
        hit = False
        out = []
        for ev in events:
            if ev.get("id") == target and not ev.get("interrupted"):
                ev = dict(ev)
                ev["interrupted"] = True
                hit = True
            out.append(ev)
        if not hit:
            return False
        data = dict(self._data)
        data["schema"] = _SCHEMA_VERSION
        data["events"] = out
        return self._write(data)

    def current_activity(self, now: datetime = None) -> Optional[dict]:
        """她此刻在忙吗 —— 只影响话术, 不影响调度（不做延迟回复）。

        判据: 最近一条事件有 `duration_min > 0` 且 `now < ts + duration`
        且没被打断过。返回 `{activity, text, busy_until, interruptible, event_id}`。
        """
        self._refresh()
        events = self._events()
        if not events:
            return None
        ev = events[-1]
        if ev.get("interrupted"):
            return None
        dur = ev.get("duration_min") or 0
        if dur <= 0:
            return None
        ts = _parse_ts(ev.get("ts"))
        if ts is None:
            return None
        now = now or datetime.now()
        busy_until = ts + timedelta(minutes=dur)
        if now >= busy_until:
            return None
        activity = ev.get("activity") or ""
        return {
            "activity": activity,
            "text": ev.get("text") or "",
            "busy_until": busy_until,
            "interruptible": not any(w in activity for w in _NON_INTERRUPTIBLE),
            "event_id": ev.get("id"),
        }

    def note_user_tapped(self, now: datetime = None) -> bool:
        """你连着说了两句, 而她正卡在**不可打断**的事上 —— 她放下手柄。

        只有 `interruptible=False` 的活动需要"被中断": 可打断的活动本来就会
        自然停下, 再标记一次只是噪音。返回 True 表示这一次真的打断了
        （推心情由调用方做 —— 生活模拟器不知道 mood 的存在）。

        刻意不改 `duration_min`: 被打断是事实, 抹掉会让"她刚才在忙什么"
        无从追溯。这条只影响话术, 不延迟任何一条回复。
        """
        act = self.current_activity(now)
        if not act or act.get("interruptible"):
            self._taps = None
            return False
        taps = getattr(self, "_taps", None)
        if taps and taps[0] == act["event_id"]:
            n = taps[1] + 1
        else:
            n = 1
        if n < 2:
            self._taps = (act["event_id"], n)
            return False
        self._taps = None
        return self.mark_interrupted(act["event_id"], now)

    def recent_events(self, within_hours: float = 12.0, limit: int = 5,
                      now: datetime = None) -> list:
        """最近有 `text` 的生活事件，**不要求 `say`** —— 说说用。

        `unshared_event()` 是「告诉她主人」的挑法，要求预生成 `say`；说说
        是她自己写，只需要事实（时间/活动/正文/情绪值）。这里只读不写。
        """
        self._refresh()
        now = now or datetime.now()
        cutoff = now - timedelta(hours=within_hours)
        out = []
        for ev in self._events():
            if not str(ev.get("text") or "").strip():
                continue
            ts = _parse_ts(ev.get("ts"))
            if ts is None or ts < cutoff or ts > now:
                continue
            out.append(dict(ev))
        return out[-max(1, int(limit)):]

    def has_event_since(self, since, now: datetime = None) -> bool:
        """`since` 之后有没有新事件（since 可以是 datetime / ISO 串 / None）。"""
        self._refresh()
        now = now or datetime.now()
        if isinstance(since, str):
            since = _parse_ts(since)
        for ev in self._events():
            ts = _parse_ts(ev.get("ts"))
            if ts is None or ts > now:
                continue
            if since is None or ts > since:
                return True
        return False

    def unshared_event(self, within_hours: float = 6.0,
                       now: datetime = None) -> Optional[dict]:
        """挑一条可分享的事件 —— 未分享、有 say、在窗口内、最新的优先。

        给 `ProactiveSystem._check_share` 用。这里只读不写, 标记留给
        `mark_shared()`（先问"能不能发", 再发, 再标记; 反过来会在发送失败
        时白丢一条素材）。
        """
        self._refresh()
        now = now or datetime.now()
        cutoff = now - timedelta(hours=within_hours)
        best = None
        for ev in self._events():
            if ev.get("shared") or not ev.get("say"):
                continue
            ts = _parse_ts(ev.get("ts"))
            if ts is None or ts < cutoff or ts > now:
                continue
            best = ev
        return dict(best) if best else None

    def get_life_text(self, now: datetime = None) -> str:
        """注入格式: 「你最近的生活」(最多 2 条) + 「你现在」(在忙时)。

        全空返回 `""` —— `prompt_builder.py` 的 `if life_text:` 判空语义
        必须保持不变（`test_g9_prompt_builder_injection` 直接依赖它）。
        """
        self._refresh()
        now = now or datetime.now()
        events = [e for e in self._events() if e.get("text")]
        if not events:
            recent = self._data.get("recent") or []
            if not recent:
                return ""
            # 旧文件 / `__new__` 半对象：还没有 events, 用 recent 兜底
            return "## 你最近的生活\n" + recent[-1]

        busy = self.current_activity(now)
        pool = events[:-1] if busy else events
        hist = pool[-2:]

        lines = []
        for ev in hist:
            ts = _parse_ts(ev.get("ts"))
            label = (_event_label(ts, ev.get("slot") or "", now)
                     if ts else "之前")
            lines.append(f"[{label}] {ev['text']}")

        blocks = []
        if lines:
            blocks.append("## 你最近的生活\n" + "\n".join(lines))
        if busy:
            remain = int((busy["busy_until"] - now).total_seconds() // 60)
            remain = max(1, remain)
            # 只有一条事件且她正忙时, 上面那段是空的 —— 但"你现在"必须留着,
            # 否则她刚开一把排位就没法说"我这把打完", 忙了个寂寞
            blocks.append(f"## 你现在\n{busy['activity']}（大概还有 {remain} 分钟）")
        return "\n\n".join(blocks)

    # ── 持久化 ──

    @locked_state
    def _write(self, data: dict) -> bool:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            from ..utils.atomic_json import save_json_atomic
            save_json_atomic(self._path, data)
            self._data = data
            try:
                self._file_sig = self._path.stat().st_mtime_ns
            except OSError:
                self._file_sig = None
            return True
        except Exception:
            return False

    @locked_state
    def _load(self):
        try:
            if not self._path.exists():
                self._file_sig = None
                return
            sig = self._path.stat().st_mtime_ns
            with open(self._path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._data = self._normalize(raw)
            self._file_sig = sig
        except Exception:
            self._file_sig = None

    def _normalize(self, raw: dict) -> dict:
        """把任意版本的落盘文件收敛成 schema 2 的内存形状。

        schema 1 没有 `events`：把 `recent` 逐条补成事件（`shared=True`,
        见模块 docstring 的理由）。`ts` 统一取 `last_sim` —— 旧文件没记每条
        片段的时间, 编一个分布出来就是在造历史。
        """
        recent = raw.get("recent")
        recent = [r for r in recent if isinstance(r, str)] if isinstance(recent, list) else []
        last_sim = raw.get("last_sim")
        last_activity = raw.get("last_activity")

        events = []
        raw_events = raw.get("events")
        if isinstance(raw_events, list):
            for item in raw_events:
                if isinstance(item, dict) and item.get("text"):
                    events.append(LifeEvent.from_dict(item).to_dict())

        if not events and recent:
            ts = last_sim or datetime.now().isoformat()
            slot = ""
            parsed = _parse_ts(ts)
            if parsed is not None:
                slot = get_slot(self._persona, parsed.hour)["label"]
            for text in recent:
                events.append(LifeEvent(
                    ts=ts, text=text, activity=last_activity or "",
                    slot=slot, say="", valence=0.0, duration_min=0,
                    source="migrated", shared=True,
                ).to_dict())

        return {
            "schema": _SCHEMA_VERSION,
            "recent": recent[-_RECENT_CAP:],
            "last_activity": last_activity,
            "last_sim": last_sim,
            "events": _trim_events(events),
        }


async def maybe_simulate(api_client, persona_manager, persona_name: str,
                         mood_desc: str = "", recent_dialog: str = "",
                         now: datetime = None, path=None) -> str:
    """懒触发编排: 冷却判定 → 时段采样 → LLM → 清洗 → 落盘。失败静默返回 ""。

    开关(PURESIS_LIFE_SIM)与仅 API 提供商判定在调用方(chat_manager)。
    """
    try:
        sim = LifeSimulator(persona_name, path=path)
        if not sim.should_run(now):
            return ""
        slot = get_slot(persona_name, (now or datetime.now()).hour)
        activity = pick_activity(slot, exclude=sim.data.get("last_activity"))
        analyst = copy_persona(persona_manager, persona_name)
        response = await api_client.chat(
            messages=[{
                "role": "user",
                "content": build_prompt(persona_name, slot, activity,
                                        mood_desc, recent_dialog),
            }],
            persona=analyst,
            scene="compact",
        )
        fragment = parse_fragment(response or "")
        if not fragment:
            return ""
        sim.apply(fragment, activity, now=now)
        return fragment
    except Exception:
        return ""


def copy_persona(persona_manager, persona_name: str):
    """拿一份可改温度的人设副本（原实现内联在这里, 抽出来给生活时钟复用）"""
    import copy
    analyst = copy.copy(persona_manager.get_persona(persona_name))
    analyst.system_prompt = (
        f"你是{persona_name}。按用户消息里的要求写生活片段，只输出正文。"
    )
    analyst.temperature = 0.9
    return analyst
