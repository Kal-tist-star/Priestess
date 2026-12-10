"""记忆工作台。目录沿用 v3 台面的实色层次，深空画布保留星图的缩放和连线。"""

from datetime import datetime

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtGui import QPalette
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar,
    QPushButton, QSlider, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..services import knowledge_graph as kg
from .glass_decor import apply_glass
from .graph_canvas import GraphCanvas
from .styles import apply_px_font


class MemoryWorkbench(QWidget):
    manage_requested = pyqtSignal()
    source_requested = pyqtSignal(int)
    _NARROW_WIDTH = 740

    def __init__(self, *, db_path, persona, all_personas, parent=None, enable_view=None):
        super().__init__(parent)
        self._scope = None
        self._tree_items = {}
        self._selected = ""
        self._narrow = None
        self._data = kg.GraphData()
        self.setObjectName("GlassSurface")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)
        title_row = QHBoxLayout()
        self._title = QLabel("记忆 · 星图")
        self._title.setObjectName("GlassSectionTitle")
        self._title.setProperty("memoryTitle", True)
        apply_px_font(self._title, 17, "sans", bold=True)
        self._directory_toggle = QPushButton("目录")
        self._directory_toggle.setObjectName("GlassSecondaryBtn")
        self._directory_toggle.setCheckable(True)
        self._directory_toggle.setChecked(True)
        self._manage = QPushButton("管理记忆…")
        self._manage.setObjectName("GlassSecondaryBtn")
        self._manage.clicked.connect(self.manage_requested.emit)
        title_row.addWidget(self._title)
        title_row.addStretch()
        title_row.addWidget(self._directory_toggle)
        self._source = QPushButton("来源与纠正")
        self._source.setObjectName("GlassSecondaryBtn")
        self._source.setEnabled(False)
        self._source.clicked.connect(self._open_source)
        title_row.addWidget(self._source)
        self._forecast = QPushButton("遗忘预演")
        self._forecast.setObjectName("GlassSecondaryBtn")
        self._forecast.setEnabled(False)
        self._forecast.clicked.connect(self._show_forecast)
        title_row.addWidget(self._forecast)
        title_row.addWidget(self._manage)
        outer.addLayout(title_row)

        content = QHBoxLayout()
        content.setSpacing(8)
        outer.addLayout(content, 1)
        self._directory = QWidget()
        catalog = QVBoxLayout(self._directory)
        catalog.setContentsMargins(0, 0, 0, 0)
        catalog.setSpacing(8)
        self._search = QLineEdit()
        self._search.setObjectName("GlassInput")
        self._search.setPlaceholderText("搜索记忆或实体")
        self._search.setAccessibleName("搜索记忆或实体")
        self._search.setClearButtonEnabled(True)
        self._group_by = QComboBox()
        self._group_by.setObjectName("GlassInput")
        self._group_by.setAccessibleName("记忆分组")
        self._group_by.addItems(["按话题", "按实体", "按会话"])
        self._tree = QTreeWidget()
        self._tree.setObjectName("GlassNav")
        self._tree.setProperty("memoryDirectory", True)
        self._tree.setAccessibleName("记忆目录")
        self._tree.setColumnCount(1)
        self._tree.setHeaderHidden(True)
        self._tree.setUniformRowHeights(True)
        self._state = QLabel()
        self._state.setObjectName("GlassSettingHint")
        self._state.setWordWrap(True)
        self._detail = QPlainTextEdit()
        self._detail.setObjectName("GlassInput")
        self._detail.setReadOnly(True)
        self._detail.setAccessibleName("所选记忆详情")
        self._detail.hide()
        for widget in (self._search, self._group_by, self._state):
            catalog.addWidget(widget)
        catalog.addWidget(self._tree, 3)
        catalog.addWidget(self._detail, 2)
        content.addWidget(self._directory)
        self.canvas = GraphCanvas(db_path, persona, all_personas=all_personas,
                                  page_mode=True, enable_view=enable_view)
        content.addWidget(self.canvas, 1)

        for widget in (self._directory_toggle, self._manage, self._search, self._group_by,
                       self._tree, self._state, self._detail):
            apply_px_font(widget, 13, "sans")
        self._directory_toggle.toggled.connect(self._layout_content)
        self._search.textChanged.connect(self._rebuild_directory)
        self._search.returnPressed.connect(self._activate_first_result)
        self._group_by.currentIndexChanged.connect(self._rebuild_directory)
        self._tree.currentItemChanged.connect(self._on_directory_selection)
        self._tree.itemClicked.connect(self._open_selected_on_map)
        self._tree.itemActivated.connect(self._open_selected_on_map)
        self.canvas.node_selected.connect(self._on_map_selection)
        self.canvas.graph_changed.connect(self._on_graph_changed)
        self.canvas.view_failed.connect(self._layout_content)

    def sync_scope(self, persona, owner_id=None):
        scope = (persona, owner_id)
        self._manage.setVisible(owner_id is None)
        self._title.setText(f"记忆 · {persona}")
        if self._scope != scope:
            self._scope = scope
            self._selected = ""
            with QSignalBlocker(self._search):
                self._search.clear()
            self._detail.clear()
            self.canvas.set_persona(persona, owner_id=owner_id)
        else:
            self.canvas.refresh()

    def _open_source(self):
        if self._selected.startswith("mem:"):
            self.source_requested.emit(int(self._selected[4:]))

    def _show_forecast(self):
        from ..services.episodic_memory import decayed_significance
        node = self._data.node(self._selected)
        if node is None or node.kind != kg.KIND_MEMORY:
            return
        try:
            created = datetime.fromisoformat(node.created)
            age = max(0, (datetime.now(created.tzinfo) - created).days)
        except (ValueError, TypeError):
            age = 0
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("记忆遗忘预演")
        dialog.setMinimumWidth(400)
        layout = QVBoxLayout(dialog)
        title = QLabel(node.label)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(QLabel("按情景记忆的时间衰减公式预演，数据库保持原样。"))
        day = QLabel()
        layout.addWidget(day)
        meter = QProgressBar()
        meter.setAccessibleName("预估显著度")
        layout.addWidget(meter)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setAccessibleName("向未来移动天数")
        slider.setRange(0, 365)
        layout.addWidget(slider)

        def update(days):
            score = decayed_significance(node.significance, age + days, node.used)
            day.setText(f"未来 {days} 天 · 已在对话中使用 {node.used} 次")
            meter.setValue(round(100 * score))

        slider.valueChanged.connect(update)
        update(0)
        dialog.show()

    def focus_directory(self):
        self._directory_toggle.setChecked(True)
        self._search.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_content()

    def _layout_content(self):
        has_map = self.canvas.has_view()
        narrow = self.width() < self._NARROW_WIDTH
        if self._narrow != narrow:
            self._narrow = narrow
            with QSignalBlocker(self._directory_toggle):
                self._directory_toggle.setChecked(not narrow or not has_map)
        show_directory = self._directory_toggle.isChecked() or not has_map
        self._directory_toggle.setText(
            ("返回星图" if narrow else "收起目录") if show_directory else "目录")
        self._directory_toggle.setVisible(has_map)
        self._directory.setVisible(show_directory)
        self.canvas.setVisible(has_map and (not narrow or not show_directory))
        if narrow or not has_map:
            self._directory.setMinimumWidth(0)
            self._directory.setMaximumWidth(16777215)
        else:
            self._directory.setFixedWidth(248)
        self._detail.setVisible(not has_map and bool(self._selected))

    def _on_graph_changed(self, data):
        self._data = data
        if self._selected and data.node(self._selected) is None:
            self._selected = ""
            self._detail.clear()
        self._source.setEnabled(self._selected.startswith('mem:'))
        self._forecast.setEnabled(self._source.isEnabled())
        self._rebuild_directory()
        self._layout_content()

    def _rebuild_directory(self):
        query = self._search.text().strip().casefold()
        nodes = {n.key: n for n in self._data.nodes if n.kind != kg.KIND_CORE}
        groups = {}
        entities = {}
        if self._group_by.currentIndex() == 1:
            for edge in self._data.edges:
                if edge.kind == kg.EDGE_MENTION and edge.a in nodes and edge.b in nodes:
                    left, right = nodes[edge.a], nodes[edge.b]
                    memory, entity = (left, right) if left.kind == kg.KIND_MEMORY else (right, left)
                    entities.setdefault(memory.key, []).append(entity.label)
        for node in nodes.values():
            terms = entities.get(node.key, [])
            if query and query not in " ".join((node.label, node.detail, node.category, *terms)).casefold():
                continue
            if self._group_by.currentIndex() == 2 and node.kind == kg.KIND_MEMORY:
                labels = [f"会话 {node.session_id[:8]}" if node.session_id else "未记录来源"]
            else:
                labels = terms or ["实体" if node.kind == kg.KIND_ENTITY else (node.category or "未分类")]
            for label in labels:
                groups.setdefault(label, []).append(node)

        with QSignalBlocker(self._tree):
            self._tree.clear()
            self._tree_items = {}
            for label in sorted(groups):
                group = QTreeWidgetItem(self._tree, [label])
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                for node in groups[label]:
                    child = QTreeWidgetItem(group, [node.label])
                    child.setData(0, Qt.ItemDataRole.UserRole, node.key)
                    self._tree_items.setdefault(node.key, child)
                group.setExpanded(True)
            self._mark_directory_selection()

        if self._tree_items:
            self._state.setText(f"{len(self._tree_items)} 项")
        else:
            self._state.setText("没有匹配的记忆" if query else "这个范围还没有记忆")

    def _mark_directory_selection(self):
        item = self._tree_items.get(self._selected)
        if item is not None:
            self._tree.setCurrentItem(item)
            self._tree.scrollToItem(item)

    def _activate_first_result(self):
        item = next(iter(self._tree_items.values()), None)
        if item is not None:
            with QSignalBlocker(self._tree):
                self._tree.setCurrentItem(item)
            self._open_selected_on_map(item)

    def _open_selected_on_map(self, item, _column=0):
        if not item.data(0, Qt.ItemDataRole.UserRole):
            return
        self._on_directory_selection(item)
        if self._narrow and self.canvas.has_view():
            self._directory_toggle.setChecked(False)

    def _on_directory_selection(self, item, _column_or_previous=None):
        key = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if key and self._select(key):
            self.canvas.focus_node(key)

    def _on_map_selection(self, key):
        if not key:
            self._selected = ""
            self._source.setEnabled(False)
            self._forecast.setEnabled(False)
            self._detail.clear()
            with QSignalBlocker(self._tree):
                self._tree.setCurrentItem(None)
            return
        if not self._select(key):
            return
        if key not in self._tree_items and self._search.text():
            self._search.clear()
        with QSignalBlocker(self._tree):
            self._mark_directory_selection()

    def _select(self, key):
        node = self._data.node(key)
        if node is None:
            return False
        if node.kind == kg.KIND_CORE:
            self._tree.clearSelection()
            return False
        self._selected = key
        self._source.setEnabled(key.startswith('mem:'))
        self._forecast.setEnabled(self._source.isEnabled())
        details = [node.detail or node.label, node.category, node.created[:16].replace("T", " ")]
        self._detail.setPlainText("\n".join(filter(None, details)))
        self._detail.setVisible(not self.canvas.has_view())
        return True

    def apply_palette(self):
        from .styles import resolved_tokens
        from PyQt6.QtGui import QColor

        theme = resolved_tokens()
        palette = self.palette()
        for role, token in {
            QPalette.ColorRole.Window: "bg_container", QPalette.ColorRole.WindowText: "text_primary",
            QPalette.ColorRole.Base: "bg_start", QPalette.ColorRole.AlternateBase: "bg_card",
            QPalette.ColorRole.Text: "text_primary", QPalette.ColorRole.Button: "bg_card",
            QPalette.ColorRole.ButtonText: "text_primary", QPalette.ColorRole.PlaceholderText: "text_secondary",
            QPalette.ColorRole.Highlight: "bg_hover", QPalette.ColorRole.HighlightedText: "text_primary",
        }.items():
            palette.setColor(role, QColor(theme[token]))
        self.setPalette(palette)
        apply_glass(self)
