# -*- coding: utf-8 -*-
"""生活时钟 —— 她自己的时间轴（her-own-life 设计稿 P1）

在此之前,"她有自己生活"这件事只在**你说话的时候**发生: `maybe_simulate` 挂在
`get_ai_response` 尾部, 你不开口她就不活。闭掉应用三天, 她的 `last_sim` 就停在
三天前的那个下午 —— 这不叫有生活, 这叫"你聊天时她临时编一段"。

本模块给她一条**独立于对话的时钟**:

- `due()`  : 到点了吗（只读, 不产生任何写入）
- `tick()` : 在线推进一步 —— 生成 1 条事件、落盘、喂 mood
- `catch_up()`: 离线补算 —— 把关机这段空白压缩成 1~4 条锚点事件

## 三条硬约束（各自对应一条门禁）

1. **不得 import PyQt6**。批次 2b 起生活时钟归 `puresis_core.py` 无头宿主
   （`asyncio.run`），"她有自己生活"必须在那条路径上也成立。G-8 用静态断言守这条。
2. **每次 `catch_up()` 最多 1 次 LLM 调用**。"每次开机烧 20 次 API"是这类
   功能最常见的翻车方式。72 小时的空白也只准调一次（G-2）。
3. **首跑不许编造历史**。`last_sim` 为 None 时 `gap` 按 0 处理, 只产 1 条
   `source="boot"` 的事件, `ts == now`。把"无记录"解释成"从时间原点算起",
   会给她补出半年的生活 —— 那是编造, 比现在更糟（G-3）。

## 为什么补算不是"每小时补一条"

成本只是表层原因。真正的原因是**诚实**: 她关机那 8 小时里确实什么都没经历,
补 8 条等于是捏造 8 段不存在的经历。2~4 条锚点 + 允许承认"记混了"
（§4.3 的诚实性约束）才是能站住的说法 —— 被追问时不会露馅。
"""
import random
import re
from datetime import datetime, timedelta
from typing import Optional

from config.persona_life_schedules import get_slot, valence_from_text

from .life_simulator import (
    LifeEvent, LifeSimulator, build_catchup_prompt, copy_persona,
    parse_catchup, parse_fragment, pick_activity,
)

# 补算分档（§4.2）
_GAP_MIN_TICK = timedelta(minutes=30)      # 太短：交给 tick, 不补
_GAP_SHORT = timedelta(hours=6)            # 30min ~ 6h
_GAP_MEDIUM = timedelta(days=3)            # 6h ~ 3d
# 3d 以上：概括口吻

_DEFAULT_INTERVAL_MIN = 25
_DEFAULT_JITTER_MIN = 8

# 补算事件"能拿去分享"的时间上限：超过这个跨度的往事突然拿出来说很怪
_SHARE_WORTHY_GAP = timedelta(hours=6)


