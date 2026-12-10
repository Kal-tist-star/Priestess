"""浮动设置面板 — 左侧导航 + 右侧页面栈

排版口径（P7 起）：
- **卡片在分组层，不在行上**：每页一张 `#GlassCard` 装该页全部表单行；行容器是
  纯几何件（零 objectName、零样式表）。旧写法每行一张卡 + 内联 `padding: 8px`，
  既让标签看着像输入框，又用裸声明把整行子树的契约 padding 夺走了。
- 提示文字（`GlassSettingHint`）走**契约下发**（旧写法是 `apply_theme()` 逐只挂内联表，
  2026-09-17 #8 前半收口）。
"""

import math
import os
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QListWidgetItem, QStackedWidget, QFrame,
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QCheckBox, QSlider,
    QSizePolicy, QScrollArea, QMessageBox,
)
from PyQt6.QtCore import Qt, pyqtSignal, QPropertyAnimation, QEasingCurve, QPoint, QRect
from PyQt6.QtGui import QColor, QPainter, QPen, QPainterPath

from .styles import px_family_font, resolved_tokens


# ── 滑入/滑出时长 ──────────────────────────────────────────────
# spec §3.5 的「位置滑入 ≤250ms」是**硬约束**(同 glass_drawer 的 SLIDE_IN_MS)。
# 滑出是离场、不在那条之内, 但两个数收在同一处, 免得散在函数体里各改各的。
SLIDE_IN_MS = 250
SLIDE_OUT_MS = 220


