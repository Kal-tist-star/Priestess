"""氛围底星图 —— QPainter 自绘（视觉语言 v2 批 N7, 2026-11-01）

为什么不用 WebEngine 画布（graph_canvas.GraphCanvas）当氛围底：批 N6 实机验收
连续坐实两条硬伤——①Chromium 视图在 Windows 上是**原生窗口**，永远浮在所有
半透明 Qt 玻璃件（聊天柱/scrim/状态条）之上，氛围底直接吃掉整个交互层；
②Chromium GPU 进程崩溃（kFatalFailure 一串）会**无声带走整个 GUI 进程**
（用户实机：点击全无反馈，进程消失，crash.log 无 Python 异常 = 原生层死亡）。
氛围底是"她一直活着"的日常剪影，稳定性优先于交互丰富度——深空星仪的完整
交互面保留在独立窗口（starmap_window，WebEngine 崩溃只损失那一个窗口）。

实现：QPainter 自绘（移植 graph_panel._Canvas 的工艺：布局缓存、resize 重排、
paint 只查表）+ 氛围底专用形态——固定深空色（星图语义不走主题令牌的先例同
graph_panel）、节点降透明度当背景、记忆脉冲呼吸、定调 11 的漂移（后台全停）。

接口与 GraphCanvas 同鸭型（set_persona/refresh/grow/set_running/_current_keys），
graph_cabin 的接线一行不用改。
"""

from __future__ import annotations

import random

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient, QLinearGradient
from PyQt6.QtWidgets import QWidget

from ..services import knowledge_graph as kg
from .graph_canvas import _default_db_path, pick_nodes

__all__ = ["AmbientCanvas"]

# 深空固定色（星图语义不走主题令牌的先例同 graph_panel；比独立页更暗一档 =
# 它是背景, 正文在它上面读）
_BG_TOP = QColor("#0a0f1c")
_BG_BOTTOM = QColor("#111a2e")
_CORE = QColor("#c9d6ff")
_HALO = QColor(127, 151, 255, 60)
_ENT = QColor(147, 167, 232)
_MEM = QColor(110, 126, 190, 150)
_MASTER = QColor(228, 200, 126, 190)
_EDGE = QColor(120, 140, 200, 42)
_TEXT = QColor(180, 192, 220, 140)
_DUST = QColor(160, 178, 220, 28)



