"""「她的状态」抽屉内容 —— 后端能力的只读观测窗。

后端已经算了很多东西（生命模拟、心情、行为档、主动性、关系、长期/情景/核心记忆、
屏幕监控），但它们只影响 prompt 与回复节奏，界面上看不见。本面板把这些**已在运行**
的数值摊开：每个字段独立取数、独立兜底，任何一处失败只显示 `—`，不影响其余字段，
也不改后端任何状态。

样式口径：
- 结构件全部认领 v3 契约（``GlassCard`` / ``GlassSectionTitle`` / ``GlassSettingHint`` /
  ``GlassDrawerTitle`` / ``GlassScroll``），颜色与字号由 ``theme_v3.build_qss`` 下发；
- **不写内联样式表** —— builder 拿到的是抽屉内容面，自带表会以更近的级联压过契约，
  也会让 ``test_drawer_content_uses_the_glass_surface_contract`` 的逐字比对失效；
- 普通值标签没有契约规则，用调色板 ``WindowText`` 取令牌 ``text_primary`` 着色，
  字号走 ``apply_px_font`` 登记（字号设置变化时能跟着重发）。

刷新：抽屉可见时每 3 秒重取一次（任务单要求「不高于 3 秒」），隐藏即停表。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .styles import apply_px_font, resolved_tokens

# 心情内部值 → 中文（与 graph_cabin 的状态条同一映射口径）
MOOD_ZH = {
    "calm": "平静",
    "happy": "愉悦",
    "annoyed": "烦躁",
    "cold": "冷淡",
    "lonely": "寂寞",
}

# 关系阶段内部值 → 中文（与数据仪表盘同一映射）
STAGE_ZH = {
    "stranger": "陌生人",
    "acquaintance": "认识中",
    "friend": "朋友",
    "close": "好朋友",
    "bestie": "无话不谈",
}

# 屏幕监控目前只推这四类游戏事件
EVENT_ZH = {
    "combat_start": "战斗开始",
    "combat_end": "战斗结束",
    "extraction_available": "可撤离",
    "mission_fail": "任务失败",
}

# 行说明的固定宽度：四字标签在 12px 下约 48px，留一点余量
_HINT_WIDTH = 56


def _parse_dt(value) -> Optional[datetime]:
    """把 service 返回的时间（datetime 或 ISO 串）统一成 datetime；坏值给 None。"""
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _fmt_clock(dt: Optional[datetime], now: Optional[datetime] = None) -> str:
    """今天/昨天只给时分，更早的补月日 —— 抽屉窄，能省则省。"""
    if dt is None:
        return "—"
    now = now or datetime.now()
    day = dt.date()
    if day == now.date():
        return dt.strftime("%H:%M")
    if day == (now - timedelta(days=1)).date():
        return "昨天 " + dt.strftime("%H:%M")
    return dt.strftime("%m-%d %H:%M")


def _fmt_ago(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{int(seconds)} 秒前"
    if seconds < 3600:
        return f"{int(seconds // 60)} 分钟前"
    return f"{seconds / 3600:.1f} 小时前"


class StatusPanel(QWidget):
    """6 张卡的只读状态面板；`refresh()` 永远不抛。"""

    REFRESH_MS = 3000

    def __init__(self, container: QWidget, chat_manager, persona_name: str):
        super().__init__(container)
        self._cm = chat_manager
        self._persona = persona_name or "银狼"
        self._values: dict[str, QLabel] = {}
        self._ink = ""
        self._build()
        self.refresh()

        self._timer = QTimer(self)
        self._timer.setInterval(self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)

    # ── 构建 ──────────────────────────────────────────────

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header())

        scroll = QScrollArea(self)
        scroll.setObjectName("GlassScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)

        self._add_card(layout, "生活时钟", (
            ("现在", self._life_now),
            ("最近", self._life_recent),
            ("下一个", self._life_next),
        ))
        self._add_card(layout, "心情", (
            ("当前", self._mood_now),

        ))
        self._add_card(layout, "主动性", (

            ("上次", self._proactive_last),
            ("下次最早", self._proactive_next),
        ))
        self._add_card(layout, "关系", (
            ("阶段", self._relationship_stage),
            ("亲密度", self._relationship_intimacy),
            ("信任", self._relationship_trust),
        ))
        self._add_card(layout, "记忆", (
            ("长期", self._memory_long_term),
            ("情景", self._memory_episodic),
            ("核心", self._memory_core),
        ))
        self._add_card(layout, "屏幕监控", (
            ("状态", self._screen_state),
            ("最近事件", self._screen_last_event),
            ("游戏", self._screen_game),
        ))
        extra = QPushButton("技术详情")
        extra.setCheckable(True)
        extra.setObjectName("GlassSecondaryBtn")
        layout.addWidget(extra)
        technical = QWidget()
        fields = QVBoxLayout(technical)
        self._add_card(fields, "回复参数", (
            ("影响", self._mood_modifiers), ("回复档", self._mood_profile),
            ("主动倾向", self._proactive_bias),
        ))
        layout.addWidget(technical)
        technical.hide()
        extra.toggled.connect(technical.setVisible)
        layout.addStretch()

        scroll.setWidget(body)
        body.setAutoFillBackground(False)
        root.addWidget(scroll, 1)

    def _build_header(self) -> QWidget:
        header = QWidget(self)
        header.setFixedHeight(44)
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 0, 14, 0)
        hlay.setSpacing(8)

        title = QLabel("◆ 她的状态")
        # 字号/字重由 #GlassDrawerTitle 契约下发，这里不再登记
        title.setObjectName("GlassDrawerTitle")
        hlay.addWidget(title)
        hlay.addStretch()

        persona = QLabel(self._persona)
        persona.setObjectName("GlassSettingHint")
        persona.setToolTip("当前角色")
        hlay.addWidget(persona)
        return header

    def _add_card(self, layout: QVBoxLayout, title: str, rows) -> None:
        card = QFrame()
        card.setObjectName("GlassCard")
        clay = QVBoxLayout(card)
        clay.setContentsMargins(14, 12, 14, 12)
        clay.setSpacing(6)

        heading = QLabel(title)
        heading.setObjectName("GlassSectionTitle")
        clay.addWidget(heading)

        for name, getter in rows:
            key = getter.__name__
            row = QHBoxLayout()
            row.setSpacing(8)

            hint = QLabel(name)
            hint.setObjectName("GlassSettingHint")
            hint.setMinimumWidth(_HINT_WIDTH)
            hint.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            row.addWidget(hint, 0)

            value = QLabel("—")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            value.setPalette(self._value_palette())
            apply_px_font(value, 12, "sans")
            row.addWidget(value, 1)

            clay.addLayout(row)
            self._values[key] = value

        layout.addWidget(card)

    @staticmethod
    def _value_palette() -> QPalette:
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.WindowText,
                         QColor(resolved_tokens()["text_primary"]))
        return palette

    # ── 刷新 ──────────────────────────────────────────────

    def refresh(self) -> None:
        """逐字段取数：单个字段失败只影响自己，显示 `—`。"""
        ink = resolved_tokens()["text_primary"]
        if ink != self._ink:
            # 主题模式可能变过（换皮不一定重建抽屉）：值的颜色跟着令牌走，
            # 否则深色文字会留在浅色卡上
            self._ink = ink
            palette = self._value_palette()
            for label in self._values.values():
                label.setPalette(palette)

        for key, label in self._values.items():
            getter = getattr(self, key, None)
            if getter is None:
                label.setText("—")
                continue
            try:
                text = getter()
            except Exception:  # noqa: BLE001 —— 观测窗不能把主界面带崩
                text = "—"
            label.setText(text or "—")

    def showEvent(self, event):  # noqa: N802 —— Qt 命名
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event):  # noqa: N802 —— Qt 命名
        self._timer.stop()
        super().hideEvent(event)

    # ── 生活时钟 ──────────────────────────────────────────

    def _life_now(self) -> str:
        life = self._cm._get_life_sim(self._persona)
        activity = life.current_activity()
        if not activity:
            return "空闲中"
        text = activity.get("text") or activity.get("activity") or "空闲中"
        busy_until = _parse_dt(activity.get("busy_until"))
        if busy_until:
            text = f"{text}（到 {busy_until.strftime('%H:%M')}）"
        return str(text)

    def _life_recent(self) -> str:
        life = self._cm._get_life_sim(self._persona)
        events = life.recent_events(within_hours=24.0, limit=3) or []
        if not events:
            return "最近 24 小时没有事件"
        return "\n".join(self._describe_event(event) for event in reversed(events))

    @staticmethod
    def _describe_event(event):

        # activity 是短标签（如「翻来覆去睡不着」）；text 是那句长描写，
        # 与「现在」重复度太高，抽屉里只留短标签 + 时间
        what = event.get("activity") or event.get("text") or "有事件"
        if len(str(what)) > 24:
            what = str(what)[:24] + "…"
        when = _fmt_clock(_parse_dt(event.get("ts")))
        return f"{when} · {what}"

    def _life_next(self) -> str:
        from config.persona_life_schedules import get_schedule

        slots = (get_schedule(self._persona) or {}).get("slots") or []
        if not slots:
            return "—"
        now = datetime.now()
        for meta, _activities in slots:
            start = int((meta.get("hours") or (0, 0))[0])
            if start > now.hour:
                return f"{meta.get('label', '下一个时段')}（{start:02d}:00 起）"
        meta = slots[0][0]
        start = int((meta.get("hours") or (0, 0))[0])
        return f"明天 {meta.get('label', '第一段')}（{start:02d}:00 起）"

    # ── 心情 ──────────────────────────────────────────────

    def _mood_now(self) -> str:
        mood = str(self._cm._get_mood_engine(self._persona).mood)
        return f"{MOOD_ZH.get(mood, mood)}（{mood}）"

    def _mood_modifiers(self) -> str:
        mods = self._cm._get_mood_engine(self._persona).get_modifiers() or {}
        length = float(mods.get("reply_length", 0.0))
        warmth = float(mods.get("warmth", 0.0))
        return f"回复长度 ×{length:.2f} · 热情 {warmth:.2f}"

    def _mood_profile(self) -> str:
        profile = self._cm._get_behavior_profile(self._persona)
        return (f"{int(profile.max_tokens)} tokens · "
                f"首字延迟 {float(profile.first_token_delay):.1f}s")

    # ── 主动性 ────────────────────────────────────────────

    def _proactive_bias(self) -> str:
        from src.services.behavior_profile import proactive_gap_seconds

        profile = self._cm._get_behavior_profile(self._persona)
        bias = float(profile.proactive_bias)
        gap = int(proactive_gap_seconds(bias, getattr(profile, "gap_base", 1800))) // 60
        return f"{bias:.2f}（最短间隔约 {gap} 分钟）"

    def _proactive_last(self) -> str:
        last = self._cm._get_proactive(self._persona).last_proactive_at()
        return "还没主动过" if last is None else _fmt_clock(_parse_dt(last))

    def _proactive_next(self) -> str:
        from src.services.behavior_profile import proactive_gap_seconds

        last = self._cm._get_proactive(self._persona).last_proactive_at()
        if last is None:
            return "随时（还没有上次）"
        profile = self._cm._get_behavior_profile(self._persona)
        gap = float(proactive_gap_seconds(profile.proactive_bias, getattr(profile, "gap_base", 1800)))
        target = _parse_dt(last) + timedelta(seconds=gap)
        now = datetime.now()
        if target <= now:
            return "现在（已到间隔）"
        minutes = max(1, int((target - now).total_seconds() // 60))
        return f"{_fmt_clock(target)}（约 {minutes} 分钟后）"

    # ── 关系 ──────────────────────────────────────────────

    def _relationship(self):
        return self._cm._get_relationship(self._persona)

    def _relationship_stage(self) -> str:
        stage = self._relationship().get_stage()
        key = str(getattr(stage, "value", stage)).lower()
        return STAGE_ZH.get(key, str(getattr(stage, "value", stage)))

    def _relationship_intimacy(self) -> str:
        return f"{float(self._relationship().intimacy):.0f} / 100"

    def _relationship_trust(self) -> str:
        rel = self._relationship()
        return f"{float(rel.trust):.0f} / 100 · 默契 {float(rel.chemistry):.0f}"

    # ── 记忆 ──────────────────────────────────────────────

    def _memory_long_term(self) -> str:
        data = self._cm._get_memory().get_memory(self._persona) or {}
        facts = len(data.get("facts") or [])
        prefs = len(data.get("preferences") or [])
        topics = len(data.get("topics") or [])
        return f"{facts + prefs + topics} 条（事实 {facts} · 偏好 {prefs} · 话题 {topics}）"

    def _memory_episodic(self) -> str:
        episodic = self._cm._get_episodic(self._persona)
        episodes = getattr(episodic, "_episodes", None) or []
        return f"{len(episodes)} 条"

    def _memory_core(self) -> str:
        blocks = self._cm._get_core_memory(self._persona).blocks or {}
        lines = sum(len(v) for v in blocks.values() if isinstance(v, list))
        return f"{len(blocks)} 块 · {lines} 行"

    # ── 屏幕监控 ──────────────────────────────────────────

    def _screen_service(self):
        return getattr(self._cm, "screen_service", None)

    def _screen_state(self) -> str:
        service = self._screen_service()
        if service is None:
            return "未接入"
        return "运行中" if getattr(service, "is_running", False) else "已停止"

    def _screen_last_event(self) -> str:
        service = self._screen_service()
        events = list(getattr(service, "pending_events", None) or [])
        if not events:
            return "暂无事件"
        event = events[-1]
        kind = str(event.get("type", "事件"))
        when = _fmt_ago(time.time() - float(event.get("ts", time.time())))
        return f"{EVENT_ZH.get(kind, kind)} · {when}"

    def _screen_game(self) -> str:
        service = self._screen_service()
        if service is None or not getattr(service, "game_active", False):
            return "未在游戏中"
        game = getattr(service, "current_game", None)
        return f"游戏中（{game or '未知'}）"


def build_status_panel(container: QWidget, chat_manager, persona_name: str) -> StatusPanel:
    """在抽屉内容面里建面板 —— 内容根由 ``_rebuild_drawer_content`` 负责契约样式。"""
    panel = StatusPanel(container, chat_manager, persona_name)
    layout = container.layout()
    if layout is None:
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
    layout.addWidget(panel)
    return panel