class SettingsPanel(QWidget):
    """浮动设置面板 — 左侧导航 + 右侧页面"""

    close_requested = pyqtSignal()
    theme_changed = pyqtSignal(str)
    config_changed = pyqtSignal(str, object)  # (key_path, value)
    voice_preview_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._expanded = False
        self._anim = None
        self._config_manager = None
        self._build_ui()
        self._connect_signals()
        self.apply_theme()
        self.hide()
        from .glass_decor import apply_glass
        apply_glass(self)

    def _build_ui(self):
        self.setObjectName("settingsPanel")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 左侧导航 ──
        self._nav = QListWidget()
        self._nav.setFixedWidth(80)
        self._nav.setObjectName("GlassNav")
        for label in ["模型", "角色", "语音", "外观", "云端", "权限"]:
            self._nav.addItem(QListWidgetItem(label))
        self._nav.setCurrentRow(0)
        self._nav.currentRowChanged.connect(self._switch_page)
        root.addWidget(self._nav)

        # ── 右侧：标题栏 + 页面栈 ──
        right = QWidget()
        right.setObjectName("GlassSurface")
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
        title.setFont(px_family_font("mono"))
        title.setObjectName("GlassSectionTitle")
        hlay.addWidget(title)
        hlay.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(28, 28)
        close_btn.setFont(px_family_font("mono"))
        # v3: 认领 ghost 键(#GlassIconBtn) —— 它零 padding。原先认领
        # #GlassSecondaryBtn(padding 7px 16px)，26px 宽的键减去 32px 内容区，
        # ✕ 被挤成一个空方块（截图里右上是块灰）。
        close_btn.setObjectName("GlassIconBtn")
        # 曾经这里有 `setStyleSheet("padding: 0;")`, 为了压掉契约的 `7px 16px`
        # (26px 宽的键减去 32px 内容区就没了)。P7 实测: 这条**是 no-op** ——
        # padding 之和超出控件尺寸时 Qt 直接忽略整条, 与显式写 0 逐像素相同
        # (26×26 与 100×60 上 ✕ 的墨迹都是 24px/8×7)。删掉, 零观感变化。
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_requested.emit)
        hlay.addWidget(close_btn)
        right_lay.addWidget(header)

        # 分隔线
        div = QFrame()
        div.setFixedHeight(2)
        div.setObjectName("GlassSurface")
        right_lay.addWidget(div)

        # 页面栈
        self._stack = QStackedWidget()
        self._stack.setObjectName("panelStack")
        self._stack.addWidget(self._scrolled(self._make_model_page()))
        self._stack.addWidget(self._scrolled(self._make_persona_page()))
        self._stack.addWidget(self._scrolled(self._make_voice_page()))
        self._stack.addWidget(self._scrolled(self._make_appearance_page()))
        self._stack.addWidget(self._scrolled(self._make_cloud_page()))
        # 追加在**末尾**（index 5）：main_window.py 有一处硬编码
        # `switch_to_page(3)` 指外观页，插在它前面会把那处指歪。
        self._stack.addWidget(self._scrolled(self._make_permissions_page()))
        right_lay.addWidget(self._stack, 1)

        root.addWidget(right, 1)

    def _scrolled(self, page: QWidget) -> QScrollArea:
        """给每一页套一个滚动区。

        v3 之前这些页面直接塞进 QStackedWidget —— 云端页内容自然高 1583、
        最小高 1685，而栈只有 665 高。QVBoxLayout 不会让内容溢出，它把
        **每个子控件压到 sizeHint 以下**：34 个控件全被压成 5~11px，
        标签半行、输入框只剩一道缝（现场截图：API Key 上下都被切）。
        滚动区是唯一正解 —— 内容保持自己的高度，视口负责滚。
        """
        sa = QScrollArea()
        sa.setObjectName("GlassScroll")
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sa.setWidget(page)
        # QScrollArea.setWidget 会顺带打开 autoFillBackground（见 CLAUDE.md
        # 的 Qt 坑清单）—— 不开就是一层系统灰底盖住契约底色。
        sa.viewport().setAutoFillBackground(False)
        page.setAutoFillBackground(False)
        return sa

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

        # 模型名 / 端点：留空即清空配置值，加载时由 config.py 的默认值兜底
        for _w, _key in (
            (self._claude_model, "api.claude_model"),
            (self._openai_model, "api.openai_model"),
            (self._deepseek_model, "api.deepseek_model"),
            (self._deepseek_vision_model, "api.deepseek_vision_model"),
            (self._claude_base_url, "api.claude_base_url"),
            (self._openai_base_url, "api.openai_base_url"),
            (self._deepseek_base_url, "api.deepseek_base_url"),
        ):
            _w.editingFinished.connect(
                lambda key=_key, w=_w: self._save_setting(key, w.text().strip()))

        # 思考模式 / 强度（P2-5）：下拉框存的是配置里的字面值，不是显示文案
        self._thinking_mode.currentIndexChanged.connect(
            lambda i: self._save_setting(
                "api.thinking_mode", {0: "auto", 1: "enabled", 2: "disabled"}[i]))
        self._thinking_effort.currentIndexChanged.connect(
            lambda i: self._save_setting(
                "api.thinking_effort", {0: "auto", 1: "low", 2: "high", 3: "max"}[i]))
        self._tts_check.toggled.connect(
            lambda v: self._save_setting("voice.tts_enabled", v))
        self._auto_speak_check.toggled.connect(
            lambda v: self._save_setting("voice.auto_speak", v))
        self._gptsovits_check.toggled.connect(
            lambda v: self._save_setting("voice.gpt_sovits_enabled", v))
        self._font_spin.valueChanged.connect(self._on_font_size_changed)
        self._perm_computer.toggled.connect(self._on_computer_permission_toggled)

    def _on_computer_permission_toggled(self, enabled: bool):
        """设置页总开关：写 settings.tools 并立即应用（不用重启）。"""
        if self._config_manager is None:
            return
        from ..services import permissions
        if enabled:
            perm = permissions.grant_computer_access(
                self._config_manager, reason="设置页授权：允许她操作这台电脑")
        else:
            perm = permissions.revoke_computer_access(self._config_manager)
        self.config_changed.emit("tools", perm.groups)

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

        # 模型名 / 端点（P2-1 / P2-2）：直接显示配置里的当前值
        for _w, _val in (
            (self._claude_model, cfg.claude_model),
            (self._openai_model, cfg.openai_model),
            (self._deepseek_model, cfg.deepseek_model),
            (self._deepseek_vision_model, cfg.deepseek_vision_model),
            (self._claude_base_url, cfg.claude_base_url),
            (self._openai_base_url, cfg.openai_base_url),
            (self._deepseek_base_url, cfg.deepseek_base_url),
        ):
            _w.blockSignals(True)
            _w.setText(_val or "")
            _w.blockSignals(False)

        # 思考模式 / 强度（P2-5）：配置值 → 下拉下标
        mode_idx = {"auto": 0, "enabled": 1, "disabled": 2}.get(
            (cfg.thinking_mode or "auto").lower(), 0)
        self._thinking_mode.blockSignals(True)
        self._thinking_mode.setCurrentIndex(mode_idx)
        self._thinking_mode.blockSignals(False)

        effort = (cfg.thinking_effort or "auto").lower()
        effort_idx = {"low": 1, "high": 2, "max": 3}.get(effort, 0)
        self._thinking_effort.blockSignals(True)
        self._thinking_effort.setCurrentIndex(effort_idx)
        self._thinking_effort.blockSignals(False)

        self._tts_check.blockSignals(True)
        self._tts_check.setChecked(cfg.tts_enabled)
        self._tts_check.blockSignals(False)

        # 桌宠开关：走 config_manager 而不是 cfg 的属性 —— 这个字段是后加的，
        # 老 settings.json 里没有它，取值口径要与 MainWindow 启动时那一处一致
        # （都是 `get(..., True)`），否则这里显示"未勾"、启动却照样冒出来。
        if hasattr(self, "_pet_check") and self._config_manager is not None:
            self._pet_check.blockSignals(True)
            self._pet_check.setChecked(
                bool(self._config_manager.get("ui.pet_enabled", True)))
            self._pet_check.blockSignals(False)
        self._gptsovits_check.blockSignals(True)
        self._gptsovits_check.setChecked(cfg.gpt_sovits_enabled)
        self._gptsovits_check.blockSignals(False)
        self._auto_speak_check.blockSignals(True)
        self._auto_speak_check.setChecked(cfg.auto_speak)
        self._auto_speak_check.blockSignals(False)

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

        # 权限页：只读状态，blockSignals 防加载时把 grant/revoke 又跑一遍
        try:
            from ..services import permissions
            perm = permissions.load_permissions(config_manager)
            self._perm_computer.blockSignals(True)
            self._perm_computer.setChecked(perm.has("computer"))
            self._perm_computer.blockSignals(False)
            if perm.has("computer") and perm.allow_destructive:
                when = f"（{perm.granted_at} 由 {perm.granted_by or '主人'} 授权）" if perm.granted_at else ""
                self._perm_status.setText(
                    f"已允许：文件 / 命令 / Python{when}。"
                    "群聊和别人的私聊里这些工具仍然不可见。")
            elif perm.has("computer"):
                self._perm_status.setText(
                    "已加入电脑工具组，但破坏性操作还没放行 —— 工具会出现但执行会被拒。"
                    "关掉再打开一次这个开关可同时放行。")
            else:
                self._perm_status.setText(
                    "未允许。打开后她才能在主人私聊/桌面里操作这台电脑。")
        except Exception as exc:  # noqa: BLE001 - 设置页坏了不该开不了
            self._perm_computer.blockSignals(True)
            self._perm_computer.setChecked(False)
            self._perm_computer.blockSignals(False)
            self._perm_status.setText(f"权限状态读取失败：{exc}")

    # ══════════════════════════════════════════════════════
    #  辅助：分组卡 / 表单行（标签在上，控件在下，提示在最下）
    # ══════════════════════════════════════════════════════
    def _add_group_card(self, parent_layout):
        """在页里放一张**分组**卡，返回它的内层布局 —— 表单行装进卡里，不各自成卡

        底/边框/圆角由 `#GlassCard` 契约给，**内距走布局** —— 与
        `memory_view._card` 是同一个写法，也是全仓唯一既定的正确写法。
        卡片自己零内联表：契约件自带表会以更近的级联压过契约（G1 判据）。

        ⚠️ 别把内距加进 `#GlassCard` 契约：`memory_view._card` 已经在布局层
        给了 (14, 10, 14, 10)，契约再给一份会**叠加**；而 `padding` 的几何
        白名单里恰好有 8px，加进去不会变红 —— 是个静默回归陷阱。
        """
        card = QFrame()
        card.setObjectName("GlassCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(14, 12, 14, 12)
        card_lay.setSpacing(14)
        parent_layout.addWidget(card)
        return card_lay

    def _add_form_row(self, parent_layout, label_text, widget, hint=""):
        """添加一个表单行：标签 → 控件 → 提示，用独立容器包裹防止遮挡

        容器是**纯几何件**：零 objectName、零样式表（P7 起）。旧写法给它挂了
        `#GlassCard` + 内联 `padding: 8px`，后果有两层 ——

        1. 每行都长出一个卡片边框，标签看着像输入框（"框套框"）
        2. 那条**裸声明**在本控件子树内等价 `*{...}`，把标签的 `2px 0` 与输入框的
           `7px 10px` 一并夺成 8px

        卡片归**分组**层，见 `_add_group_card`；行只需要摆位置。
        """
        container = QWidget()
        row_lay = QVBoxLayout(container)
        row_lay.setContentsMargins(0, 0, 0, 0)
        row_lay.setSpacing(4)

        # 标签
        lbl = QLabel(label_text)
        lbl.setObjectName("GlassSectionTitle")
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        row_lay.addWidget(lbl)

        # 控件
        widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        row_lay.addWidget(widget)

        # 提示
        if hint:
            h = QLabel(hint)
            h.setWordWrap(True)
            h.setObjectName("GlassSettingHint")
            h.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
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
        t.setFont(px_family_font("mono"))
        t.setObjectName("GlassSectionTitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        self._model_label = QLabel("未加载")
        self._model_label.setObjectName("GlassSectionTitle")
        self._model_label.setWordWrap(True)
        lay.addWidget(self._model_label)

        card_lay = self._add_group_card(lay)

        # GPU Layers — 标签 + 滑块行
        self._gpu_slider = QSlider(Qt.Orientation.Horizontal)
        self._gpu_slider.setRange(0, 50)
        self._gpu_slider.setValue(33)
        self._gpu_slider.setObjectName("GlassSlider")

        gpu_row = QHBoxLayout()
        gpu_row.setContentsMargins(0, 0, 0, 0)
        gpu_row.setSpacing(8)
        gpu_row.addWidget(self._gpu_slider, 1)
        self._gpu_val = QLabel("33")
        self._gpu_val.setObjectName("GlassSectionTitle")
        self._gpu_val.setFixedWidth(28)
        self._gpu_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._gpu_slider.valueChanged.connect(lambda v: self._gpu_val.setText(str(v)))
        gpu_row.addWidget(self._gpu_val)
        gpu_w = QWidget()
        # 纯几何行容器: 零 objectName、零样式表(见文件头 P7 口径)。原先这里挂过一句裸声明
        # `background: transparent;` —— QWidget 本来就没有可画的底, 那句是多余的; 而裸声明落在
        # 本控件子树内等价于 `*{…}`, 会连子孙一起匹配(2026-09-17 #8 前半收口)
        gpu_w.setLayout(gpu_row)
        self._add_form_row(card_lay, "GPU Layers:", gpu_w)

        # Temperature
        self._temp_spin = QDoubleSpinBox()
        self._temp_spin.setRange(0.0, 2.0)
        self._temp_spin.setSingleStep(0.1)
        self._temp_spin.setValue(0.7)
        self._temp_spin.setObjectName("GlassInput")
        self._add_form_row(card_lay, "Temperature:", self._temp_spin,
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
        t.setFont(px_family_font("mono"))
        t.setObjectName("GlassSectionTitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        desc = QLabel("选择你的AI伙伴，点击可切换当前使用的AI人设")
        desc.setWordWrap(True)
        desc.setObjectName("GlassSectionTitle")
        lay.addWidget(desc)

        # 角色卡片区 —— 本面板只提供**内容面**(容器 + 布局 + 滚动), 卡片由主窗口填:
        # settings_panel 不认识 PersonaManager, 卡片构造器(_make_persona_card)与点击
        # 落点(_on_persona_card_clicked)都在 main_window —— 两边共用同一份, 不在这里
        # 建第二套。旧写法是一只**从没被填过**的 QListWidget(永远是空框), 已删。
        # 滚动区认领 #GlassScroll(与角色抽屉同一支契约: 视口 transparent + 8px 细条);
        # 容器**不挂** setStyleSheet —— 中间层自带样式表会以更近的 depth 压过祖先契约。
        scroll = QScrollArea()
        scroll.setObjectName("GlassScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self.persona_cards_layout = QVBoxLayout(host)
        self.persona_cards_layout.setContentsMargins(0, 0, 0, 0)
        self.persona_cards_layout.setSpacing(8)
        self.persona_cards_layout.addStretch()      # 刷新方约定: 末尾那项是 stretch
        scroll.setWidget(host)
        # QScrollArea.setWidget() 会给内容控件**打开** autoFillBackground —— 于是它按
        # 调色板 Window 色(#efefef, 与模式无关)铺满整块, 未选中卡片的透明色条列与
        # 卡片间隙就露成一条条浅色带(深色档下相当于 P3A-5 的抽屉视口那个病)。这里是
        # **唯一**一处必须显式关掉的地方; 既有三处滚动内容改用 `background:transparent;`
        # 内联样式表达到同一效果, 但本面板不认领任何契约, 少一层中间层样式表更干净。
        host.setAutoFillBackground(False)
        lay.addWidget(scroll, 1)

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
        t.setFont(px_family_font("mono"))
        t.setObjectName("GlassSectionTitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        card_lay = self._add_group_card(lay)

        self._tts_check = QCheckBox("启用语音朗读")
        self._tts_check.setObjectName("GlassSwitch")
        self._add_form_row(card_lay, "", self._tts_check,
                           "允许桌面播放回复语音")

        self._auto_speak_check = QCheckBox("自动朗读回复")
        self._auto_speak_check.setObjectName("GlassSwitch")
        self._add_form_row(card_lay, "", self._auto_speak_check,
                           "开启语音朗读后，自动播放新的回复")

        self._gptsovits_check = QCheckBox("启用 GPT-SoVITS")
        self._gptsovits_check.setObjectName("GlassSwitch")
        self._add_form_row(card_lay, "", self._gptsovits_check,
                           "为支持的角色优先使用本地克隆音色")

        self._voice_preview_btn = QPushButton("试听当前角色")
        self._voice_preview_btn.setObjectName("GlassSecondaryBtn")
        self._voice_preview_btn.clicked.connect(self._request_voice_preview)
        card_lay.addWidget(self._voice_preview_btn)
        self._voice_preview_result = QLabel()
        self._voice_preview_result.setObjectName("GlassSettingHint")
        self._voice_preview_result.setWordWrap(True)
        self._voice_preview_result.hide()
        card_lay.addWidget(self._voice_preview_result)

        lay.addStretch(1)
        return page

    def _request_voice_preview(self):
        self._voice_preview_btn.setEnabled(False)
        self._voice_preview_result.setText("正在准备试听…")
        self._voice_preview_result.show()
        self.voice_preview_requested.emit()

    def show_voice_preview_result(self, text):
        self._voice_preview_result.setText(text)
        self._voice_preview_result.show()
        self._voice_preview_btn.setEnabled(True)

    # ══════════════════════════════════════════════════════
    #  外观页
    # ══════════════════════════════════════════════════════
    def _make_appearance_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)

        t = QLabel("外观设置")
        t.setFont(px_family_font("mono"))
        t.setObjectName("GlassSectionTitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        card_lay = self._add_group_card(lay)

        self._theme_combo = QComboBox()
        self._theme_combo.addItems(["墨空（深）", "纸窗（浅）"])   # v2 B1: 旧"霓虹黑夜/浅紫白天"退役
        self._theme_combo.setObjectName("GlassInput")
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        self._add_form_row(card_lay, "主题风格:", self._theme_combo,
                           "按 Ctrl+T 可快速切换")

        self._font_spin = QSpinBox()
        self._font_spin.setRange(10, 24)
        self._font_spin.setSingleStep(1)
        self._font_spin.setValue(13)
        self._font_spin.setSuffix(" px")
        self._font_spin.setObjectName("GlassInput")
        self._add_form_row(card_lay, "字体大小:", self._font_spin,
                           "10-24px | 默认13px")

        # 桌宠（2026-10-29）：持久开关。输入行的宠物键只管当下这一次开合，
        # 关掉重启还会回来 —— 使用者要的是「记住我不想要它」。
        self._pet_check = QCheckBox("桌面显示桌宠")
        self._pet_check.setObjectName("GlassSwitch")
        self._add_form_row(card_lay, "桌宠:", self._pet_check,
                           "关掉后启动不出现 | 输入行的宠物键可随时开合")
        self._pet_check.toggled.connect(
            lambda v: self._save_setting("ui.pet_enabled", bool(v)))

        from ..services.core_supervisor import startup_status
        from ..utils.path_utils import project_root

        self._startup_check = QCheckBox("登录 Windows 后自动运行后台")
        self._startup_check.setObjectName("GlassSwitch")
        self._startup_check.setEnabled(os.name == "nt")
        try:
            self._startup_check.setChecked(startup_status(project_root()))
        except OSError:
            self._startup_check.setToolTip("无法读取系统启动项")
        self._startup_check.toggled.connect(self._set_core_startup)
        self._add_form_row(card_lay, "后台运行", self._startup_check,
                           "启用后，登录 Windows 会启动 Core 和已启用、配有启动器的 QQ。")

        lay.addStretch(1)
        return page

    # ══════════════════════════════════════════════════════
    #  权限页（2026-10-27）
    # ══════════════════════════════════════════════════════
    def _set_core_startup(self, enabled):
        from PyQt6.QtCore import QSignalBlocker

        from ..services.core_supervisor import set_startup
        from ..utils.path_utils import project_root

        try:
            set_startup(project_root(), enabled)
        except OSError as exc:
            with QSignalBlocker(self._startup_check):
                self._startup_check.setChecked(not enabled)
            QMessageBox.warning(self, "后台启动设置失败", str(exc))

    def _make_permissions_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)

        t = QLabel("工具权限")
        t.setFont(px_family_font("mono"))
        t.setObjectName("GlassSectionTitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        card_lay = self._add_group_card(lay)

        self._perm_computer = QCheckBox("允许她操作这台电脑")
        self._perm_computer.setObjectName("GlassInput")
        self._add_form_row(
            card_lay, "电脑操作:", self._perm_computer,
            "打开后她可以在主人私聊/桌面里读写文件、执行命令和 Python。"
            "群聊和非主人的私聊里这些工具不会出现；关掉即撤销。")

        self._perm_status = QLabel("")
        self._perm_status.setObjectName("GlassSettingHint")
        self._perm_status.setWordWrap(True)
        card_lay.addWidget(self._perm_status)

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
        t.setFont(px_family_font("mono"))
        t.setObjectName("GlassSectionTitle")
        t.setWordWrap(True)
        lay.addWidget(t)

        card_lay = self._add_group_card(lay)

        self._provider_combo = QComboBox()
        self._provider_combo.addItems(["LOCAL", "CLAUDE", "OPENAI", "DEEPSEEK"])
        self._provider_combo.setObjectName("GlassInput")
        self._add_form_row(card_lay, "API 提供商:", self._provider_combo,
                           "LOCAL为本地模型，其他为云端API")

        self._claude_key = QLineEdit()
        self._claude_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._claude_key.setPlaceholderText("sk-ant-api03-...")
        self._claude_key.setObjectName("GlassInput")
        self._add_form_row(card_lay, "Claude API Key:", self._claude_key)

        self._openai_key = QLineEdit()
        self._openai_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._openai_key.setPlaceholderText("sk-proj-...")
        self._openai_key.setObjectName("GlassInput")
        self._add_form_row(card_lay, "OpenAI API Key:", self._openai_key)

        self._deepseek_key = QLineEdit()
        self._deepseek_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._deepseek_key.setPlaceholderText("sk-...")
        self._deepseek_key.setObjectName("GlassInput")
        self._add_form_row(card_lay, "DeepSeek API Key:", self._deepseek_key)

        # ── 模型名（P2-1）──
        # 之前三个模型名只能手改 config/settings.json，而改名是云端最常见的运维动作
        # （旧名下线、换档位、换供应商），没有输入框就只能去翻文件。
        # 留空 = 用 src/models/config.py 的默认值，所以退役/清空不会写坏配置。
        self._claude_model = QLineEdit()
        self._claude_model.setPlaceholderText("claude-sonnet-5-5")
        self._claude_model.setObjectName("GlassInput")
        self._add_form_row(card_lay, "Claude 模型名:", self._claude_model,
                           "留空用默认值；写错名不会崩，但服务端会拒")

        self._openai_model = QLineEdit()
        self._openai_model.setPlaceholderText("gpt-5.5")
        self._openai_model.setObjectName("GlassInput")
        self._add_form_row(card_lay, "OpenAI 模型名:", self._openai_model)

        self._deepseek_model = QLineEdit()
        self._deepseek_model.setPlaceholderText("deepseek-v4-pro")
        self._deepseek_model.setObjectName("GlassInput")
        self._add_form_row(card_lay, "DeepSeek 模型名:", self._deepseek_model,
                           "对话用 v4-pro（不支持看图）；看图走下面这个")

        self._deepseek_vision_model = QLineEdit()
        self._deepseek_vision_model.setPlaceholderText("deepseek-flash")
        self._deepseek_vision_model.setObjectName("GlassInput")
        self._add_form_row(card_lay, "DeepSeek 视觉模型名:", self._deepseek_vision_model,
                           "图像理解只有 deepseek-flash 支持，别填 v4-pro")

        # ── 端点（P2-2）──
        # 兼容第三方网关 / 本地 vLLM / 中转站。留空走官方端点。
        self._claude_base_url = QLineEdit()
        self._claude_base_url.setPlaceholderText("https://api.anthropic.com")
        self._claude_base_url.setObjectName("GlassInput")
        self._add_form_row(card_lay, "Claude 端点:", self._claude_base_url,
                           "留空用官方地址；接中转站时填到根路径")

        self._openai_base_url = QLineEdit()
        self._openai_base_url.setPlaceholderText("https://api.openai.com/v1")
        self._openai_base_url.setObjectName("GlassInput")
        self._add_form_row(card_lay, "OpenAI 端点:", self._openai_base_url)

        self._deepseek_base_url = QLineEdit()
        self._deepseek_base_url.setPlaceholderText("https://api.deepseek.com")
        self._deepseek_base_url.setObjectName("GlassInput")
        self._add_form_row(card_lay, "DeepSeek 端点:", self._deepseek_base_url,
                           "官方支持 OpenAI 与 Anthropic 两种兼容端点")

        # ── 思考模式（P2-5）──
        # 这是本项目延迟体感的最大变量：实测思考开首字 3.42s、关 0.69s（差 5 倍），
        # 且它会静默吃掉短回复场景的预算（压缩档 200 token 下正文只剩 21 字符）。
        # 内置策略按场景自动分档（见 config.py 的 THINKING_POLICY），
        # 但"要不要思考"终究是口味问题，得让用户自己能扳。
        self._thinking_mode = QComboBox()
        self._thinking_mode.addItems(["自动（按场景）", "总是开启", "总是关闭"])
        self._thinking_mode.setObjectName("GlassInput")
        self._add_form_row(card_lay, "思考模式:", self._thinking_mode,
                           "自动 = 主对话开、游戏/通话/压缩/自检关；总是关闭可把首字延迟压到 0.7s 级")

        self._thinking_effort = QComboBox()
        self._thinking_effort.addItems(["自动（按场景）", "low", "high", "max"])
        self._thinking_effort.setObjectName("GlassInput")
        self._add_form_row(card_lay, "思考强度:", self._thinking_effort,
                           "只在思考开启时生效；自动 = 主对话 high、深度对话 max、短场景 low")

        # ── 记忆管理入口（交付 B1）──
        self._memory_mgr_btn = QPushButton("记忆管理…")
        self._memory_mgr_btn.setObjectName("GlassInput")
        self._memory_mgr_btn.clicked.connect(self._open_memory_manager)
        self._add_form_row(card_lay, "她记住了什么:", self._memory_mgr_btn,
                           "查看/删除事实记忆、认知块、生活片段与反思洞察")

        # ── 关系星图入口（知识图谱面板）──
        # 记忆管理是"读清单"，星图是"看形状"：谁和谁一起出现、哪些记忆真被用上、
        # 有没有跨人设的边。窗口非模态——它是一张仪表，可以一直开着。
        self._graph_btn = QPushButton("关系星图…")
        self._graph_btn.setObjectName("GlassInput")
        self._graph_btn.clicked.connect(self._open_graph_panel)
        self._add_form_row(card_lay, "记忆长成了什么:", self._graph_btn,
                           "把记忆、实体、跨人设关系画成一张星图（只读；点节点看原文）")

        lay.addStretch(1)
        return page

    def _open_memory_manager(self):
        """打开记忆管理对话框（角色列表来自 PersonaManager, 多角色接口化）"""
        parent = self.parent()
        open_memory = getattr(parent, "_on_nav_memory", None)
        if callable(open_memory):
            open_memory(None)
            page = getattr(parent, "_memory_page", None)
            if page is not None:
                page.focus_directory()
            return
        try:
            from .memory_manager_dialog import MemoryManagerDialog
            pm = self.parent().persona_manager if self.parent() is not None else None
            if pm is None:
                QMessageBox.information(self, "记忆管理", "父窗口未就绪，请稍后再试。")
                return
            dlg = MemoryManagerDialog(pm, parent=self)
            dlg.exec()
        except Exception as e:
            QMessageBox.warning(self, "记忆管理", f"打开失败: {e}")

    def _open_graph_panel(self):
        """打开关系星图（非模态）。

        人设筛选按主窗口当前人设预选；取不到就落到"全部"——面板自己会从库里
        列出所有人设，不依赖调用方给对参数。
        """
        open_starmap = getattr(self.parent(), "_open_starmap", None)
        if callable(open_starmap):
            open_starmap()
            return
        try:
            from .graph_panel import GraphPanel

            persona = None
            parent = self.parent()
            getter = getattr(parent, "_current_persona_name", None)
            if callable(getter):
                try:
                    persona = getter()
                except Exception:
                    persona = None
            panel = getattr(self, "_graph_panel", None)
            if panel is None:
                panel = GraphPanel(persona=persona, parent=None)
                panel.destroyed.connect(self._on_graph_closed)
                self._graph_panel = panel
            panel.show()
            panel.raise_()
            panel.activateWindow()
        except Exception as e:
            QMessageBox.warning(self, "关系星图", f"打开失败: {e}")

    def _on_graph_closed(self, *_args):
        self._graph_panel = None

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
        # 提示文字的色已收进 glass_decor 的 #GlassSettingHint 契约(2026-09-17 #8 前半),
        # 此处不再逐只挂内联表

        # 滑块样式已收进 glass_decor 的 #GlassSlider 契约(P2-3c), 此处不再内联

        from .glass_decor import apply_glass
        apply_glass(self)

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
        self._anim.setDuration(SLIDE_IN_MS)
        self._anim.setStartValue(QPoint(parent_rect.right(), top))
        self._anim.setEndValue(QPoint(target_x, top))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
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
        self._anim.setDuration(SLIDE_OUT_MS)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(QPoint(pr.right(), top))
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.finished.connect(self.hide)
        self._anim.start()
        self._expanded = False

    @property
    def is_expanded(self):
        return self._expanded

    def paintEvent(self, event):
        super().paintEvent(event)
        tok = resolved_tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(tok["primary"])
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