class AmbientCanvas(QWidget):
    """氛围底星图：全幅自绘、只读、零 Chromium。

    与 GraphCanvas 同鸭型：set_persona / refresh / grow / set_running /
    _current_keys —— graph_cabin 的接线无需感知差别。
    """

    def __init__(self, all_personas: list[str] | None = None,
                 persona: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self._all_personas = list(all_personas or [])
        self._persona = persona
        self._db_path = _default_db_path()
        self._data = kg.GraphData()
        self._current_keys: set[str] = set()
        self._pos: dict[str, tuple[float, float]] = {}
        self._radius: dict[str, float] = {}
        self._layout_key: tuple | None = None
        self._dust = self._make_dust()
        # ⚠️ 刻意**没有**漂移定时器（定调 11 的"活"由独立页承担）：pytest 实测
        # 33ms update() 与 logging teardown 原生 abort（stash.__delitem__），
        # 且 30fps 全窗渐变+星尘重绘在 CPU 上是纯浪费。set_running 保留为
        # 接口兼容（GraphCanvas 同鸭型），当前为空操作。

    # ── 数据接口（GraphCanvas 同鸭型） ──────────────────────────────────

    @property
    def _view(self):
        return None   # 无 WebEngine; 兼容探测代码

    def set_persona(self, name: str):
        self._persona = name
        self.refresh()

    def refresh(self):
        try:
            if self._persona:
                data = kg.build_graph(self._db_path, [self._persona],
                                      all_personas=self._all_personas)
            else:
                data = kg.build_graph(self._db_path,
                                      all_personas=self._all_personas)
        except Exception:
            return
        keep = pick_nodes(data)
        kept = {n.key for n in data.nodes if n.key in keep}
        self._data = kg.GraphData(
            nodes=[n for n in data.nodes if n.key in keep],
            edges=[e for e in data.edges if e.a in keep and e.b in keep])
        self._current_keys = {n.key for n in data.nodes}
        self._layout_key = None
        self._ensure_layout()
        self.update()

    def grow(self):
        """定调 2：库里长出新记忆 → 重读重排（kg.layout 种子固定, 老节点位置
        稳定, 新节点自然出现）。氛围底是剪影, 不做增量动画。"""
        try:
            if self._persona:
                data = kg.build_graph(self._db_path, [self._persona],
                                      all_personas=self._all_personas)
            else:
                data = kg.build_graph(self._db_path,
                                      all_personas=self._all_personas)
        except Exception:
            return
        if {n.key for n in data.nodes} == self._current_keys:
            return
        keep = pick_nodes(data)
        kept = {n.key for n in data.nodes if n.key in keep}
        self._data = kg.GraphData(
            nodes=[n for n in data.nodes if n.key in kept],
            edges=[e for e in data.edges if e.a in kept and e.b in kept])
        self._current_keys = {n.key for n in data.nodes}
        self._layout_key = None
        self._ensure_layout()
        self.update()

    def set_running(self, on: bool):
        """接口兼容（GraphCanvas 同鸭型）。静态绘制无运行态; 后台全停天然成立。"""
        pass

    # ── 布局缓存（工艺同 graph_panel：paint 只查表） ────────────────────

    def _ensure_layout(self) -> None:
        if not self._data.nodes:
            self._pos, self._radius = {}, {}
            return
        key = (len(self._data.nodes), self.width(), self.height())
        if key == self._layout_key:
            return
        self._layout_key = key
        self._pos = kg.layout(self._data, float(self.width()), float(self.height()))
        self._radius = {n.key: self._node_radius(n) for n in self._data.nodes}

    @staticmethod
    def _node_radius(node: kg.GraphNode) -> float:
        w = max(0.0, min(1.0, node.weight))
        if node.kind == kg.KIND_CORE:
            return 14.0 + 5.0 * w
        if node.kind == kg.KIND_ENTITY:
            return 4.5 + 7.0 * w
        return 2.4 + 4.5 * w

    def resizeEvent(self, event):  # noqa: N802 - Qt 命名
        self._layout_key = None
        self._ensure_layout()
        super().resizeEvent(event)

    # ── 绘制 ────────────────────────────────────────────────────────────

    @staticmethod
    def _make_dust() -> list[tuple[float, float, float]]:
        rnd = random.Random(20261101)
        return [(rnd.random(), rnd.random(), 0.9 + rnd.random() * 0.8)
                for _ in range(90)]

    def paintEvent(self, event):  # noqa: N802 - Qt 命名
        self._ensure_layout()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()

        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, _BG_TOP)
        grad.setColorAt(1.0, _BG_BOTTOM)
        p.fillRect(self.rect(), grad)

        # 星尘（固定种子 → 每帧稳定）
        p.setPen(Qt.PenStyle.NoPen)
        for fx, fy, s in self._dust:
            p.setBrush(_DUST)
            p.drawEllipse(QPointF(fx * w, fy * h), s, s)

        # 中央辉光带（星云感, 极淡）
        glow = QRadialGradient(QPointF(w * 0.45, h * 0.52), min(w, h) * 0.5)
        glow.setColorAt(0.0, QColor(127, 151, 255, 26))
        glow.setColorAt(1.0, QColor(127, 151, 255, 0))
        p.setBrush(glow)
        p.drawRect(self.rect())

        if not self._pos:
            p.end()
            return

        # 边（氛围底: 极淡）
        pen = QPen(_EDGE, 1)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for e in self._data.edges:
            a = self._pos.get(e.a)
            b = self._pos.get(e.b)
            if not a or not b:
                continue
            mx = (a[0] + b[0]) / 2 + (b[1] - a[1]) * 0.08
            my = (a[1] + b[1]) / 2 - (b[0] - a[0]) * 0.08
            path = QPainterPath(QPointF(*a))
            path.quadTo(QPointF(mx, my), QPointF(*b))
            p.drawPath(path)

        # 节点（降透明度当背景 + 呼吸）
        for n in self._data.nodes:
            pos = self._pos.get(n.key)
            if not pos:
                continue
            r = self._radius.get(n.key, 3.0)
            r *= 1.0
            if n.kind == kg.KIND_CORE:
                halo = QRadialGradient(QPointF(*pos), r * 2.6)
                halo.setColorAt(0.0, _HALO)
                halo.setColorAt(1.0, QColor(127, 151, 255, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(*pos), r * 2.6, r * 2.6)
                p.setBrush(_CORE)
                p.setPen(QPen(QColor(230, 238, 255, 190), 1.2))
            elif n.kind == kg.KIND_ENTITY:
                p.setBrush(_ENT)
                p.setPen(QPen(QColor(198, 210, 248, 130), 1))
            else:
                p.setBrush(_MEM)
                p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(*pos), r, r)
            # 标签: 核心 + 实体
            if n.kind in (kg.KIND_CORE, kg.KIND_ENTITY) and n.label:
                p.setPen(QPen(_TEXT, 1))
                p.drawText(QPointF(pos[0], pos[1] + r + 14), n.label)
        p.end()


