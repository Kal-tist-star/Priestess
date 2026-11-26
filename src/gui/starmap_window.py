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
from PyQt6.QtGui import QColor, QPalette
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
        central.setObjectName("StarmapCentral")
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
        title.setObjectName("StarmapTitle")
        apply_px_font(title, 13, "brand", bold=True)
        # 条是固定深空的，标题必须跟着亮；控件级 name-scoped 表优先级比条高，
        # 条上那条 QLabel#StarmapTitle 会被它盖掉（实测 sha 完全不变）。
        title.setStyleSheet("#StarmapTitle { color: #cfd8ea; }")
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
        self._refresh_btn = QPushButton("重新布局")
        self._refresh_btn.setObjectName("StarmapRefresh")
        self._refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.clicked.connect(lambda: self.canvas.refresh())
        apply_px_font(self._refresh_btn, 11, "sans")
        bl.addWidget(self._refresh_btn)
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
        # 这一页的底是固定深空（#0a0f1c），按钮/下拉不能再用"半透明白 + 令牌"
        # —— 那套是给玻璃面板用的，压在深空上会算成一块浅灰白，比纸还亮。
        # 所以这里用实色 + 只取令牌的圆角/主色。
        # QSS 的 background 对 QComboBox / QPushButton 默认不落地(边框照画,
        # 底色仍走 palette 的 Button 色 → 深空底上是一块浅灰白)。补上
        # WA_StyledBackground, 让样式表接管背景自绘。
        self._combo.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._combo.setStyleSheet(f"""
            QComboBox#StarmapCombo {{
                background-color: #141b2e; color: #cfd8ea;
                border: 1px solid rgba(120, 140, 200, 0.28);
                border-radius: {r['button']}px; padding: 3px 10px;
            }}
            QComboBox#StarmapCombo:hover {{ border-color: {t['primary']}; }}
            QComboBox#StarmapCombo QAbstractItemView {{
                background-color: #141b2e; color: #cfd8ea;
                border: 1px solid rgba(120, 140, 200, 0.28);
                selection-background-color: rgba(111, 123, 255, 0.32);
            }}
        """)
        refresh_btn = getattr(self, "_refresh_btn", None)
        if refresh_btn is not None:
            # QSS 在这只按钮上死活不落地（WA_StyledBackground 也不管用，实测
            # 条里仍是 palette 的浅灰 Button 色）—— 直接改调色板，绕开样式表。
            refresh_btn.setFlat(True)   # 只留文字：默认那块浅灰 Button 底怎么设都不掉
            refresh_btn.setAutoFillBackground(True)
            _pal = refresh_btn.palette()
            _pal.setColor(QPalette.ColorRole.Button, QColor("#1b2440"))
            _pal.setColor(QPalette.ColorRole.ButtonText, QColor("#cfd8ea"))
            refresh_btn.setPalette(_pal)
            refresh_btn.setStyleSheet(f"""
                QPushButton#StarmapRefresh {{
                    background-color: #141b2e; color: #cfd8ea;
                    border: 1px solid rgba(120, 140, 200, 0.28);
                    border-radius: {r['button']}px; padding: 3px 12px;
                }}
                QPushButton#StarmapRefresh:hover {{
                    color: {t['primary']}; border-color: {t['primary']};
                }}
            """)
        bar = self.findChild(QWidget, "StarmapBar")
        if bar is not None:
            # 工具条跟**深空**走，不跟主题令牌走：这一页的画布是固定深空的星图
            # （同 ambient_canvas 的先例），条要是白的，窗口就成"白框套黑图"。
            bar.setStyleSheet(f"""
                QWidget#StarmapBar {{
                    background: rgba(10, 15, 28, 0.92); color: {t['text_secondary']};
                }}
                QLabel#StarmapCount {{ background: transparent; color: {t['text_hint']}; }}
                QLabel#StarmapTitle {{ background: transparent; color: #cfd8ea; }}
                QFrame#StarmapBarLine {{ background: rgba(120, 140, 200, 0.16); }}
            """)
        central = self.findChild(QWidget, "StarmapCentral")
        if central is not None:
            central.setStyleSheet("QWidget#StarmapCentral { background: #0a0f1c; }")
