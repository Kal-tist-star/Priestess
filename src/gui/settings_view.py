"""设置界面 - 高级质感设计"""

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox,
    QCheckBox, QPushButton, QGroupBox, QLabel,
    QTabWidget, QScrollArea, QFrame, QMessageBox,
    QSizePolicy, QProgressBar
)
from PyQt5.QtCore import Qt, pyqtSignal, QThread
from PyQt5.QtGui import QFont, QColor
from PyQt5.QtWidgets import QGraphicsDropShadowEffect
import qasync

from .styles import (
    COLORS, FONTS, get_theme_colors, theme, mono_font, sans_font,
    get_neon_button_style, get_glass_input_style, get_gaming_checkbox_style,
    get_gaming_tab_style, get_scrollable_style, get_progress_bar_style,
    get_slider_style,
)


class SettingCard(QFrame):
    """设置卡片组件"""

    def __init__(self, title="", hint="", theme="dark"):
        super().__init__()
        self.theme = theme
        c = get_theme_colors(theme)
        self.setObjectName("settingCard")
        self.setStyleSheet(f"""
            QFrame#settingCard {{
                background: {c['bg_card']};
                border: 1px solid {c['border']};
                border-radius: 12px;
                padding: 16px 20px;
                margin: 4px 0;
            }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        if title:
            title_label = QLabel(title)
            title_label.setObjectName("settingLabel")
            title_label.setStyleSheet(f"""
                font-size: {FONTS()['sizes']['base']};
                font-weight: {FONTS()['weights']['semibold']};
                color: {c['text_primary']};
                background: transparent;
            """)
            layout.addWidget(title_label)

        if hint:
            hint_label = QLabel(hint)
            hint_label.setObjectName("settingHint")
            hint_label.setWordWrap(True)
            hint_label.setStyleSheet(f"""
                font-size: {FONTS()['sizes']['xs']};
                color: {c['text_hint']};
                background: transparent;
            """)
            layout.addWidget(hint_label)


class SettingsView(QWidget):
    """设置视图 - 高级设计"""

    settings_changed = pyqtSignal()

    def __init__(self, config_manager, api_client):
        super().__init__()
        self.config_manager = config_manager
        self.api_client = api_client
        self.theme = self.config_manager.config.theme if hasattr(self.config_manager.config, 'theme') else "dark"
        self.init_ui()
        self.load_settings()

    @property
    def _c(self):
        return get_theme_colors(self.theme)

    def init_ui(self):
        """初始化UI"""
        c = self._c
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 顶部标题
        header = QFrame()
        header.setObjectName("settingsHeader")
        header.setFixedHeight(48)
        header.setStyleSheet(f"""
            QFrame#settingsHeader {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 {c['header_bg']}, stop:1 {c['bg_secondary']});
                border-bottom: 1px solid {c['border']};
            }}
        """)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 0, 20, 0)

        title = QLabel("设置")
        title.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['h2']};
            font-weight: {FONTS()['weights']['bold']};
            color: {c['text_primary']};
            background: transparent;
        """)
        header_layout.addWidget(title)
        header_layout.addStretch()

        layout.addWidget(header)

        # Tab 设置
        self.tab = QTabWidget()
        self._style_tab(c)

        self.tab.addTab(self._create_scrollable(self._create_api_tab()), "API")
        self.tab.addTab(self._create_scrollable(self._create_voice_tab()), "语音")
        self.tab.addTab(self._create_scrollable(self._create_chat_tab()), "聊天")
        self.tab.addTab(self._create_scrollable(self._create_ui_tab()), "界面")
        self.tab.addTab(self._create_scrollable(self._create_advanced_tab()), "高级")

        layout.addWidget(self.tab, 1)

        # 底部操作栏
        footer = QFrame()
        footer.setObjectName("settingsFooter")
        footer.setFixedHeight(52)
        footer.setStyleSheet(f"""
            QFrame#settingsFooter {{
                background: {c['bg_secondary']};
                border-top: 1px solid {c['border']};
            }}
        """)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 12, 20, 12)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet(f"color: {c['text_hint']}; font-size: {FONTS()['sizes']['sm']}; background: transparent;")

        footer_layout.addWidget(self.status_label)
        footer_layout.addStretch()

        self.footer_btns = []
        for btn_text, handler, style in [
            ("测试连接", self.test_connection, get_neon_button_style("secondary")),
            ("恢复默认", self.reset_settings, get_neon_button_style("danger")),
            ("保存设置", self.save_settings, get_neon_button_style("primary"))
        ]:
            btn = QPushButton(btn_text)
            btn.clicked.connect(handler)
            btn.setStyleSheet(style)
            btn.setCursor(Qt.PointingHandCursor)
            self.footer_btns.append(btn)
            footer_layout.addWidget(btn)

        layout.addWidget(footer)

    def _style_tab(self, c):
        self.tab.tabBar().setExpanding(True)
        self.tab.tabBar().setUsesScrollButtons(False)
        self.tab.setStyleSheet(get_gaming_tab_style())

    def _create_scrollable(self, widget):
        """包裹widget到可滚动区域"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(get_scrollable_style())
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        widget.setParent(container)
        layout.addWidget(widget)
        scroll.setWidget(container)
        return scroll

    def _card(self, title, hint="", parent=None):
        """创建设置卡片容器"""
        c = self._c
        card = QFrame(parent)
        card.setObjectName("settingCard")
        card.setStyleSheet(f"""
            QFrame#settingCard {{
                background: {c['bg_card']};
                border: 1px solid {c['border']};
                border-radius: 10px;
                padding: 16px;
                margin: 3px 0;
            }}
        """)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        if title:
            tl = QLabel(title)
            tl.setStyleSheet(f"""
                font-size: {FONTS()['sizes']['md']};
                font-weight: {FONTS()['weights']['bold']};
                color: {c['text_primary']};
                background: transparent;
            """)
            layout.addWidget(tl)
        if hint:
            hl = QLabel(hint)
            hl.setWordWrap(True)
            hl.setStyleSheet(f"""
                font-size: {FONTS()['sizes']['xs']};
                color: {c['text_hint']};
                background: transparent;
                margin-top: -12px;
            """)
            layout.addWidget(hl)
        return card, layout

    def _input_style(self):
        return get_glass_input_style()

    def _checkbox_style(self):
        return get_gaming_checkbox_style()

    def _row(self, label, widget, hint=""):
        """创建一行设置"""
        c = self._c
        row = QHBoxLayout()
        row.setSpacing(10)
        lbl = QLabel(label)
        lbl.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['sm']};
            color: {c['text_secondary']};
            background: transparent;
            min-width: 70px;
        """)
        row.addWidget(lbl)
        row.addWidget(widget, 1)
        if hint:
            hl = QLabel(hint)
            hl.setStyleSheet(f"font-size: {FONTS()['sizes']['xs']}; color: {c['text_hint']}; background: transparent;")
            row.addWidget(hl)
        return row

    def _create_tab_widget(self):
        """创建标签页容器"""
        tab = QWidget()
        tab.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(6)
        return tab, layout

    def _create_api_tab(self):
        """API设置选项卡"""
        tab, layout = self._create_tab_widget()
        input_style = self._input_style()

        # Claude
        card, cl = self._card("Claude API", "用于Claude Sonnet/Opus模型")
        self.claude_key_input = QLineEdit()
        self.claude_key_input.setEchoMode(QLineEdit.Password)
        self.claude_key_input.setPlaceholderText("sk-ant-...")
        self.claude_key_input.setStyleSheet(input_style)
        cl.addLayout(self._row("API密钥", self.claude_key_input))

        self.claude_model_combo = QComboBox()
        self.claude_model_combo.addItems(["claude-sonnet-4-20250514", "claude-3-5-sonnet-20241022", "claude-3-opus-20240229", "claude-3-haiku-20240307"])
        self.claude_model_combo.setStyleSheet(input_style)
        cl.addLayout(self._row("模型", self.claude_model_combo))
        layout.addWidget(card)

        # OpenAI
        card, ol = self._card("OpenAI API", "用于GPT-4o/GPT-4模型")
        self.openai_key_input = QLineEdit()
        self.openai_key_input.setEchoMode(QLineEdit.Password)
        self.openai_key_input.setPlaceholderText("sk-...")
        self.openai_key_input.setStyleSheet(input_style)
        ol.addLayout(self._row("API密钥", self.openai_key_input))

        self.openai_model_combo = QComboBox()
        self.openai_model_combo.addItems(["gpt-4o", "gpt-4-turbo", "gpt-4", "gpt-3.5-turbo"])
        self.openai_model_combo.setStyleSheet(input_style)
        ol.addLayout(self._row("模型", self.openai_model_combo))
        layout.addWidget(card)

        # DeepSeek
        card, dl = self._card("DeepSeek API", "免费替代方案，兼容OpenAI格式")
        self.deepseek_key_input = QLineEdit()
        self.deepseek_key_input.setEchoMode(QLineEdit.Password)
        self.deepseek_key_input.setPlaceholderText("sk-...")
        self.deepseek_key_input.setStyleSheet(input_style)
        dl.addLayout(self._row("API密钥", self.deepseek_key_input))

        self.deepseek_model_combo = QComboBox()
        self.deepseek_model_combo.addItems(["deepseek-v4-pro", "deepseek-v4-flash"])
        self.deepseek_model_combo.setStyleSheet(input_style)
        dl.addLayout(self._row("模型", self.deepseek_model_combo))
        layout.addWidget(card)

        # 默认
        card, pl = self._card("默认提供商")
        self.default_provider_combo = QComboBox()
        self.default_provider_combo.addItems(["Claude", "OpenAI", "DeepSeek"])
        self.default_provider_combo.setStyleSheet(input_style)
        pl.addLayout(self._row("默认使用", self.default_provider_combo))
        layout.addWidget(card)

        layout.addStretch()
        return tab

    def _create_chat_tab(self):
        """聊天设置选项卡"""
        tab, layout = self._create_tab_widget()
        input_style = self._input_style()
        cb_style = self._checkbox_style()

        # 基本
        card, bl = self._card("基本设置")
        self.default_persona_combo = QComboBox()
        self.default_persona_combo.setStyleSheet(input_style)
        bl.addLayout(self._row("默认人设", self.default_persona_combo))
        layout.addWidget(card)

        # 显示
        card, dl = self._card("显示选项")

        self.show_timestamps_check = QCheckBox("显示时间戳")
        self.show_timestamps_check.setStyleSheet(cb_style)
        dl.addWidget(self.show_timestamps_check)

        self.typing_effect_check = QCheckBox("打字机效果")
        self.typing_effect_check.setStyleSheet(cb_style)
        dl.addWidget(self.typing_effect_check)

        self.auto_scroll_check = QCheckBox("自动滚动到底部")
        self.auto_scroll_check.setStyleSheet(cb_style)
        dl.addWidget(self.auto_scroll_check)
        layout.addWidget(card)

        # 游戏模式
        card, gl = self._card("游戏模式", "游戏模式下回复更简洁")
        self.game_mode_check = QCheckBox("启用游戏模式")
        self.game_mode_check.setStyleSheet(cb_style)
        gl.addWidget(self.game_mode_check)

        self.game_hotkey_input = QLineEdit()
        self.game_hotkey_input.setPlaceholderText("例如: Ctrl+G")
        self.game_hotkey_input.setStyleSheet(input_style)
        gl.addLayout(self._row("切换热键", self.game_hotkey_input))
        layout.addWidget(card)

        layout.addStretch()
        return tab

    def _create_ui_tab(self):
        """界面设置选项卡"""
        tab, layout = self._create_tab_widget()
        input_style = self._input_style()

        # 主题
        card, tl = self._card("主题")
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["深色", "浅色"])
        self.theme_combo.setStyleSheet(input_style)
        tl.addLayout(self._row("界面主题", self.theme_combo))

        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(10, 24)
        self.font_size_spin.setSuffix(" px")
        self.font_size_spin.setStyleSheet(input_style)
        tl.addLayout(self._row("字体大小", self.font_size_spin))

        self.language_combo = QComboBox()
        self.language_combo.addItems(["简体中文", "English"])
        self.language_combo.setStyleSheet(input_style)
        tl.addLayout(self._row("语言", self.language_combo))
        layout.addWidget(card)

        # 窗口
        card, wl = self._card("窗口")
        self.window_width_spin = QSpinBox()
        self.window_width_spin.setRange(800, 2560)
        self.window_width_spin.setSuffix(" px")
        self.window_width_spin.setStyleSheet(input_style)
        wl.addLayout(self._row("宽度", self.window_width_spin))

        self.window_height_spin = QSpinBox()
        self.window_height_spin.setRange(600, 1440)
        self.window_height_spin.setSuffix(" px")
        self.window_height_spin.setStyleSheet(input_style)
        wl.addLayout(self._row("高度", self.window_height_spin))
        layout.addWidget(card)

        layout.addStretch()
        return tab

    def _create_voice_tab(self):
        """语音设置选项卡"""
        tab, layout = self._create_tab_widget()
        input_style = self._input_style()
        cb_style = self._checkbox_style()
        c = self._c

        # 全局开关
        card, gl = self._card("语音合成", "使用 edge-tts 在线语音引擎（需联网，免费高音质）")
        self.tts_enabled_check = QCheckBox("启用语音合成")
        self.tts_enabled_check.setStyleSheet(cb_style)
        gl.addWidget(self.tts_enabled_check)

        self.auto_speak_check = QCheckBox("自动朗读 AI 回复")
        self.auto_speak_check.setStyleSheet(cb_style)
        gl.addWidget(self.auto_speak_check)
        layout.addWidget(card)

        # 当前人设语音参数调节
        card, vl = self._card("当前人设语音参数", "调整当前人设的 edge-tts 语音参数")
        c = self._c

        # 语音角色
        self.voice_combo = QComboBox()
        self.voice_combo.addItems([
            "zh-CN-XiaoxiaoNeural (温暖亲切 ⭐推荐)",
            "zh-CN-XiaoyiNeural   (活泼明快)",
        ])
        self.voice_combo.setStyleSheet(input_style)
        vl.addLayout(self._row("语音角色", self.voice_combo,
                               "当前可用中文女声（共2种）"))

        # 语速
        rate_row = QHBoxLayout()
        rate_row.setSpacing(10)
        rate_label = QLabel("语速")
        rate_label.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['sm']};
            color: {c['text_secondary']};
            background: transparent;
            min-width: 70px;
        """)
        self.rate_slider = QSpinBox()
        self.rate_slider.setRange(-50, 50)
        self.rate_slider.setValue(0)
        self.rate_slider.setSuffix("%")
        self.rate_slider.setStyleSheet(input_style)
        self.rate_slider.setFixedWidth(100)
        rate_row.addWidget(rate_label)
        rate_row.addWidget(self.rate_slider)
        rate_row.addStretch()
        rate_note = QLabel("建议 ±10% 以内，过大变机械")
        rate_note.setStyleSheet(f"font-size: {FONTS()['sizes']['xs']}; color: {c['text_hint']}; background: transparent;")
        rate_row.addWidget(rate_note)
        vl.addLayout(rate_row)

        # 音调（保持但禁用，说明原因）
        pitch_row = QHBoxLayout()
        pitch_row.setSpacing(10)
        pitch_label = QLabel("音调")
        pitch_label.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['sm']};
            color: {c['text_hint']};
            background: transparent;
            min-width: 70px;
        """)
        pitch_info = QLabel("edge-tts 不支持音调调节 ⚠️ 音调变调会导致声音机械")
        pitch_info.setStyleSheet(f"font-size: {FONTS()['sizes']['xs']}; color: {c['text_hint']}; background: transparent;")
        pitch_row.addWidget(pitch_label)
        pitch_row.addWidget(pitch_info)
        pitch_row.addStretch()
        vl.addLayout(pitch_row)

        layout.addWidget(card)

        # 各人设预设参考
        card, pl = self._card("人设语音预设", "各角色当前使用的边缘语音参数")
        preset_info = QLabel(
            "• 普瑞赛斯 — Xiaoxiao · 语速-5% · 沉静悲悯型守护者\n"
            "• 凯尔希   — Xiaoxiao · 语速+0% · 冷静权威型医者\n"
            "• 银狼     — Xiaoyi   · 语速+10% · 慵懒俏皮型黑客\n"
            "• 流萤     — Xiaoxiao · 语速+5% · 温柔治愈型艺术家"
        )
        preset_info.setWordWrap(True)
        preset_info.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['sm']};
            color: {c['text_secondary']};
            background: transparent;
            padding: 8px 0;
            line-height: 1.8;
        """)
        pl.addWidget(preset_info)
        layout.addWidget(card)

        # GPT-SoVITS 高音质语音克隆
        card, gcl = self._card("GPT-SoVITS 语音克隆", "基于 GPT-SoVITS v2 的角色原声克隆，支持情绪和语气（GPU 加速，需约 5GB 磁盘）")
        self.gpt_sovits_check = QCheckBox("启用 GPT-SoVITS 语音克隆（需 GPU，效果最佳）")
        self.gpt_sovits_check.setStyleSheet(cb_style)
        gcl.addWidget(self.gpt_sovits_check)

        gpt_status = QLabel(
            "模型状态：首次启用会自动下载预训练模型（约 2GB）\n"
            "使用方法：将角色语音样本放入 data/reference_audio/ 目录\n"
            "  每个角色单独一个子目录，含 voice.wav + transcript.txt\n"
            "  详见目录中的 README.txt 说明"
        )
        gpt_status.setWordWrap(True)
        gpt_status.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['xs']};
            color: {c['text_hint']};
            background: transparent;
            padding: 4px 0;
        """)
        gcl.addWidget(gpt_status)

        gpt_download_btn = QPushButton("下载 GPT-SoVITS 模型")
        gpt_download_btn.setStyleSheet(f"""
            QPushButton {{
                background: {COLORS['violet']};
                color: white;
                border: none;
                border-radius: 8px;
                padding: 8px 16px;
                font-size: {FONTS()['sizes']['sm']};
                max-width: 200px;
            }}
            QPushButton:hover {{ opacity: 0.9; }}
        """)
        gpt_download_btn.clicked.connect(self._download_gpt_sovits_model)
        gcl.addWidget(gpt_download_btn)

        # 下载进度条
        self.gpt_progress_bar = QProgressBar()
        self.gpt_progress_bar.setRange(0, 100)
        self.gpt_progress_bar.setValue(0)
        self.gpt_progress_bar.setVisible(False)
        self.gpt_progress_bar.setFixedHeight(6)
        self.gpt_progress_bar.setTextVisible(False)
        self.gpt_progress_bar.setStyleSheet(f"""
            QProgressBar {{
                background: {c['bg_input']};
                border: none;
                border-radius: 3px;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {COLORS['violet']}, stop:1 {COLORS['violet_glow']});
                border-radius: 3px;
            }}
        """)
        gcl.addWidget(self.gpt_progress_bar)

        # 下载状态文本
        self.gpt_download_label = QLabel("")
        self.gpt_download_label.setVisible(False)
        self.gpt_download_label.setWordWrap(True)
        self.gpt_download_label.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['xs']};
            color: {c['text_hint']};
            background: transparent;
        """)
        gcl.addWidget(self.gpt_download_label)
        layout.addWidget(card)

        layout.addStretch()
        return tab

    def _create_advanced_tab(self):
        """高级设置选项卡"""
        tab, layout = self._create_tab_widget()
        input_style = self._input_style()
        cb_style = self._checkbox_style()

        # 网络
        card, nl = self._card("网络")
        self.max_retries_spin = QSpinBox()
        self.max_retries_spin.setRange(1, 10)
        self.max_retries_spin.setStyleSheet(input_style)
        nl.addLayout(self._row("最大重试", self.max_retries_spin))

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(10, 120)
        self.timeout_spin.setSuffix(" 秒")
        self.timeout_spin.setStyleSheet(input_style)
        nl.addLayout(self._row("请求超时", self.timeout_spin))
        layout.addWidget(card)

        # 日志
        card, ll = self._card("日志")
        self.log_level_combo = QComboBox()
        self.log_level_combo.addItems(["INFO", "DEBUG", "WARNING", "ERROR"])
        self.log_level_combo.setStyleSheet(input_style)
        ll.addLayout(self._row("日志级别", self.log_level_combo))

        self.analytics_check = QCheckBox("发送匿名使用统计")
        self.analytics_check.setStyleSheet(cb_style)
        ll.addWidget(self.analytics_check)
        layout.addWidget(card)

        # 缓存
        card, cl = self._card("缓存")
        c = self._c
        cache_info = QLabel("缓存用于减少API调用次数，提升响应速度")
        cache_info.setWordWrap(True)
        cache_info.setStyleSheet(f"font-size: {FONTS()['sizes']['sm']}; color: {c['text_hint']}; background: transparent;")
        cl.addWidget(cache_info)
        clear_btn = QPushButton("清除缓存")
        clear_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                color: {COLORS['error']};
                border: 1px solid {COLORS['error']};
                border-radius: 8px;
                padding: 8px 16px;
                font-size: {FONTS()['sizes']['sm']};
                max-width: 120px;
            }}
            QPushButton:hover {{ background: #FFF0F0; }}
        """)
        clear_btn.clicked.connect(self.clear_cache)
        cl.addWidget(clear_btn)
        layout.addWidget(card)

        layout.addStretch()
        return tab

    def apply_theme(self, theme_name):
        """切换主题"""
        self.theme = theme_name
        c = self._c

        # 重新设置标签页样式
        self._style_tab(c)

        # 重新设置 header
        header = self.findChild(QFrame, "settingsHeader")
        if header:
            header.setStyleSheet(f"""
                QFrame#settingsHeader {{
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                        stop:0 {c['header_bg']}, stop:1 {c['bg_secondary']});
                    border-bottom: 1px solid {c['border']};
                }}
            """)

        # 重新设置 footer
        footer = self.findChild(QFrame, "settingsFooter")
        if footer:
            footer.setStyleSheet(f"""
                QFrame#settingsFooter {{
                    background: {c['bg_secondary']};
                    border-top: 1px solid {c['border']};
                }}
            """)

        # 状态标签
        if self.status_label:
            self.status_label.setStyleSheet(f"color: {c['text_hint']}; font-size: {FONTS()['sizes']['sm']}; background: transparent;")

        # 底部按钮 (恢复默认按钮使用主题色)
        if len(self.footer_btns) >= 3:
            self.footer_btns[1].setStyleSheet(f"""
                background: transparent;
                color: {c['text_secondary']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 8px 20px;
                font-size: {FONTS()['sizes']['sm']};
            """)

        # 重新设置所有输入控件样式
        input_style = self._input_style()
        for le in self.findChildren(QLineEdit):
            le.setStyleSheet(input_style)
        for cb in self.findChildren(QComboBox):
            cb.setStyleSheet(input_style)
        for sb in self.findChildren(QSpinBox):
            sb.setStyleSheet(input_style)

        # 重新设置所有复选框样式
        cb_style = self._checkbox_style()
        for chk in self.findChildren(QCheckBox):
            chk.setStyleSheet(cb_style)

        # 重设所有 settingCard 样式
        for card in self.findChildren(QFrame, "settingCard"):
            card.setStyleSheet(f"""
                QFrame#settingCard {{
                    background: {c['bg_card']};
                    border: 1px solid {c['border']};
                    border-radius: 12px;
                    padding: 20px;
                    margin: 6px 0;
                }}
            """)

        # 重设 scroll areas
        for sa in self.findChildren(QScrollArea):
            sa.setStyleSheet(f"""
                QScrollArea {{
                    border: none;
                    background: {c['bg_primary']};
                }}
                QScrollArea > QWidget > QWidget {{
                    background: transparent;
                }}
                QScrollArea > QWidget {{
                    background: transparent;
                }}
                QScrollBar:vertical {{
                    background: transparent;
                    width: 6px;
                    margin: 0;
                }}
                QScrollBar::handle:vertical {{
                    background: {c['border']};
                    border-radius: 3px;
                    min-height: 30px;
                }}
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                    height: 0;
                }}
            """)

    def load_settings(self):
        """加载设置"""
        config = self.config_manager.config

        self.claude_key_input.setText(self.config_manager.get_api_key("claude"))
        self.claude_model_combo.setCurrentText(config.claude_model)

        self.openai_key_input.setText(self.config_manager.get_api_key("openai"))
        self.openai_model_combo.setCurrentText(config.openai_model)

        self.deepseek_key_input.setText(self.config_manager.get_api_key("deepseek"))
        self.deepseek_model_combo.setCurrentText(config.deepseek_model)

        provider_map = {"claude": "Claude", "openai": "OpenAI", "deepseek": "DeepSeek"}
        self.default_provider_combo.setCurrentText(provider_map.get(config.default_provider, "Claude"))

        from ..models.persona import PersonaManager
        pm = PersonaManager()
        self.default_persona_combo.clear()
        self.default_persona_combo.addItems(pm.get_persona_names())
        self.default_persona_combo.setCurrentText(config.default_persona)

        self.game_mode_check.setChecked(config.game_mode_enabled)
        self.game_hotkey_input.setText(config.game_mode_hotkey)
        self.show_timestamps_check.setChecked(config.show_timestamps)
        self.typing_effect_check.setChecked(config.typing_effect)
        self.auto_scroll_check.setChecked(config.auto_scroll)
        self.theme_combo.setCurrentText("浅色" if config.theme == "light" else "深色")
        self.font_size_spin.setValue(config.font_size)
        self.language_combo.setCurrentText("简体中文" if config.language == "zh-CN" else "English")
        self.window_width_spin.setValue(config.window_width)
        self.window_height_spin.setValue(config.window_height)
        self.max_retries_spin.setValue(config.max_retries)
        self.timeout_spin.setValue(config.request_timeout)
        self.log_level_combo.setCurrentText(config.log_level)
        self.analytics_check.setChecked(config.enable_analytics)

        # 语音设置
        self.tts_enabled_check.setChecked(config.tts_enabled)
        self.auto_speak_check.setChecked(config.auto_speak)
        self.gpt_sovits_check.setChecked(config.gpt_sovits_enabled)

        # 加载当前人设语音参数
        self._load_current_voice_params()

    def _save_voice_params_to_persona(self):
        """将UI中的语音参数保存到当前人设"""
        from ..models.persona import PersonaManager, Persona
        pm = PersonaManager()
        persona_name = self.config_manager.config.default_persona
        persona = pm.get_persona(persona_name)
        if not persona:
            return

        # 从下拉框提取 voice_name
        voice_text = self.voice_combo.currentText()
        voice_name = voice_text.split(" ")[0] if voice_text else persona.voice_name

        # 解析 rate（pitch 固定为 +0Hz，变调使声音机械）
        rate_val = self.rate_slider.value()
        rate_str = f"{rate_val:+d}%" if rate_val != 0 else "+0%"

        # 更新人设语音参数
        updated = Persona(
            name=persona.name,
            description=persona.description,
            system_prompt=persona.system_prompt,
            temperature=persona.temperature,
            max_tokens=persona.max_tokens,
            game_mode_max_tokens=persona.game_mode_max_tokens,
            call_mode_max_tokens=persona.call_mode_max_tokens,
            tags=persona.tags,
            created_at=persona.created_at,
            is_default=persona.is_default,
            voice_name=voice_name,
            voice_rate=rate_str,
            voice_pitch="+0Hz",
        )
        pm.update_persona(persona_name, updated)

    def _load_current_voice_params(self):
        """加载当前人设的语音参数到UI控件"""
        from ..models.persona import PersonaManager
        pm = PersonaManager()
        persona_name = self.config_manager.config.default_persona
        persona = pm.get_persona(persona_name)

        if persona:
            # 设置语音角色下拉
            voice_key = persona.voice_name
            for i in range(self.voice_combo.count()):
                if self.voice_combo.itemText(i).startswith(voice_key):
                    self.voice_combo.setCurrentIndex(i)
                    break

            # 解析 rate（只使用数值部分）
            rate_str = persona.voice_rate.replace("%", "").replace("+", "")
            try:
                self.rate_slider.setValue(int(rate_str))
            except ValueError:
                self.rate_slider.setValue(0)

    def save_settings(self):
        """保存设置"""
        try:
            self.config_manager.set_api_key("claude", self.claude_key_input.text())
            self.config_manager.set_api_key("openai", self.openai_key_input.text())
            self.config_manager.set_api_key("deepseek", self.deepseek_key_input.text())

            self.config_manager.set("api.claude_model", self.claude_model_combo.currentText())
            self.config_manager.set("api.openai_model", self.openai_model_combo.currentText())
            self.config_manager.set("api.deepseek_model", self.deepseek_model_combo.currentText())

            pm = {"Claude": "claude", "OpenAI": "openai", "DeepSeek": "deepseek"}
            self.config_manager.set("api.default_provider", pm.get(self.default_provider_combo.currentText(), "claude"))

            self.config_manager.set("chat.default_persona", self.default_persona_combo.currentText())
            self.config_manager.set("chat.game_mode_enabled", self.game_mode_check.isChecked())
            self.config_manager.set("chat.game_mode_hotkey", self.game_hotkey_input.text())
            self.config_manager.set("chat.show_timestamps", self.show_timestamps_check.isChecked())
            self.config_manager.set("chat.typing_effect", self.typing_effect_check.isChecked())
            self.config_manager.set("chat.auto_scroll", self.auto_scroll_check.isChecked())

            theme = "light" if self.theme_combo.currentText() == "浅色" else "dark"
            self.config_manager.set("ui.theme", theme)
            self.config_manager.set("ui.font_size", self.font_size_spin.value())
            lang = "zh-CN" if self.language_combo.currentText() == "简体中文" else "en-US"
            self.config_manager.set("ui.language", lang)
            self.config_manager.set("ui.window_width", self.window_width_spin.value())
            self.config_manager.set("ui.window_height", self.window_height_spin.value())

            self.config_manager.set("advanced.max_retries", self.max_retries_spin.value())
            self.config_manager.set("advanced.request_timeout", self.timeout_spin.value())
            self.config_manager.set("advanced.log_level", self.log_level_combo.currentText())
            self.config_manager.set("advanced.enable_analytics", self.analytics_check.isChecked())

            # 语音设置
            self.config_manager.set("voice.tts_enabled", self.tts_enabled_check.isChecked())
            self.config_manager.set("voice.auto_speak", self.auto_speak_check.isChecked())
            self.config_manager.set("voice.gpt_sovits_enabled", self.gpt_sovits_check.isChecked())

            # 保存语音参数到当前人设
            self._save_voice_params_to_persona()

            self.api_client.update_api_keys(
                self.claude_key_input.text(),
                self.openai_key_input.text(),
                self.deepseek_key_input.text()
            )
            self.config_manager.save_config()
            self.status_label.setText("✅ 设置已保存")
            self.settings_changed.emit()
        except Exception as e:
            self.status_label.setText(f"❌ 保存失败: {str(e)}")

    def reset_settings(self):
        """恢复默认设置"""
        reply = QMessageBox.question(self, "确认", "确定恢复默认设置？",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            from ..models.config import AppConfig
            self.config_manager.config = AppConfig()
            self.config_manager.save_config()
            self.load_settings()
            self.api_client.update_api_keys("", "", "")
            self.status_label.setText("✅ 已恢复默认设置")
            self.settings_changed.emit()

    @qasync.asyncSlot()
    async def test_connection(self):
        """测试API连接"""
        from ..core.api_client import APIProvider
        provider_map = {"Claude": APIProvider.CLAUDE, "OpenAI": APIProvider.OPENAI, "DeepSeek": APIProvider.DEEPSEEK}
        provider = provider_map.get(self.default_provider_combo.currentText(), APIProvider.CLAUDE)

        self.status_label.setText("⏳ 测试中...")
        try:
            success = await self.api_client.test_connection(provider)
            self.status_label.setText("✅ 连接成功" if success else "❌ 连接失败")
        except Exception as e:
            self.status_label.setText(f"❌ 错误: {str(e)}")

    def _download_gpt_sovits_model(self):
        """后台下载 GPT-SoVITS 预训练模型（使用 QThread）"""
        # 防止重复点击
        if hasattr(self, '_dl_thread') and self._dl_thread and self._dl_thread.isRunning():
            return

        self.gpt_progress_bar.setVisible(True)
        self.gpt_download_label.setVisible(True)
        self.gpt_progress_bar.setValue(0)
        self.gpt_download_label.setText("连接下载服务器…")
        self.gpt_progress_bar.setRange(0, 0)

        from ..services.gpt_sovits_service import GPTSoVITS_Service
        self._gpt_svc = GPTSoVITS_Service()

        # 将服务对象移到工作线程，信号自动跨线程投递（QueuedConnection）
        self._dl_thread = QThread(self)
        self._gpt_svc.moveToThread(self._dl_thread)

        # 连接信号（工作线程 → 主线程）
        self._gpt_svc.download_progress.connect(self._on_gpt_download_progress)
        self._gpt_svc.download_status_msg.connect(self._on_gpt_download_status)
        self._gpt_svc.error_occurred.connect(self._on_gpt_download_error)
        self._gpt_svc.download_finished.connect(self._on_download_finished)

        # 线程启动时执行下载
        self._dl_thread.started.connect(self._gpt_svc.download_models)
        self._dl_thread.start()

    def _on_download_finished(self, success: bool):
        """下载完成/失败回调（在主线程执行）"""
        if hasattr(self, '_dl_thread') and self._dl_thread:
            self._dl_thread.quit()
            self._dl_thread.wait(2000)

    def _on_gpt_download_progress(self, current, total):
        """更新进度条"""
        if total > 0:
            self.gpt_progress_bar.setRange(0, 100)
            self.gpt_progress_bar.setValue(current)
        else:
            # total=0 表示不确定进度（marquee 模式）
            self.gpt_progress_bar.setRange(0, 0)

    def _on_gpt_download_status(self, msg):
        """更新下载状态文字"""
        self.gpt_download_label.setText(msg)

    def _on_gpt_download_error(self, msg):
        """下载出错时也显示"""
        self.gpt_download_label.setText(f"⚠️ {msg}")

    def clear_cache(self):
        """清除缓存"""
        QMessageBox.information(self, "提示", "缓存清除功能开发中")
