"""关系星图面板 —— 知识图谱的观测面（只读仪表）。

设计来源 `docs/superpowers/specs/2026-10-27-knowledge-graph-panel-backlog.md`，
数据层在 `src/services/knowledge_graph.py`（那边管语义与断言，这边只管画）。

三条形态约定，抄自 backlog 的「外部形态参照」：

1. **核心与外围分层**：人设核心是一颗独立的白光球，钉在中央；实体与记忆绕它
   铺开。核心不跟实体系混在同一层——它是「谁在看」，不是「被看的东西」。
2. **按需点亮**：`used_count > 0` 的记忆点才亮（她真用上了）。其余的点是暗的——
   这不是穷，是"没长成"的样子本来就该看得见。
3. **极简深底 + 稀疏连线**：连线按权重给透明度，跨人设边单独染色（批次 5 的
   验收就看这个颜色长不长）。

工艺约束：**不在 paint 里算布局**。力导向是 O(n²)×140 轮，只在尺寸或数据变化时
算一次并缓存；paint 只做查表绘制。也正因为这样，本文件可以在 offscreen 平台下
`grab()` 出图做像素自检（`tests/test_graph_panel.py`）。
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from ..services import knowledge_graph as kg
from ..utils.path_utils import data_root, project_root

# 深底星图的固定色 —— 这里**故意不走主题令牌**：它是一张"星图"，不是普通界面
# 控件。走令牌会跟着明暗主题变，而明色底上的星图既不好看也失去"深空"这个语义。
_BG_TOP = QColor("#0b1220")
_BG_BOTTOM = QColor("#04060a")
_CORE_CORE = QColor("#ffffff")
_CORE_HALO = QColor(150, 200, 255, 70)
_ENTITY = QColor(120, 176, 255)
_ENTITY_CROSS = QColor(255, 170, 90)      # 被别的人设提到的实体
_MEMORY_DIM = QColor(110, 124, 148, 150)
_MEMORY_HOT = QColor(140, 235, 220)       # used_count > 0
_EDGE_DIM = QColor(120, 140, 170, 26)
_EDGE_HOT = QColor(150, 190, 255, 90)
_EDGE_CROSS = QColor(255, 170, 90, 150)   # 跨人设边：批次 5 的观测物
_TEXT = QColor("#c8d4e6")
_TEXT_DIM = QColor("#7c8aa0")

# 面板整体深色：星图窗口如果顶着白底工具条，会像"贴了张星空壁纸的普通窗口"。
# 这一段只管窗口外壳（条、下拉、按钮），星图本身仍由 `_Canvas` 自绘。
_QSS = """
QWidget { background: #070b12; color: #c8d4e6; }
QLabel { background: transparent; }
QComboBox, QPushButton {
    background: #131c2b; border: 1px solid #24344d; border-radius: 6px;
    padding: 4px 10px; color: #c8d4e6;
}
QComboBox:hover, QPushButton:hover { border-color: #3d5a80; }
QPushButton:pressed { background: #1b2739; }
QComboBox QAbstractItemView {
    background: #131c2b; color: #c8d4e6; border: 1px solid #24344d;
    selection-background-color: #24344d;
}
QScrollArea, QScrollBar { background: transparent; }
QScrollBar:vertical { width: 8px; background: transparent; }
QScrollBar::handle:vertical { background: #24344d; border-radius: 4px; }
/* 下面几条一律走 objectName 作用域：门禁
   `test_non_contract_inline_sheets_are_name_scoped` 不允许控件上挂裸选择器/裸声明集
   （裸声明会顺着父链传染给整棵子树，是这个仓最容易出视觉事故的一类写法）。 */
#graphStats { color: #7c8aa0; }
#graphSide {
    background: #0e1522; border: 1px solid #1c2739; border-radius: 8px;
}
#graphDetailTitle { color: #c8d4e6; font-weight: 600; }
#graphDetailBody { color: #7c8aa0; }
#graphScroll { background: transparent; border: none; }
#graphHolder { background: transparent; }
"""


def _default_db_path():
    """默认读哪只库。

    **优先项目自带的 `data/chats.db`**，而不是直接问 `data_root()`：面板是纯只读
    观察面（`knowledge_graph` 用 `mode=ro` 打开），不需要写权限；而 `data_root()`
    在只读目录/沙箱里会回落到临时目录，那里没有历史数据，星图会空着。项目里确实
    有库就用它，没有才退回落点。
    """
    candidate = project_root() / "data" / "chats.db"
    if candidate.exists():
        return candidate
    return data_root() / "chats.db"


class _Canvas(QWidget):
    """星图画布：自绘、可点选、不持有数据语义。"""

    nodeSelected = pyqtSignal(object)   # GraphNode | None

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setAutoFillBackground(False)
        self._data = kg.GraphData()
        self._pos: dict[str, tuple[float, float]] = {}
        self._radius: dict[str, float] = {}
        self._layout_key: tuple | None = None
        self._hover: str | None = None
        self._selected: str | None = None

    # -- 数据

    def set_graph(self, data: kg.GraphData) -> None:
        self._data = data
        self._hover = None
        self._selected = None
        self._layout_key = None
        self._ensure_layout()
        self.update()

    def graph(self) -> kg.GraphData:
        return self._data

    def selected_node(self) -> kg.GraphNode | None:
        return self._data.node(self._selected) if self._selected else None

    # -- 布局缓存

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
            return 15.0 + 6.0 * w
        if node.kind == kg.KIND_ENTITY:
            return 5.0 + 9.0 * w
        return 2.6 + (6.0 if node.used else 3.0) * w

    def resizeEvent(self, event):  # noqa: N802 - Qt 命名
        self._layout_key = None
        self._ensure_layout()
        super().resizeEvent(event)

    # -- 绘制

    def paintEvent(self, event):  # noqa: N802
        self._ensure_layout()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_background(p)
        if not self._data.nodes:
            self._paint_empty(p)
            p.end()
            return
        self._paint_edges(p)
        self._paint_nodes(p)
        self._paint_hover_label(p)
        p.end()

    def _paint_background(self, p: QPainter) -> None:
        grad = QRadialGradient(QPointF(self.width() * 0.5, self.height() * 0.46),
                               max(self.width(), self.height()) * 0.75)
        grad.setColorAt(0.0, _BG_TOP)
        grad.setColorAt(1.0, _BG_BOTTOM)
        p.fillRect(self.rect(), grad)

    def _paint_empty(self, p: QPainter) -> None:
        p.setPen(QPen(_TEXT_DIM))
        f = QFont(self.font())
        f.setPixelSize(13)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                   "这个人的记忆里还没有实体\n"
                   "—— 对话继续长，节点才会长出来")

    def _paint_edges(self, p: QPainter) -> None:
        max_w = max((e.weight for e in self._data.edges), default=1)
        for e in self._data.edges:
            a = self._pos.get(e.a)
            b = self._pos.get(e.b)
            if not a or not b:
                continue
            ratio = e.weight / max_w
            if e.kind == kg.EDGE_CROSS:
                color = QColor(_EDGE_CROSS)
                color.setAlpha(min(220, 120 + int(100 * ratio)))
                width = 1.6 + 1.4 * ratio
            else:
                color = QColor(_EDGE_HOT if ratio > 0.5 else _EDGE_DIM)
                color.setAlpha(min(150, color.alpha() + int(60 * ratio)))
                width = 0.7 + 1.0 * ratio
            p.setPen(QPen(color, width))
            p.drawLine(QPointF(*a), QPointF(*b))

    def _paint_nodes(self, p: QPainter) -> None:
        touched = {k for e in self._data.edges for k in (e.a, e.b)}
        cross = self._cross_keys()
        for node in self._data.nodes:
            xy = self._pos.get(node.key)
            if not xy:
                continue
            r = self._radius.get(node.key, 4.0)
            center = QPointF(*xy)
            if node.kind == kg.KIND_CORE:
                halo = QRadialGradient(center, r * 4.2)
                halo.setColorAt(0.0, QColor(_CORE_HALO))
                halo.setColorAt(1.0, QColor(150, 200, 255, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(center, r * 4.2, r * 4.2)
                grad = QRadialGradient(center, r)
                grad.setColorAt(0.0, _CORE_CORE)
                grad.setColorAt(1.0, QColor("#8fb8ee"))
                p.setBrush(grad)
                p.drawEllipse(center, r, r)
                continue

            if node.kind == kg.KIND_MEMORY:
                base = _MEMORY_HOT if node.used else _MEMORY_DIM
                color = QColor(base)
                if node.key not in touched:
                    color.setAlpha(90)
            else:
                color = QColor(_ENTITY_CROSS if node.key in cross else _ENTITY)
            if node.key == self._selected:
                p.setPen(QPen(QColor("#ffffff"), 1.6))
            elif node.key == self._hover:
                p.setPen(QPen(QColor("#ffffff"), 1.1))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(center, r, r)

    def _cross_keys(self) -> set[str]:
        """跨人设边的两端。

        `build_graph` 里 cross 边的 a 端是"说起它的那个人设核心"、b 端是撞名的
        实体（`knowledge_graph.py:334`）。两端都染色，这条线才知道接在谁身上。
        """
        keys: set[str] = set()
        for e in self._data.edges:
            if e.kind == kg.EDGE_CROSS:
                keys.add(e.a)
                keys.add(e.b)
        return keys

    def _paint_hover_label(self, p: QPainter) -> None:
        key = self._hover or self._selected
        node = self._data.node(key) if key else None
        if not node:
            return
        xy = self._pos.get(node.key)
        if not xy:
            return
        text = node.label if len(node.label) <= 18 else node.label[:17] + "…"
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        metrics = p.fontMetrics()
        tw = metrics.horizontalAdvance(text) + 14
        th = metrics.height() + 8
        x = min(max(4.0, xy[0] - tw / 2), self.width() - tw - 4)
        y = xy[1] - (self._radius.get(node.key, 4.0) + th + 6)
        if y < 4:
            y = xy[1] + self._radius.get(node.key, 4.0) + 6
        rect = QRectF(x, y, tw, th)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(10, 16, 26, 220))
        p.drawRoundedRect(rect, 5, 5)
        p.setPen(QPen(_TEXT))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    # -- 交互

    def _hit(self, point: QPointF) -> str | None:
        best: tuple[float, str] | None = None
        for node in self._data.nodes:
            xy = self._pos.get(node.key)
            if not xy:
                continue
            d = ((xy[0] - point.x()) ** 2 + (xy[1] - point.y()) ** 2) ** 0.5
            limit = self._radius.get(node.key, 4.0) + 5.0
            if d <= limit and (best is None or d < best[0]):
                best = (d, node.key)
        return best[1] if best else None

    def mouseMoveEvent(self, event):  # noqa: N802
        hit = self._hit(event.position())
        if hit != self._hover:
            self._hover = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit
                           else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        hit = self._hit(event.position())
        self._selected = hit
        self.nodeSelected.emit(self._data.node(hit) if hit else None)
        self.update()
        super().mousePressEvent(event)


class GraphPanel(QWidget):
    """独立窗口：左边星图，右边详情，顶上人设筛选。"""

    def __init__(self, db_path=None, persona: str | None = None,
                 parent=None, close_on_escape: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle("关系星图 · 记忆与实体")
        self.resize(980, 660)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._db_path = db_path or _default_db_path()
        self._persona = persona
        self._close_on_escape = close_on_escape
        self.setStyleSheet(_QSS)
        self._build_ui()
        self.reload()

    # -- UI

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.persona_box = QComboBox()
        self.persona_box.setMinimumWidth(130)
        self.persona_box.currentTextChanged.connect(self._on_persona_changed)
        bar.addWidget(QLabel("人设"))
        bar.addWidget(self.persona_box)

        self.reload_btn = QPushButton("刷新")
        self.reload_btn.clicked.connect(self.reload)
        bar.addWidget(self.reload_btn)

        self.stats_label = QLabel("")
        self.stats_label.setObjectName("graphStats")
        bar.addWidget(self.stats_label, 1)
        root.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(10)
        self.canvas = _Canvas()
        self.canvas.nodeSelected.connect(self._on_node_selected)
        body.addWidget(self.canvas, 3)

        side = QFrame()
        side.setObjectName("graphSide")
        side.setMinimumWidth(240)
        side.setMaximumWidth(340)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(6)
        self.detail_title = QLabel("点一个节点")
        self.detail_title.setObjectName("graphDetailTitle")
        self.detail_title.setWordWrap(True)
        sl.addWidget(self.detail_title)
        self.detail_body = QLabel("")
        self.detail_body.setObjectName("graphDetailBody")
        self.detail_body.setWordWrap(True)
        self.detail_body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll = QScrollArea()
        scroll.setObjectName("graphScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        holder.setObjectName("graphHolder")
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.detail_body)
        hl.addStretch()
        scroll.setWidget(holder)
        sl.addWidget(scroll, 1)
        body.addWidget(side, 1)
        root.addLayout(body, 1)

    # -- 数据

    def reload(self) -> None:
        try:
            personas = kg.known_personas(self._db_path)
        except FileNotFoundError:
            personas = []
        self.persona_box.blockSignals(True)
        current = self.persona_box.currentText()
        self.persona_box.clear()
        self.persona_box.addItem("全部")
        self.persona_box.addItems(personas)
        target = self._persona or current
        idx = self.persona_box.findText(target) if target else 0
        self.persona_box.setCurrentIndex(idx if idx >= 0 else 0)
        self.persona_box.blockSignals(False)
        self._refresh_graph()

    def _selected_persona(self) -> list[str] | None:
        text = self.persona_box.currentText()
        return None if text in ("", "全部") else [text]

    def _refresh_graph(self) -> None:
        personas = self._selected_persona()
        try:
            all_p = kg.known_personas(self._db_path)
            data = kg.build_graph(self._db_path, personas, all_personas=all_p)
        except FileNotFoundError:
            data = kg.GraphData()
        self.canvas.set_graph(data)
        self.detail_title.setText("点一个节点")
        self.detail_body.setText("")
        st = data.stats or {}
        self.stats_label.setText(
            f"记忆 {st.get('memories', 0)} · 实体 {st.get('entities', 0)} · "
            f"边 {st.get('edges', 0)} · 跨人设边 {st.get('cross_edges', 0)} · "
            f"用上的记忆 {st.get('used_memories', 0)}"
            + (f" · 跨线 {'/'.join(st.get('cross_personas') or [])}"
               if st.get("cross_personas") else "")
        )

    def _on_persona_changed(self, _text: str) -> None:
        self._refresh_graph()

    def _on_node_selected(self, node) -> None:
        if node is None:
            self.detail_title.setText("点一个节点")
            self.detail_body.setText("")
            return
        self.detail_title.setText(node.label)
        if node.kind == kg.KIND_MEMORY:
            self.detail_body.setText(node.detail)
            return
        neighbors = self.canvas.graph().neighbors(node.key)
        lines = [node.detail] if node.detail else []
        if neighbors:
            lines.append("")
            lines.append(f"相连 {len(neighbors)} 个节点：")
            for n in neighbors[:14]:
                mark = "↔" if n.kind == kg.KIND_CORE else "·"
                lines.append(f"{mark} {n.label[:28]}")
            if len(neighbors) > 14:
                lines.append(f"… 还有 {len(neighbors) - 14} 个")
        self.detail_body.setText("\n".join(lines))

    # -- 键盘

    def keyPressEvent(self, event):  # noqa: N802
        if self._close_on_escape and event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)
