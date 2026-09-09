"""浮动设置面板 V7 — 修复文字遮挡问题

关键修复：
- 每个表单行用独立容器包裹，防止控件遮挡提示文字
- 移除 setFixedHeight 与 stylesheet padding 冲突
- 提示文字使用独立 objectName 以便单独设置样式
"""

import math
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QListWidgetItem, QStackedWidget, QFrame,
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QCheckBox, QSlider,
    QSizePolicy, QScrollArea,
)
from PyQt5.QtCore import Qt, pyqtSignal, QPropertyAnimation, QEasingCurve, QPoint, QRect
from PyQt5.QtGui import QFont, QColor, QPainter, QPen, QPainterPath, QBrush

from .styles import theme, mono_font, color_alpha, get_sidebar_nav_style
from .splash_screen import _try_mono_font


class SettingsPanel(QWidget):
    """浮动设置面板 — 左侧导航 + 右侧页面"""

    close_requested = pyqtSignal()
    theme_changed = pyqtSignal(str)
    config_changed = pyqtSignal(str, object)  # (key_path, value)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._expanded = False
        self._anim = None
        self._config_manager = None
        self._build_ui()
        self._connect_signals()
        self.apply_theme()
        self.hide()

    def _build_ui(self):
        self.setObjectName("settingsPanel")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 左侧导航 ──
        self._nav = QListWidget()
        self._nav.setFixedWidth(80)
        self._nav.setObjectName("panelNav")
        for label in ["模型", "角色", "语音", "外观", "云端"]:
            self._nav.addItem(QListWidgetItem(label))
        self._nav.setCurrentRow(0)
        self._nav.currentRowChanged.connect(self._switch_page)
        root.addWidget(self._nav)

        # ── 右侧：标题栏 + 页面栈 ──
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)

        # 标题栏
        header = QWidget()
        header.setFixedHeight(38)
        header.setObjectName("panelHeader")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(14, 0, 8, 0)
        title = QLabel("◆ SETTINGS")
        title.setFont(mono_font(12))
        title.setObjectName("panelTitle")
        hlay.addWidget(title)
        hlay.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(26, 26)
        close_btn.setFont(mono_font(10))
        close_btn.setObjectName("panelCloseBtn")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close_requested.emit)
        hlay.addWidget(close_btn)
        right_lay.addWidget(header)

        # 分隔线
        div = QFrame()
        div.setFixedHeight(2)
        div.setObjectName("panelDivider")
        right_lay.addWidget(div)

        # 页面栈
        self._stack = QStackedWidget()
        self._stack.setObjectName("panelStack")
        self._stack.addWidget(self._make_model_page())
        self._stack.addWidget(self._make_persona_page())
        self._stack.addWidget(self._make_voice_page())
        self._stack.addWidget(self._make_appearance_page())
        self._stack.addWidget(self._make_cloud_page())
        right_lay.addWidget(self._stack, 1)

        root.addWidget(right, 1)

    def _connect_signals(self):
        """连接控件变更信号到自动保存"""
        self._gpu_slider.valueChanged.connect(
            lambda v: self._save_setting("local.n_gpu_layers", v))
        self._temp_spin.valueChanged.connect(
            lambda v: self._save_setting("local.temperature", round(v, 2)))
        self._provider_combo.currentTextChanged.connect(
            lambda v: self._save_setting("api.default_provider", v.lower()))
        self._claude_key.editingFinished.connect(
            lambda: self._save_setting("api.claude_api_key", self._claude_key.text()))
        self._openai_key.editingFinished.connect(
            lambda: self._save_setting("api.openai_api_key", self._openai_key.text()))
        self._deepseek_key.editingFinished.connect(
            lambda: self._save_setting("api.deepseek_api_key", self._deepseek_key.text()))
        self._tts_check.toggled.connect(
            lambda v: self._save_setting("voice.tts_enabled", v))
        self._gptsovits_check.toggled.connect(
            lambda v: self._save_setting("voice.gpt_sovits_enabled", v))
        self._font_spin.valueChanged.connect(self._on_font_size_changed)

    def _save_setting(self, key_path: str, value):
        """保存单个设置项到配置"""
        if self._config_manager:
            self._config_manager.set(key_path, value)
            self.config_changed.emit(key_path, value)

    def _on_font_size_changed(self, value):
        """字体大小改变时立即应用"""
        from .styles import apply_font_size
        apply_font_size(int(value))
        self._save_setting("ui.font_size", int(value))

    def load_from_config(self, config_manager):
        """从配置加载值到控件（阻塞信号避免循环触发）"""
        self._config_manager = config_manager
        cfg = config_manager.config

        self._gpu_slider.blockSignals(True)
        self._gpu_slider.setValue(cfg.local_n_gpu_layers)
        self._gpu_val.setText(str(cfg.local_n_gpu_layers))
        self._gpu_slider.blockSignals(False)

        self._temp_spin.blockSignals(True)
        self._temp_spin.setValue(cfg.local_temperature)
        self._temp_spin.blockSignals(False)

        provider_map = {"local": 0, "claude": 1, "openai": 2, "deepseek": 3}
        idx = provider_map.get(cfg.default_provider, 0)
        self._provider_combo.blockSignals(True)
        self._provider_combo.setCurrentIndex(idx)
        self._provider_combo.blockSignals(False)

        # API密钥：先尝试解密
        claude_key = config_manager.get_api_key("claude")
        openai_key = config_manager.get_api_key("openai")
        deepseek_key = config_manager.get_api_key("deepseek")
        self._claude_key.blockSignals(True)
        self._openai_key.blockSignals(True)
        self._deepseek_key.blockSignals(True)
        self._claude_key.setText(claude_key)
        self._openai_key.setText(openai_key)
        self._deepseek_key.setText(deepseek_key)
        self._claude_key.blockSignals(False)
        self._openai_key.blockSignals(False)
        self._deepseek_key.blockSignals(False)

        self._tts_check.blockSignals(True)
        self._tts_check.setChecked(cfg.tts_enabled)
        self._tts_check.blockSignals(False)

        self._gptsovits_check.blockSignals(True)
        self._gptsovits_check.setChecked(cfg.gpt_sovits_enabled)
        self._gptsovits_check.blockSignals(False)

        self._font_spin.blockSignals(True)
        self._font_spin.setValue(cfg.font_size)
        self._font_spin.blockSignals(False)
        # 应用字体大小
        from .styles import apply_font_size
        apply_font_size(cfg.font_size)

        theme_idx = 0 if cfg.theme == "dark" else 1
        self._theme_combo.blockSignals(True)
        self._theme_combo.setCurrentIndex(theme_idx)
        self._theme_combo.blockSignals(False)

    # ══════════════════════════════════════════════════════
    #  辅助：表单行（标签在上，控件在下，提示在最下）
    # ══════════════════════════════════════════════════════
    def _add_form_row(self, parent_layout, label_text, widget, hint=""):
        """添加一个表单行：标签 → 控件 → 提示，用独立容器包裹防止遮挡"""
        t = theme()
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        row_lay = QVBoxLayout(container)
        row_lay.setContentsMargins(0, 0, 0, 0)
        row_lay.setSpacing(4)

        # 标签
        lbl = QLabel(label_text)
        lbl.setObjectName("settingLabel")
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        row_lay.addWidget(lbl)

        # 控件
        widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        row_lay.addWidget(widget)

        # 提示
        if hint:
            h = QLabel(hint)
            h.setWordWrap(True)
            h.setObjectName("settingHint")
            h.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
            row_lay.addWidget(h)

        parent_layout.addWidget(container)

    # ══════════════════════════════════════════════════════
    #  模型页
    # ══════════════════════════════════════════════════════
    def _make_model_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)

        t = QLabel("本地模型")
        t.setFont(mono_font(14))
        t.setObjectName("pageSubtitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        self._model_label = QLabel("未加载")
        self._model_label.setObjectName("modelInfo")
        self._model_label.setWordWrap(True)
        lay.addWidget(self._model_label)

        # GPU Layers — 标签 + 滑块行
        self._gpu_slider = QSlider(Qt.Horizontal)
        self._gpu_slider.setRange(0, 50)
        self._gpu_slider.setValue(33)
        self._gpu_slider.setObjectName("settingSlider")

        gpu_row = QHBoxLayout()
        gpu_row.setContentsMargins(0, 0, 0, 0)
        gpu_row.setSpacing(8)
        gpu_row.addWidget(self._gpu_slider, 1)
        self._gpu_val = QLabel("33")
        self._gpu_val.setObjectName("settingLabel")
        self._gpu_val.setFixedWidth(28)
        self._gpu_val.setAlignment(Qt.AlignCenter)
        self._gpu_slider.valueChanged.connect(lambda v: self._gpu_val.setText(str(v)))
        gpu_row.addWidget(self._gpu_val)
        gpu_w = QWidget()
        gpu_w.setStyleSheet("background: transparent;")
        gpu_w.setLayout(gpu_row)
        self._add_form_row(lay, "GPU Layers:", gpu_w)

        # Temperature
        self._temp_spin = QDoubleSpinBox()
        self._temp_spin.setRange(0.0, 2.0)
        self._temp_spin.setSingleStep(0.1)
        self._temp_spin.setValue(0.7)
        self._temp_spin.setObjectName("settingSpin")
        self._add_form_row(lay, "Temperature:", self._temp_spin,
                           "值越高回复越随机，值越低回复越确定")

        lay.addStretch(1)
        return page

    # ══════════════════════════════════════════════════════
    #  角色页
    # ══════════════════════════════════════════════════════
    def _make_persona_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        t = QLabel("角色管理")
        t.setFont(mono_font(14))
        t.setObjectName("pageSubtitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        desc = QLabel("选择你的AI伙伴，点击可切换当前使用的AI人设")
        desc.setWordWrap(True)
        desc.setObjectName("settingLabel")
        lay.addWidget(desc)

        self._persona_list = QListWidget()
        self._persona_list.setObjectName("personaList")
        self._persona_list.setWordWrap(True)
        lay.addWidget(self._persona_list, 1)

        return page

    # ══════════════════════════════════════════════════════
    #  语音页
    # ══════════════════════════════════════════════════════
    def _make_voice_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)

        t = QLabel("语音设置")
        t.setFont(mono_font(14))
        t.setObjectName("pageSubtitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        self._tts_check = QCheckBox("启用 TTS")
        self._tts_check.setObjectName("settingCheck")
        self._add_form_row(lay, "", self._tts_check,
                           "使用系统TTS引擎将文字转为语音输出")

        self._gptsovits_check = QCheckBox("启用 GPT-SoVITS")
        self._gptsovits_check.setObjectName("settingCheck")
        self._add_form_row(lay, "", self._gptsovits_check,
                           "使用GPT-SoVITS模型进行高质量语音克隆")

        lay.addStretch(1)
        return page

    # ══════════════════════════════════════════════════════
    #  外观页
    # ══════════════════════════════════════════════════════
    def _make_appearance_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)

        t = QLabel("外观设置")
        t.setFont(mono_font(14))
        t.setObjectName("pageSubtitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        self._theme_combo = QComboBox()
        self._theme_combo.addItems(["霓虹黑夜", "浅紫白天"])
        self._theme_combo.setObjectName("settingCombo")
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        self._add_form_row(lay, "主题风格:", self._theme_combo,
                           "按 Ctrl+T 可快速切换")

        self._font_spin = QSpinBox()
        self._font_spin.setRange(10, 24)
        self._font_spin.setSingleStep(1)
        self._font_spin.setValue(13)
        self._font_spin.setSuffix(" px")
        self._font_spin.setObjectName("settingSpin")
        self._add_form_row(lay, "字体大小:", self._font_spin,
                           "10-24px | 默认13px")

        lay.addStretch(1)
        return page

    # ══════════════════════════════════════════════════════
    #  云端页
    # ══════════════════════════════════════════════════════
    def _make_cloud_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)

        t = QLabel("云端 API")
        t.setFont(mono_font(14))
        t.setObjectName("pageSubtitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        self._provider_combo = QComboBox()
        self._provider_combo.addItems(["LOCAL", "CLAUDE", "OPENAI", "DEEPSEEK"])
        self._provider_combo.setObjectName("settingCombo")
        self._add_form_row(lay, "API 提供商:", self._provider_combo,
                           "LOCAL为本地模型，其他为云端API")

        self._claude_key = QLineEdit()
        self._claude_key.setEchoMode(QLineEdit.Password)
        self._claude_key.setPlaceholderText("sk-ant-api03-...")
        self._claude_key.setObjectName("settingInput")
        self._add_form_row(lay, "Claude API Key:", self._claude_key)

        self._openai_key = QLineEdit()
        self._openai_key.setEchoMode(QLineEdit.Password)
        self._openai_key.setPlaceholderText("sk-proj-...")
        self._openai_key.setObjectName("settingInput")
        self._add_form_row(lay, "OpenAI API Key:", self._openai_key)

        self._deepseek_key = QLineEdit()
        self._deepseek_key.setEchoMode(QLineEdit.Password)
        self._deepseek_key.setPlaceholderText("sk-...")
        self._deepseek_key.setObjectName("settingInput")
        self._add_form_row(lay, "DeepSeek API Key:", self._deepseek_key)

        lay.addStretch(1)
        return page

    # ══════════════════════════════════════════════════════
    #  导航切换
    # ══════════════════════════════════════════════════════
    def _switch_page(self, index):
        self._stack.setCurrentIndex(index)

    def switch_to_page(self, index):
        if 0 <= index < self._nav.count():
            self._nav.setCurrentRow(index)
            self._stack.setCurrentIndex(index)

    def _on_theme_changed(self, index):
        self.theme_changed.emit("night" if index == 0 else "day")

    # ══════════════════════════════════════════════════════
    #  主题
    # ══════════════════════════════════════════════════════
    def apply_theme(self):
        t = theme()

        self.setStyleSheet(f"""
            QWidget#settingsPanel {{ background: {t.bg_card}; }}
            QWidget {{ color: {t.text_primary}; }}
        """)

        hdr = self.findChild(QWidget, "panelHeader")
        if hdr:
            hdr.setStyleSheet(f"background: {t.header_bg}; border-bottom: 1px solid {t.divider};")
        ttl = self.findChild(QLabel, "panelTitle")
        if ttl:
            ttl.setStyleSheet(f"color: {t.neon_cyan}; background: transparent; border: none; font-weight: 700;")
        cb = self.findChild(QPushButton, "panelCloseBtn")
        if cb:
            cb.setStyleSheet(f"""
                QPushButton {{ color: {t.text_secondary}; background: transparent; border: none; border-radius: 6px; }}
                QPushButton:hover {{ color: {t.neon_pink}; background: {color_alpha(t.neon_pink, 10)}; }}
            """)
        dv = self.findChild(QFrame, "panelDivider")
        if dv:
            dv.setStyleSheet(f"background: {t.neon_cyan}; border: none; max-height: 1px;")

        self._nav.setStyleSheet(get_sidebar_nav_style())
        self._stack.setStyleSheet(f"background: {t.bg_card}; border: none;")

        # 角色列表
        pl = self.findChild(QListWidget, "personaList")
        if pl:
            pl.setStyleSheet(f"""
                QListWidget {{
                    background: {t.bg_input}; border: 1px solid {t.border};
                    border-radius: 8px; padding: 4px; outline: none;
                }}
                QListWidget::item {{
                    color: {t.text_primary}; padding: 8px 10px; margin: 2px;
                    border-radius: 6px; background: transparent; border: none;
                }}
                QListWidget::item:selected {{
                    background: {t.sidebar_active}; color: {t.neon_cyan};
                }}
                QListWidget::item:hover {{ background: {color_alpha(t.neon_cyan, 8)}; }}
            """)

        # 通用控件样式
        from .styles import get_base_font_size
        base = get_base_font_size()
        label_s = f"color: {t.text_primary}; background: transparent; border: none; font-size: {base - 1}px;"
        hint_s = f"color: {t.text_secondary}; background: transparent; border: none; font-size: {base - 2}px;"
        input_s = f"""
            QLineEdit {{
                background: {t.bg_input}; border: 1px solid {t.border};
                border-radius: 6px; padding: 6px 10px; color: {t.text_primary}; font-size: {base - 1}px;
                min-height: 24px;
            }}
            QLineEdit:focus {{ border-color: {t.neon_cyan}; }}
        """
        combo_s = f"""
            QComboBox {{
                background: {t.bg_input}; border: 1px solid {t.border};
                border-radius: 6px; padding: 6px 10px; color: {t.text_primary}; font-size: {base - 1}px;
                min-height: 24px;
            }}
            QComboBox:hover {{ border-color: {t.neon_cyan}; }}
            QComboBox QAbstractItemView {{
                background: {t.bg_card}; color: {t.text_primary};
                border: 1px solid {t.border}; selection-background-color: {t.bg_hover};
            }}
        """
        spin_s = f"""
            QDoubleSpinBox {{
                background: {t.bg_input}; border: 1px solid {t.border};
                border-radius: 6px; padding: 4px 8px; color: {t.text_primary}; font-size: {base - 1}px;
                min-height: 24px;
            }}
            QDoubleSpinBox:focus {{ border-color: {t.neon_cyan}; }}
        """
        check_s = f"""
            QCheckBox {{ color: {t.text_primary}; background: transparent; spacing: 8px; font-size: {base - 1}px; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border-radius: 4px;
                border: 1.5px solid {t.border}; background: {t.bg_input};
            }}
            QCheckBox::indicator:checked {{ background: {t.neon_cyan}; border-color: {t.neon_cyan}; }}
        """
        slider_s = f"""
            QSlider::groove:horizontal {{ height: 4px; background: {t.border}; border-radius: 2px; }}
            QSlider::handle:horizontal {{
                width: 14px; height: 14px; margin: -5px 0;
                background: {t.neon_cyan}; border-radius: 7px;
            }}
            QSlider::sub-page:horizontal {{ background: {t.neon_cyan}; border-radius: 2px; }}
        """

        for w in self.findChildren(QLabel):
            if w.objectName() == "settingLabel":
                w.setStyleSheet(label_s)
            elif w.objectName() == "settingHint":
                w.setStyleSheet(hint_s)
            elif w.objectName() in ("pageSubtitle", "modelInfo"):
                w.setStyleSheet(label_s)
        for w in self.findChildren(QLineEdit):
            w.setStyleSheet(input_s)
        for w in self.findChildren(QComboBox):
            w.setStyleSheet(combo_s)
        for w in self.findChildren(QDoubleSpinBox):
            w.setStyleSheet(spin_s)
        for w in self.findChildren(QCheckBox):
            w.setStyleSheet(check_s)
        for w in self.findChildren(QSlider):
            w.setStyleSheet(slider_s)

    # ══════════════════════════════════════════════════════
    #  滑入/滑出
    # ══════════════════════════════════════════════════════
    def slide_in(self, parent_rect: QRect):
        titlebar_h = 45
        top = parent_rect.top() + titlebar_h
        h = parent_rect.height() - titlebar_h
        w = 420
        target_x = parent_rect.right() - w

        self.setGeometry(parent_rect.right(), top, w, h)
        self.show()
        self.raise_()
        self.apply_theme()

        self._anim = QPropertyAnimation(self, b"pos")
        self._anim.setDuration(300)
        self._anim.setStartValue(QPoint(parent_rect.right(), top))
        self._anim.setEndValue(QPoint(target_x, top))
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.start()
        self._expanded = True

    def slide_out(self):
        if not self._expanded:
            self.hide()
            return
        pr = self.parent().rect()
        titlebar_h = 45
        top = titlebar_h
        self._anim = QPropertyAnimation(self, b"pos")
        self._anim.setDuration(220)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(QPoint(pr.right(), top))
        self._anim.setEasingCurve(QEasingCurve.InCubic)
        self._anim.finished.connect(self.hide)
        self._anim.start()
        self._expanded = False

    @property
    def is_expanded(self):
        return self._expanded

    def paintEvent(self, event):
        super().paintEvent(event)
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(t.neon_cyan)
        c.setAlpha(6)
        pen = QPen(c)
        pen.setWidth(1)
        p.setPen(pen)
        hs = 22
        for y in range(0, self.height(), int(hs * 1.5)):
            off = (y // int(hs * 1.5)) % 2 * hs * 0.75
            for x in range(-int(hs), self.width() + int(hs), int(hs * 1.5)):
                self._hex(p, x + off, 38 + y, hs)
        p.end()

    def _hex(self, p, cx, cy, s):
        path = QPainterPath()
        for i in range(6):
            a = math.pi / 3 * i - math.pi / 6
            x = cx + s * 0.6 * math.cos(a)
            y = cy + s * 0.6 * math.sin(a)
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)
