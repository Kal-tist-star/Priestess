"""记忆星图 · 独立页（视觉语言 v2 批 N6, 2026-11-01）

「星图单独做一个页面」（用户拍板）：主窗回归聊天全幅，星图搬进这个独立窗口。
深空星仪风格 = Obsidian 图谱的可读性（hover 邻居高亮/节点星等）× 游戏星图的
仪式感（EVE/星战：固定信息卡、搜索定位、滚轮缩放）——页面本体在 graph_canvas
的 v3 模板里，本文件只管窗口壳：

  · 工具条 = 人设切换（定调 1/3：每人一份、整图切换）+ 刷新
  · 关窗 = 藏（画布与布局不销毁，重开秒回）；真正退出走应用退出
  · 后台全停（定调 11③）由 GraphCanvas 自己的 hideEvent/showEvent 承担
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QVBoxLayout, QWidget,
)

from .graph_canvas import GraphCanvas
from .styles import apply_px_font, resolved_tokens


class StarmapWindow(QMainWindow):
    """记忆星图独立窗口：工具条（人设/刷新）+ 全幅画布。"""

    def __init__(self, personas: list[str], persona: str = "银狼",
                 on_close=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("记忆星图 · 普瑞塞斯")
        self.resize(1280, 800)
        self._on_close_cb = on_close
        self._personas = list(personas)
        self._persona = persona

        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ── 工具条 ──
        bar = QWidget()
        bar.setObjectName("StarmapBar")
        bar.setFixedHeight(46)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 6, 14, 6)
        bl.setSpacing(10)
        title = QLabel("◆ 记忆星图")
        apply_px_font(title, 13, "brand", bold=True)
        bl.addWidget(title)
        self._combo = QComboBox()
        self._combo.setObjectName("StarmapCombo")
        self._combo.addItems(self._personas)
        if persona in self._personas:
            self._combo.setCurrentText(persona)
        self._combo.currentTextChanged.connect(self._on_persona_changed)
        apply_px_font(self._combo, 11, "sans")
        bl.addWidget(self._combo)
        self._count_label = QLabel("—")
        self._count_label.setObjectName("StarmapCount")
        apply_px_font(self._count_label, 10, "mono")
        bl.addWidget(self._count_label)
        bl.addStretch(1)
        refresh = QPushButton("重新布局")
        refresh.setObjectName("StarmapRefresh")
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.clicked.connect(lambda: self.canvas.refresh())
        apply_px_font(refresh, 11, "sans")
        bl.addWidget(refresh)
        self._style_bar()
        lay.addWidget(bar)

        line = QFrame()
        line.setFixedHeight(1)
        line.setObjectName("StarmapBarLine")
        lay.addWidget(line)

        # ── 画布（v3 深空星仪页） ──
        self.canvas = GraphCanvas(all_personas=self._personas, persona=self._persona,
                                  page_mode=True)
        self.canvas.node_selected.connect(self._on_node_selected)
        lay.addWidget(self.canvas, 1)

    # ── 窗口语义 ────────────────────────────────────────────────────────

    def closeEvent(self, event):  # noqa: N802 - Qt 命名
        """关窗 = 藏（rail 勾选复位由回调做）；数据与画布不销毁。"""
        event.ignore()
        self.hide()
        if self._on_close_cb is not None:
            self._on_close_cb()

    def set_persona(self, name: str):
        """换角色（定调 1/3：每人一份、整图切换）。"""
        if name == self._persona:
            return
        self._persona = name
        idx = self._combo.findText(name)
        if idx >= 0:
            self._combo.blockSignals(True)
            self._combo.setCurrentIndex(idx)
            self._combo.blockSignals(False)
        self.canvas.set_persona(name)

    def _on_persona_changed(self, name: str):
        self._persona = name
        self.canvas.set_persona(name)

    def _on_node_selected(self, key: str):
        pass  # v3 页内信息卡已承载详情; 预留桥回程（未来联动聊天区引用）

    def _style_bar(self):
        """工具条配色 —— 选择器一律 #objectName 作用域（裸类型会被
        test_non_contract_inline_sheets_are_name_scoped 拦下）, 圆角走令牌目录。"""
        t = resolved_tokens()
        r = t["radius"]
        self._combo.setStyleSheet(f"""
            QComboBox#StarmapCombo {{
                background: {t['bg_input']}; color: {t['text_primary']};
                border: 1px solid {t['border']}; border-radius: {r['button']}px;
                padding: 3px 10px;
            }}
            QComboBox#StarmapCombo:hover {{ border-color: {t['primary']}; }}
            QComboBox#StarmapCombo QAbstractItemView {{
                background: {t['overlay_bg']}; color: {t['text_primary']};
                border: 1px solid {t['border']};
            }}
        """)
        refresh_btn = self.findChild(QPushButton, "StarmapRefresh")
        if refresh_btn is not None:
            refresh_btn.setStyleSheet(f"""
                QPushButton#StarmapRefresh {{
                    background: {t['bg_input']}; color: {t['text_secondary']};
                    border: 1px solid {t['border']}; border-radius: {r['button']}px;
                    padding: 3px 12px;
                }}
                QPushButton#StarmapRefresh:hover {{
                    color: {t['primary']}; border-color: {t['primary']};
                }}
            """)
        bar = self.findChild(QWidget, "StarmapBar")
        if bar is not None:
            bar.setStyleSheet(f"""
                QWidget#StarmapBar, QLabel#StarmapCount {{
                    background: {t['bg_container']}; color: {t['text_secondary']};
                }}
                QLabel#StarmapCount {{ background: transparent; }}
                QFrame#StarmapBarLine {{ background: {t['border_soft']}; }}
            """)