class LifeClock:
    """一个人设的一条生活时钟。

    `chat_manager` 只需要提供 `_get_life_sim(persona)` / `_get_mood_engine(persona)`
    / `api_client` / `persona_manager` —— 刻意不继承、不耦合 `ChatManager`,
    真正的门禁（`test_life_clock.py`）用一个只有这四个属性的假对象就能跑。
    """

    def __init__(self, chat_manager, persona_name: str,
                 interval_min: int = _DEFAULT_INTERVAL_MIN,
                 jitter_min: int = _DEFAULT_JITTER_MIN):
        self._cm = chat_manager
        self._persona = persona_name
        self._interval_min = interval_min
        self._jitter_min = jitter_min
        # 抖动采样绑在 last_sim 上：同一个 last_sim 永远算出同一个到期时间。
        # 每次 due() 重新 random 会让"到没到点"在临界点上随机翻转。
        self._gap_anchor: Optional[datetime] = None
        self._gap: Optional[timedelta] = None

    # ── 依赖 ──

    @property
    def persona(self) -> str:
        return self._persona

    def _sim(self) -> LifeSimulator:
        return self._cm._get_life_sim(self._persona)

    def _mood(self):
        try:
            return self._cm._get_mood_engine(self._persona)
        except Exception:
            return None

    def _last_sim(self) -> Optional[datetime]:
        raw = self._sim().data.get("last_sim")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw)
        except (TypeError, ValueError):
            return None

    # ── 节拍 ──

    def _next_gap(self, last: Optional[datetime]) -> timedelta:
        """下次到期的间隔 = interval ± jitter，锚在 `last` 上（幂等）"""
        if self._gap is not None and self._gap_anchor == last:
            return self._gap
        self._gap_anchor = last
        jitter = random.uniform(-self._jitter_min, self._jitter_min)
        minutes = max(1.0, self._interval_min + jitter)
        self._gap = timedelta(minutes=minutes)
        return self._gap

    def schedule_daily(self, now=None):
        """独立于生活模拟间隔，后台执行；重启和多进程由数据库认领。"""
        import asyncio
        now = now or datetime.now()
        if (now.hour < 4 or getattr(self, "_daily_day", None) == now.date()
                or getattr(self._cm, "storage", None) is None):
            return
        self._daily_task = asyncio.ensure_future(self._daily(now))
        self._daily_day = now.date()

    async def _daily(self, now):
        from .memory_consolidator import MemoryConsolidator
        try:
            await MemoryConsolidator().run_daily(self._persona, self._cm, now=now)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("每日巩固未完成：%s", type(exc).__name__)
            self._daily_day = None

    def due(self, now: datetime = None) -> bool:
        """到点了吗 —— 纯查询，不写盘、不调 LLM。

        首跑（无 `last_sim`）返回 True：那不是"过了很久"，是"还什么都没发生"，
        由 `tick()` 产一条 boot 事件。
        """
        now = now or datetime.now()
        last = self._last_sim()
        if last is None:
            return True
        return now >= last + self._next_gap(last)

    async def tick(self, now: datetime = None) -> list:
        """在线推进一步：生成 1 条事件 → 落盘 → 喂 mood。

        失败一律静默返回 `[]`（沿用生活模拟层的"失败不乱写"策略）：
        一次 LLM 抖动不该在 UI 线程上炸出错误提示。
        """
        now = now or datetime.now()
        if not self.due(now):
            return []
        sim = self._sim()
        slot = get_slot(self._persona, now.hour)
        activity = pick_activity(slot, exclude=sim.data.get("last_activity"))
        event = await self._generate_one(slot, activity, now, source="boot"
                                         if self._last_sim() is None else "tick")
        if event is None:
            return []
        if not sim.append_event(event, now=now):
            return []
        self._feed_mood(event.valence, source="life", weight=1.0, now=now)
        return [event]

    async def catch_up(self, now: datetime = None) -> list:
        """离线补算：把关机这段空白压成 1~4 条锚点事件（**只调 1 次 LLM**）。"""
        now = now or datetime.now()
        last = self._last_sim()

        # §3.2 首跑：gap = 0，绝不从时间原点补
        if last is None:
            sim = self._sim()
            slot = get_slot(self._persona, now.hour)
            activity = pick_activity(slot, exclude=sim.data.get("last_activity"))
            event = await self._generate_one(slot, activity, now, source="boot")
            if event is None:
                return []
            if not sim.append_event(event, now=now):
                return []
            self._feed_mood(event.valence, source="life", weight=1.0, now=now)
            return [event]

        gap = now - last
        if gap < _GAP_MIN_TICK:
            return []

        count = self._catchup_count(gap)
        if count <= 0:
            return []

        # 一次 LLM 调用产出 count 条（成本上限，G-2 守这条）
        slot = get_slot(self._persona, now.hour)
        activity = pick_activity(slot, exclude=self._sim().data.get("last_activity"))
        pairs = await self._generate_many(gap, count, slot, activity, now)
        if not pairs:
            # 补算失败时不能什么也不留 —— 否则下次开机还是同一段空白, 而
            # `last_sim` 没推进, 会一遍遍重试同一个失败。
            pairs = []

        stamps = self._catchup_stamps(last, now, len(pairs))
        events = []
        for (when, text), ts in zip(pairs, stamps):
            ev = self._build_event(
                text=text,
                ts=ts,
                slot=get_slot(self._persona, ts.hour)["label"],
                activity=activity,
                source="catchup",
                say=text if gap < _SHARE_WORTHY_GAP else "",
                duration_min=0,
            )
            events.append(ev)
        if not events:
            return []

        sim = self._sim()
        accepted = []
        for ev in events:
            if sim.append_event(ev, now=now):
                accepted.append(ev)
        if not accepted:
            return []

        # §4.4 补算只推一次 mood，权重减半 —— 否则 72 小时 = 3 条事件 =
        # 3 次 valence 叠加，一次开机就把她推成极端值。
        avg = sum(e.valence for e in accepted) / len(accepted)
        self._feed_mood(avg, source="catchup", weight=0.5, now=now)
        return accepted

    # ── 内部 ──

    @staticmethod
    def _catchup_count(gap: timedelta) -> int:
        """§4.2 分档：<30min 0 条 / 30min~6h min(3,floor(gap/1h)) / 6h~3d 2~4 / ≥3d 2~3"""
        if gap < _GAP_MIN_TICK:
            return 0
        if gap < _GAP_SHORT:
            return max(1, min(3, int(gap.total_seconds() // 3600)))
        if gap < _GAP_MEDIUM:
            return random.randint(2, 4)
        return random.randint(2, 3)

    @staticmethod
    def _catchup_stamps(last: datetime, now: datetime, count: int) -> list:
        """把 [last, now] 均分成 count 段，各取段中点当时间戳。

        均分而不是随机撒点：随机会让连续两次补算出的事件时间倒错，而"事件的
        先后"是这个模块唯一能提供的因果线索。
        """
        if count <= 0:
            return []
        span = (now - last) / count
        return [last + span * (i + 0.5) for i in range(count)]

    def _feed_mood(self, valence: float, source: str, weight: float,
                   now: datetime) -> None:
        mood = self._mood()
        if mood is None:
            return
        try:
            mood.apply_event(valence, source=source, weight=weight, now=now)
        except Exception:
            pass

    @staticmethod
    def _build_event(*, text: str, ts: datetime, slot: str, activity: str,
                     source: str, say: str = "", duration_min: int = 0,
                     valence: Optional[float] = None) -> LifeEvent:
        return LifeEvent(
            ts=ts.isoformat(),
            text=text,
            activity=activity or "",
            slot=slot or "",
            say=say or "",
            valence=valence_from_text(text, 0.0 if valence is None else valence),
            duration_min=duration_min,
            source=source,
        )

    async def _generate_one(self, slot: dict, activity: str, now: datetime,
                            source: str) -> Optional[LifeEvent]:
        """在线节拍：一次 LLM 调用产 1 条事件（text + say + duration）"""
        mood = self._mood()
        mood_desc = ""
        try:
            mood_desc = mood.mood if mood is not None else ""
        except Exception:
            mood_desc = ""
        prompt = self._tick_prompt(slot, activity, mood_desc, now)
        raw = await self._ask(prompt)
        if not raw:
            return None
        text, say, duration = _parse_tick_payload(raw)
        if not text:
            return None
        return self._build_event(
            text=text, ts=now, slot=slot["label"], activity=activity,
            source=source, say=say, duration_min=duration,
        )

    async def _generate_many(self, gap: timedelta, count: int, slot: dict,
                             activity: str, now: datetime) -> list:
        """补算：一次 LLM 调用产 count 条（`时间|正文` 每行一条）"""
        prompt = build_catchup_prompt(
            self._persona, gap.total_seconds() / 3600.0, slot["label"],
            activity, count, now,
        )
        raw = await self._ask(prompt)
        if not raw:
            return []
        pairs = parse_catchup(raw)
        # 多给了就截断，少给了就少几条（不补造）
        return pairs[:count]

    def _tick_prompt(self, slot: dict, activity: str, mood_desc: str,
                     now: datetime) -> str:
        lines = [
            f"你是{self._persona}。现在是 {now:%H:%M}（{slot['label']}），你{activity}。",
            "写一段你此刻在做什么、顺带在想什么，然后按格式输出。",
            "格式严格如下（三行，不要代码块，不要多余内容）：",
            "TEXT: 一到两句第一人称，不超过 60 字，写具体的事，不要引号",
            "SAY: 如果之后要主动跟他说起这件事，你会怎么开口（一句口语，20~40 字）",
            "DURATION: 你这件事大概还要做多少分钟（纯数字，不知道写 0）",
        ]
        if mood_desc:
            lines.append(f"[你的心情] {mood_desc}")
        return "\n".join(lines)

    async def _ask(self, prompt: str) -> str:
        """调一次 LLM。任何异常都当"这次没成"，不向上抛。"""
        try:
            api = self._cm.api_client
            pm = self._cm.persona_manager
            persona = copy_persona(pm, self._persona)
            return await api.chat(
                messages=[{"role": "user", "content": prompt}],
                persona=persona,
                scene="compact",
            ) or ""
        except Exception:
            return ""


def _parse_tick_payload(raw: str) -> tuple:
    """解析 `TEXT:/SAY:/DURATION:` 三行 → (text, say, duration_min)。

    刻意不用 json：模型在中文长文本里漏引号/多逗号太常见，而这个 prompt
    的输出是三段自由文本。行标记比 JSON 容错得多。
    解析不出 TEXT 就整体失败（返回空），不拿别的行凑数。
    """
    fields = {}
    for line in (raw or "").splitlines():
        m = re.match(r"^\s*\**(TEXT|SAY|DURATION)\**\s*[:：]\s*(.*)$",
                     line, re.IGNORECASE)
        if m:
            fields[m.group(1).upper()] = m.group(2).strip()
    text = parse_fragment(fields.get("TEXT", "")) if fields.get("TEXT") else ""
    if not text:
        # 兜底：模型没按格式来，整段当正文（沿用旧路径的宽松口径）
        text = parse_fragment(raw)
        if not text:
            return "", "", 0
    say = fields.get("SAY", "").strip().strip("\"'“”「」")
    if len(say) < 6:
        say = ""
    duration = 0
    m = re.search(r"\d+", fields.get("DURATION", ""))
    if m:
        duration = max(0, min(180, int(m.group(0))))
    return text, say, duration
