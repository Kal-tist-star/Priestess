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
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import (QColor, QFontMetrics, QPainter, QPainterPath, QPen,
                         QPixmap, QRadialGradient, QLinearGradient)
from PyQt6.QtWidgets import QWidget

from ..services import knowledge_graph as kg
from .graph_canvas import _default_db_path, pick_nodes

__all__ = ["AmbientCanvas"]

# ── 核心肖像（v6「星海」）──────────────────────────────────────────────
# 核心从"一颗球 + 一圈光"换成"她在星海中央"：球看不出是谁，131 颗记忆点里
# 它只是稍大一点的圆。项目里同一角色有两套 id（GUI 侧中文名、语音侧 slug），
# 这里只处理中文名；文件名对不上就回落成原来的球（不抛、不影响启动）。
_AVATAR_DIR = Path(__file__).resolve().parents[2] / "assets" / "avatars"
_PORTRAITS = {
    "银狼": "silver_wolf.png",
    "流萤": "flare.png",
    "凯尔希": "kelsier.png",
    "普瑞塞斯": "puresis.png",
    "大肥鱼": "dafeiyu.png",
}
# 半径 58 → 直径 116。780 宽的星图里占 15%，再大就把整片星系压成她的背景板，
# 而她本该是**星系的一部分**。
_PORTRAIT_R = 58.0

# 深空固定色（星图语义不走主题令牌的先例同 graph_panel；比独立页更暗一档 =
# 它是背景, 正文在它上面读）
_BG_TOP = QColor("#0a0f1c")
_BG_BOTTOM = QColor("#111a2e")
_CORE_FILL = QColor("#161d2e")   # 核心球：深底。以前是 #c9d6ff 的浅蓝，
                                 # 叠上外面那圈蓝紫光晕整颗球被吞成白饼（实机现场）
_HALO = QColor(127, 151, 255, 88)
_ENT = QColor(147, 167, 232, 190)
# 降噪(v3 静默深空): 原 _MEM alpha=195、_EDGE=42 —— 131 颗记忆点全亮 +
# 每颗都带边, 背景的**信息密度**压过了前景, 于是 352 宽的对话柱像一扇窗。
# 背景只负责"她还在", 不负责"读得懂": 点降到 78, 边降到 24, 靠星尘(见 _DUST)补气氛。
_MEM = QColor(122, 140, 205, 78)
_MASTER = QColor(228, 200, 126, 130)
_EDGE = QColor(120, 140, 200, 24)
_TEXT = QColor(196, 208, 238, 170)
_DUST = QColor(160, 178, 220, 40)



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
        self._portrait = QPixmap()
        self.set_portrait(persona)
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
        self.set_portrait(name)
        self.refresh()

    def set_portrait(self, name: str | None):
        """按中文名换核心肖像；图缺/名字不认识就退回画球（不抛）。"""
        fn = _PORTRAITS.get(name or "")
        px = QPixmap(str(_AVATAR_DIR / fn)) if fn else QPixmap()
        self._portrait = px if not px.isNull() else QPixmap()
        self.update()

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

    def set_focus_height(self, h: int) -> None:
        """把星系的**视觉中心**收进前 h 像素里（v5「星海」）。

        对话柱占住底部时，若还按整幅高度布局，核心节点正好落在柱顶边缘上，
        被切成两半。0 = 回到整幅。"""
        h = max(int(h), 0)
        if h == getattr(self, "_focus_h", 0):
            return
        self._focus_h = h
        self._layout_key = None
        self._ensure_layout()
        self.update()

    def _ensure_layout(self) -> None:
        if not self._data.nodes:
            self._pos, self._radius = {}, {}
            return
        fh = getattr(self, "_focus_h", 0) or self.height()
        key = (len(self._data.nodes), self.width(), fh)
        if key == self._layout_key:
            return
        self._layout_key = key
        # 半径尺度按**整幅高度**算（收缩 h 会让整个星系缩成一团，实测像一颗小
        # 毛球浮在中间），焦点只做**整图平移**：中心从 h/2 挪到 fh/2。
        pos = kg.layout(self._data, float(self.width()), float(self.height()))
        dy = (fh - self.height()) / 2.0
        if dy:
            pos = {k: (x, y + dy) for k, (x, y) in pos.items()}
        self._pos = pos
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
        from .styles import resolved_tokens
        _toks = resolved_tokens()
        acc = QColor(_toks["primary"])
        acc_ring = QColor(acc)
        acc_ring.setAlphaF(0.88)
        fm = QFontMetrics(p.font())
        for n in self._data.nodes:
            pos = self._pos.get(n.key)
            if not pos:
                continue
            r = self._radius.get(n.key, 3.0)
            # 记忆点是"星尘"不是"节点": 半径也收一档, 否则 131 颗 4px 的圆仍然
            # 连成一片斑 —— 降 alpha 只让它变淡, 不改变"密度"这件事。
            r *= 0.82
            rr = r
            if n.kind == kg.KIND_CORE:
                # 2026-11-02 撤回中央大肖像（116px 圆）：一节 320px 高的星图区里
                # 放一张脸，它会把整屏的注意力全吃掉，而且用户明确否掉了这个方向。
                # 核心回到"亮一点的小球 + 一圈散光"。
                halo = QRadialGradient(QPointF(*pos), rr * 1.9)
                halo.setColorAt(0.0, _HALO)
                halo.setColorAt(1.0, QColor(127, 151, 255, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(*pos), rr * 1.9, rr * 1.9)
                p.setBrush(_CORE_FILL)
                p.setPen(QPen(acc_ring, 1.8))
            elif n.kind == kg.KIND_ENTITY:
                p.setBrush(_ENT)
                p.setPen(QPen(QColor(198, 210, 248, 110), 1))
            else:
                p.setBrush(_MEM)
                p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(*pos), rr, rr)
            # 标签: 只留核心一个。实体与记忆的标签是**对话句子碎片**
            # ("认为原" / "你咋还" / "完呢"), 离开上下文既读不懂也说不上是信息,
            # 留在背景上只是噪音 —— 要读图请进星图窗口(starmap_window)。
            # 核心标签挪到球下 8px 并加一圈深色描边: 原先贴着光晕写字, 字形被
            # 光晕吃掉一半（截图里「银狼」两个字正是压在环上）。
            if n.kind == kg.KIND_CORE and n.label:
                tw = fm.horizontalAdvance(n.label)
                lx = pos[0] - tw / 2.0
                ly = pos[1] + rr + fm.ascent() + 8
                p.setPen(QPen(QColor(6, 10, 20, 190), 2.4))
                p.drawText(QPointF(lx, ly), n.label)
                p.setPen(QPen(_TEXT, 1))
                p.drawText(QPointF(lx, ly), n.label)
        p.end()


