"""主窗口 V4 — 深度赛博朋克银狼风格

布局：侧边栏导航 + 聊天区 + 浮动设置面板
特效：粒子背景 + 霓虹呼吸边框 + 六边形底纹
"""

import sys
import os
import math
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QApplication, QSystemTrayIcon, QMenu, QAction, QMessageBox,
    QShortcut, QListWidget, QListWidgetItem, QFrame, QSizePolicy,
    QDialog, QDialogButtonBox, QGraphicsOpacityEffect, QScrollArea,
)
from PyQt5.QtCore import Qt, QTimer, QPoint, pyqtSignal, QPropertyAnimation, QEasingCurve, QSize, QParallelAnimationGroup, QSequentialAnimationGroup
from PyQt5.QtGui import QIcon, QFont, QColor, QPainter, QPen, QLinearGradient, QBrush, QRadialGradient, QPixmap, QPainterPath

from .styles import (
    theme, mono_font, sans_font, set_theme, get_global_stylesheet, get_menu_style,
    get_sidebar_nav_style, get_titlebar_style, color_alpha, set_persona_accent,
    resolved_tokens,
)
from .layout_breakpoints import RAIL_WIDTH
from .sw_decor import NeonDivider, StatusDot, ParticleSystem, NeonBadge
from .icons import IconProvider
from .toast import Toast
from .chat_view import ChatView, CallState
from .settings_panel import SettingsPanel
from ..models.config import ConfigManager
from ..models.persona import PersonaManager
from ..core.api_client import APIClient, APIProvider
from ..core.chat_manager import ChatManager
from ..services.notification_service import NotificationService
from ..utils.path_utils import project_root
from .history_panel import HistoryPanelMixin

# 图标栏图标的原生绘制尺寸。必须与按钮的 setIconSize 同源 —— P3A-3 质量审查实测:
# _reset_nav_except 曾硬写 instance(24) 而按钮是 20, 于是首次点任意导航键, 三个
# 图标全被换成"24px 画好再缩到 20"的另一套位图(6 key×2 态×2 模式全部不同),
# 描边立刻变粗变糊; 附带 20↔24 反复重建 provider, 缓存整体丢弃。
RAIL_ICON_PX = 20


class MainWindow(HistoryPanelMixin, QMainWindow):
    """主窗口 — 侧边栏 + 聊天区 + 浮动面板 + 粒子背景 + 霓虹呼吸边框"""

    theme_changed = pyqtSignal(str)
    _wechat_status_signal = pyqtSignal(str, str)

    def __init__(self, hardware_info=None):
        super().__init__()
        self._hardware_info = hardware_info
        self._drag_pos = None
        self._is_dragging = False
        self._glow_phase = 0.0

        # 管理器
        self.config_manager = ConfigManager()
        self.persona_manager = PersonaManager()
        self.api_client = APIClient(self.config_manager)
        self.chat_manager = ChatManager(self.api_client, self.persona_manager, self.config_manager)
        self.notification_service = NotificationService(self.config_manager)

        # 语音服务（STT 识别 + TTS 合成）
        from ..services.voice_service import VoiceService
        self.voice_service = VoiceService()
        self.voice_service.text_recognized.connect(self._on_voice_recognized)
        self.voice_service.error_occurred.connect(self._on_voice_error)
        self.voice_service.speaking_status.connect(self._on_speaking_status)

        # CosyVoice 语音克隆服务（可选，服务器未启动时自动回退 edge-tts）
        from ..services.cosyvoice_service import CosyVoiceService
        self.cosyvoice_service = CosyVoiceService()
        self.voice_service.set_cosyvoice_service(self.cosyvoice_service)
        self.cosyvoice_service.error_occurred.connect(self._on_voice_error)

        # GPT-SoVITS few-shot 服务（银狼专用，音色情感定稿引擎；未启动时回退 CosyVoice）
        from ..services.gpt_sovits_service import GptSovitsService
        self.gpt_sovits_service = GptSovitsService()
        self.voice_service.set_gpt_sovits_service(self.gpt_sovits_service)
        self.gpt_sovits_service.error_occurred.connect(self._on_voice_error)

        self.init_ui()

        # 微信控制器（依赖 init_ui 创建的 _wechat_status 标签）
        from .wechat_controller import WeChatController
        self._wechat_ctrl = WeChatController(self, self._wechat_status, self._wechat_status_signal)

        self.set_window_icon()
        self.init_tray()
        self.connect_signals()
        self.apply_theme()

        # 根据配置自动启用游戏模式（含屏幕监控）
        if self.config_manager.config.game_mode_enabled:
            self.chat_view.game_mode_button.setChecked(True)

        # 加载会话
        self.chat_manager.ensure_initial_session()
        self.chat_view.load_messages()
        QTimer.singleShot(100, self.chat_view._scroll_bottom)

        # 数据库健康检查（延迟执行，不阻塞启动）
        QTimer.singleShot(3000, self._db_health_check)

        if self.chat_manager.current_session:
            p = self.chat_manager.current_session.persona_id
            self._update_persona_ui(p)

        # 桌面宠物（桌宠）
        from .desktop_overlay import DesktopOverlay
        _p = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else "银狼"
        self.pet_overlay = DesktopOverlay(persona=_p)
        self.pet_overlay.double_clicked.connect(self.show_and_raise)
        self.pet_overlay.show()

        # 桌宠行为引擎
        from ..services.desktop_pet import DesktopPet
        self.pet_engine = DesktopPet(persona=_p)
        self.pet_overlay.clicked.connect(self._on_pet_clicked)
        self._pet_timer = QTimer(self)
        self._pet_timer.timeout.connect(self._tick_pet)
        self._pet_timer.start(5000)

        # 霓虹边框呼吸动画
        self._glow_timer = QTimer(self)
        self._glow_timer.timeout.connect(self._tick_glow)
        self._glow_timer.start(50)

        # API 健康检查（延迟执行，不阻塞 UI）
        QTimer.singleShot(2000, self._check_api_health)

        # 自动连接微信（延迟 3 秒，不阻塞启动）
        QTimer.singleShot(3000, self._auto_start_wechat)

    def _auto_start_wechat(self):
        """启动时自动连接微信"""
        try:
            if not self._wechat_ctrl.is_running:
                # setChecked(True) 会触发 toggled 信号 → _handle_wechat_toggle → start()
                # 不需要再直接调用 start()，否则会启动两次
                self.chat_view.wechat_btn.setChecked(True)
        except Exception:
            pass

    def init_ui(self):
        self.setWindowTitle("PURESIS")
        self.setGeometry(80, 80, 1200, 750)
        self.setMinimumSize(900, 600)
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        # 主容器
        central = QWidget()
        central.setObjectName("centralWidget")
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(2, 0, 2, 2)
        main_layout.setSpacing(0)

        # 自定义标题栏
        self._titlebar = self._create_titlebar()
        main_layout.addWidget(self._titlebar)

        # 霓虹渐变分隔线
        main_layout.addWidget(NeonDivider())

        # 角色装饰头部（切换人设时更新）
        self._persona_header = self._create_persona_header()
        main_layout.addWidget(self._persona_header)

        # 内容区：侧边栏 + 聊天区
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        # 侧边栏
        self._sidebar = self._create_sidebar()
        content_layout.addWidget(self._sidebar)

        # 侧边栏分隔线
        sidebar_divider = QFrame()
        sidebar_divider.setFrameShape(QFrame.VLine)
        sidebar_divider.setStyleSheet(f"background: {theme().divider}; max-width: 1px;")
        sidebar_divider.setFixedWidth(1)
        content_layout.addWidget(sidebar_divider)

        # 聊天区
        self.chat_view = ChatView(self.chat_manager, self.config_manager)
        content_layout.addWidget(self.chat_view, 1)  # stretch=1 让聊天区占满

        main_layout.addWidget(content, 1)  # stretch=1 让内容区占满

        # 粒子背景（覆盖整个窗口）
        self._particles = ParticleSystem(central, count=45)
        self._particles.setGeometry(0, 0, 2000, 2000)
        self._particles.lower()  # 放到最底层

        # 浮动设置面板
        self.settings_panel = SettingsPanel(self)
        self.settings_panel.close_requested.connect(self._hide_settings)
        self.settings_panel.theme_changed.connect(self._on_theme_switch)
        self.settings_panel.config_changed.connect(self._on_config_changed)
        self.settings_panel.load_from_config(self.config_manager)

        # 状态定时器
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._update_status)
        self._status_timer.start(3000)

        # 主动消息定时器（每5分钟检查一次）
        self._proactive_timer = QTimer(self)
        self._proactive_timer.timeout.connect(self._check_proactive)
        self._proactive_timer.start(300000)

        # 微信消息同步定时器（每10秒检查一次）
        self._sync_timer = QTimer(self)
        self._sync_timer.timeout.connect(self._check_wechat_sync)
        self._sync_timer.start(1500)  # 1.5秒同步一次（实时性提升）

        # 实时信息更新定时器（每12小时）
        self._realtime_timer = QTimer(self)
        self._realtime_timer.timeout.connect(self._update_realtime_info)
        self._realtime_timer.start(12 * 3600 * 1000)
        # 启动后延迟 5 秒执行首次更新
        QTimer.singleShot(5000, self._update_realtime_info)

        # Ctrl+T 快捷键切换主题
        QShortcut(Qt.CTRL + Qt.Key_T, self, self._toggle_theme)
        # Ctrl+H 快捷键切换历史
        QShortcut(Qt.CTRL + Qt.Key_H, self, lambda: self._nav_buttons["history"].toggle())
        # Ctrl+N 新建会话
        QShortcut(Qt.CTRL + Qt.Key_N, self, self._new_session_from_sidebar)
        # Ctrl+F 搜索消息
        QShortcut(Qt.CTRL + Qt.Key_F, self, self.chat_view._show_search)
        # Ctrl+K 快捷键参考
        QShortcut(Qt.CTRL + Qt.Key_K, self, self._show_shortcut_panel)
        # Ctrl+P 角色切换 —— P3A-3 起 Rail 的角色入口是头像位(不再是 _nav_buttons["persona"],
        # 旧写法在新键集下会 KeyError), 直接走同一条路径: 开角色抽屉
        QShortcut(Qt.CTRL + Qt.Key_P, self, lambda: self._on_nav_persona(None))
        # Ctrl+Shift+Delete 清空聊天记录
        QShortcut(Qt.CTRL + Qt.SHIFT + Qt.Key_Delete, self, self._clear_all_messages)
        # Ctrl+G 切换游戏模式
        QShortcut(Qt.CTRL + Qt.Key_G, self, self.chat_view.game_mode_button.toggle)

    def _create_titlebar(self):
        t = theme()
        bar = QWidget()
        bar.setFixedHeight(42)
        bar.setObjectName("titleBar")
        bar.setStyleSheet(get_titlebar_style())

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 0, 8, 0)
        layout.setSpacing(10)

        # Logo — 霓虹发光菱形
        logo = QLabel("◆")
        logo.setFont(mono_font(13))
        logo.setStyleSheet(f"""
            color: {t.neon_cyan};
            background: transparent;
            border: none;
            font-weight: bold;
        """)
        layout.addWidget(logo)

        # 标题
        title = QLabel("PURESIS")
        title.setFont(mono_font(12))
        title.setStyleSheet(f"""
            color: {t.text_primary};
            background: transparent;
            border: none;
            font-weight: 700;
            letter-spacing: 4px;
        """)
        layout.addWidget(title)

        # 版本标签
        version_badge = NeonBadge("v4", t.neon_cyan)
        layout.addWidget(version_badge)

        # 角色指示
        self._persona_label = QLabel("")
        self._persona_label.setFont(mono_font(9))
        self._persona_label.setStyleSheet(f"""
            color: {t.text_hint};
            background: transparent;
            border: none;
            margin-left: 8px;
        """)
        layout.addWidget(self._persona_label)

        # 模型状态指示灯（标题栏内）
        self.status_dot = StatusDot()
        self.status_dot.setToolTip("模型状态：等待加载...")
        layout.addWidget(self.status_dot)

        # 微信连接状态
        self._wechat_status = QLabel("")
        self._wechat_status.setFont(mono_font(9))
        self._wechat_status.setStyleSheet(f"""
            color: {t.text_hint};
            background: transparent;
            border: none;
        """)
        layout.addWidget(self._wechat_status)

        layout.addStretch()

        # 标题栏按钮
        for text, slot, hover_color in [
            ("⚙", self._toggle_settings, t.neon_cyan),
            ("─", self.showMinimized, t.text_secondary),
            ("✕", self.close, t.neon_pink),
        ]:
            btn = QPushButton(text)
            btn.setFixedSize(38, 30)
            btn.setFont(mono_font(11))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent;
                    color: {t.text_hint};
                    border: none;
                    border-radius: 6px;
                    font-weight: bold;
                }}
                QPushButton:hover {{
                    color: {hover_color};
                    background: {color_alpha(hover_color, 10)};
                }}
            """)
            btn.clicked.connect(slot)
            layout.addWidget(btn)

        return bar

    def _create_sidebar(self):
        """图标栏(Rail) — 46px, spec §4.1: 角色(头像)/历史/记忆/设置 + ⋯ 溢出"""
        from .chat_widgets import AvatarLabel

        sidebar = QWidget()
        sidebar.setObjectName("GlassRail")
        sidebar.setFixedWidth(RAIL_WIDTH)
        sidebar.setAttribute(Qt.WA_StyledBackground, True)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(5, 10, 5, 8)
        layout.setSpacing(2)

        icons = IconProvider.instance(RAIL_ICON_PX)

        # 角色头像位 —— 显示当前角色, 点击开角色抽屉
        # 头像环用角色专属色(令牌层), 不用旧主题的 neon_cyan
        self._rail_avatar = AvatarLabel("", resolved_tokens()["primary"], 30)
        self._rail_avatar.setObjectName("GlassRailItem")
        self._rail_avatar.setCursor(Qt.PointingHandCursor)
        self._rail_avatar.setToolTip("角色")
        self._rail_avatar.mousePressEvent = lambda e: self._on_nav_persona(None)
        layout.addWidget(self._rail_avatar, 0, Qt.AlignHCenter)

        nav_items = [("history", "历史"), ("memory", "记忆"), ("settings", "设置")]

        self._nav_buttons = {}
        self._nav_labels = {}
        for key, tooltip in nav_items:
            btn = QPushButton()
            btn.setFixedSize(36, 36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(tooltip)
            btn.setCheckable(True)
            btn.setObjectName("GlassRailItem")
            btn.setIconSize(QSize(RAIL_ICON_PX, RAIL_ICON_PX))
            btn.setIcon(getattr(icons, key)(active=False))
            if key == "history":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_history(b))
            elif key == "memory":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_memory(b))
            elif key == "settings":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_settings(b))
            self._nav_buttons[key] = btn
            layout.addWidget(btn, 0, Qt.AlignHCenter)

        layout.addStretch()

        # ⋯ 溢出: 数据仪表盘 + 新建会话(spec §4.1「⋯ 收纳低频入口」)
        self._rail_more = QPushButton("⋯")
        self._rail_more.setFixedSize(36, 36)
        self._rail_more.setCursor(Qt.PointingHandCursor)
        self._rail_more.setToolTip("更多")
        self._rail_more.setObjectName("GlassRailItem")
        self._rail_more.setFont(sans_font(14))
        more_menu = QMenu(self._rail_more)
        # 必须包一层 lambda: QMenu.addAction(text, callable) 对 bound method 传
        # **0 个实参**, 直接给 self._on_nav_data 会 TypeError(_on_nav_data 要 btn),
        # 装 app 自带 logger hook 时表现为"面板永不打开", 默认 hook 下直接 abort
        # 整个进程。且删掉 Rail 的数据按钮后, 这里是数据仪表盘唯一入口。
        more_menu.addAction("数据仪表盘", lambda: self._on_nav_data(None))
        more_menu.addAction("新建会话", self._new_session_from_sidebar)
        self._rail_more.setMenu(more_menu)
        layout.addWidget(self._rail_more, 0, Qt.AlignHCenter)

        return sidebar

    # ── 角色装饰头部 ──────────────────────────────

    # 角色装饰图映射（全身边缘图，放在 assets/decoration/）
    _PERSONA_DECORATION = {
        "银狼": "silver_wolf_full.png",
        "流萤": "firefly_full.png",
        "凯尔希": "kaltsit_full.png",
        "普瑞赛斯": "puresis_full.png",
    }

    def _get_decoration_path(self, persona_name: str) -> str:
        """获取角色装饰图路径"""
        filename = self._PERSONA_DECORATION.get(persona_name, "")
        if not filename:
            return ""
        path = str(project_root() / "assets" / "decoration" / filename)
        return path if os.path.exists(path) else ""

    def _create_persona_header(self):
        """创建角色装饰头部 — 展示当前人设头像、名称、描述，支持全身边缘图"""
        t = theme()
        header = QWidget()
        header.setObjectName("personaHeader")
        header.setFixedHeight(78)
        header.setStyleSheet(f"""
            QWidget#personaHeader {{
                background: {t.header_bg};
                border-bottom: 1px solid {t.divider};
            }}
        """)

        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 10, 16, 10)
        layout.setSpacing(12)

        # 左：头像 + 文字（单行紧凑布局）
        from .chat_widgets import AvatarLabel
        self._header_avatar = AvatarLabel("", t.neon_cyan, 36)
        layout.addWidget(self._header_avatar)

        # 文字区
        text_layout = QVBoxLayout()
        text_layout.setSpacing(1)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self._header_name = QLabel("")
        self._header_name.setFont(mono_font(13))
        self._header_name.setStyleSheet(f"color: {t.text_primary}; background: transparent; border: none; font-weight: 700;")
        name_row.addWidget(self._header_name)
        self._header_style_badge = NeonBadge("", t.neon_cyan)
        name_row.addWidget(self._header_style_badge)
        name_row.addStretch()
        text_layout.addLayout(name_row)

        desc_row = QHBoxLayout()
        desc_row.setSpacing(8)
        self._header_desc = QLabel("")
        self._header_desc.setFont(mono_font(10))
        self._header_desc.setStyleSheet(f"color: {t.text_secondary}; background: transparent; border: none;")
        desc_row.addWidget(self._header_desc)
        self._header_tagline = QLabel("")
        self._header_tagline.setFont(mono_font(9))
        self._header_tagline.setStyleSheet(f"color: {t.text_hint}; background: transparent; border: none; font-style: italic;")
        desc_row.addWidget(self._header_tagline)
        desc_row.addStretch()
        self._header_active_dot = StatusDot()
        desc_row.addWidget(self._header_active_dot)
        text_layout.addLayout(desc_row)

        layout.addLayout(text_layout, 1)

        # 右：装饰全身边缘图
        self._header_deco = QLabel()
        self._header_deco.setFixedSize(100, 64)
        self._header_deco.setAlignment(Qt.AlignRight | Qt.AlignBottom)
        self._header_deco.setStyleSheet("background: transparent; border: none;")
        layout.addWidget(self._header_deco)

        header.hide()
        return header

    def _update_persona_header(self, persona_name: str):
        """更新角色装饰头部（含全身边缘图）"""
        from .chat_widgets import AvatarLabel
        info = self._PERSONA_INFO.get(persona_name, {})

        # 头像
        avatar_path = AvatarLabel.get_avatar_path(persona_name)
        if avatar_path:
            px = QPixmap(avatar_path)
            if not px.isNull():
                self._header_avatar._pixmap = px.scaled(36, 36, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            else:
                self._header_avatar._pixmap = None
        else:
            self._header_avatar._pixmap = None

        # 名称 + 描述
        role = info.get("role", "")
        style = info.get("style", "")
        self._header_name.setText(persona_name)
        self._header_desc.setText(f"{role} · {style}" if role else style)

        # 风格标签
        accent = info.get("color", theme().neon_cyan)
        tagline = info.get("tagline", "")
        self._header_style_badge.setText(role if role else "")
        self._header_style_badge.set_color(accent)
        self._header_tagline.setText(tagline)

        # 全身边缘装饰图（缩放到新的 100x64）
        deco_path = self._get_decoration_path(persona_name)
        if deco_path:
            deco_px = QPixmap(deco_path)
            if not deco_px.isNull():
                scaled = deco_px.scaled(100, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self._header_deco.setPixmap(scaled)
                self._header_deco.show()
            else:
                self._header_deco.hide()
        else:
            self._header_deco.hide()

        # 更新 chibi（桌宠组件）
        self.chat_view.chibi_label.set_persona(persona_name)

        self._persona_header.show()
        self._persona_header.update()

    def _on_nav_chat(self, btn):
        """导航到聊天视图 — 关闭所有面板，显示聊天

        注意: P3A-3 起 Rail 不再有"聊天"按钮, 本方法改由遮罩/Esc 路径调用(P3A-4 接线)。
        它同时是"收掉全部抽屉"的唯一正统入口 —— _reset_nav_except("chat") 在新项集下
        会取消勾选所有按钮(没有 key 匹配 "chat"), 语义正好。
        """
        self._reset_nav_except("chat")
        self._hide_settings()
        self._hide_history()
        self._hide_persona_panel()
        self._hide_data_panel()
        self.chat_view.show()
        self.chat_view.sync_if_needed()  # 同步微信端新消息
        self.chat_view.input_field.setFocus()

    def _on_nav_history(self, btn):
        """导航到历史记录 — 显示会话列表"""
        self._reset_nav_except("history")
        self._hide_settings()
        self._hide_persona_panel()
        self._hide_data_panel()
        self._show_history()

    def _on_nav_persona(self, btn):
        """导航到角色管理 — 显示角色切换面板"""
        self._reset_nav_except("persona")
        self._hide_settings()
        self._hide_history()
        self._hide_data_panel()
        self._show_persona_panel()

    def _on_nav_memory(self, btn):
        """记忆抽屉 —— 实现见 Task 5"""
        pass

    def _on_nav_settings(self, btn):
        """导航到设置 — 打开设置面板并切换到外观页"""
        self._reset_nav_except("settings")
        self._hide_persona_panel()
        self.chat_view.show()
        if not self.settings_panel.is_expanded:
            self.settings_panel.slide_in(self.rect())
        self.settings_panel.switch_to_page(3)  # 外观页索引=3

    def _on_nav_data(self, btn):
        """导航到数据仪表盘"""
        self._reset_nav_except("data")
        self._hide_settings()
        self._hide_history()
        self._hide_persona_panel()
        self._show_data_panel()

    def _reset_nav_except(self, active_key):
        """重置除active_key外的所有导航按钮状态，并交换图标"""
        icons = IconProvider.instance(RAIL_ICON_PX)
        for key, btn in self._nav_buttons.items():
            is_active = (key == active_key)
            btn.setChecked(is_active)
            icon_method = getattr(icons, key, None)
            if icon_method:
                btn.setIcon(icon_method(active=is_active))

    # ── 窗口拖拽（性能优化：拖拽时暂停动画）─────────

    def _set_dragging(self, dragging: bool):
        """拖拽时暂停所有非必要动画，释放后恢复"""
        self._is_dragging = dragging
        # 暂停/恢复粒子系统
        self._particles.set_paused(dragging)
        # 拖拽时降低发光动画频率
        if dragging:
            self._glow_timer.setInterval(200)
        else:
            self._glow_timer.setInterval(50)
            self.update()  # 恢复时立即重绘一次

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # 点击设置面板外部时自动收起面板
            if self.settings_panel.is_expanded:
                click_pos = event.pos()
                panel_geo = self.settings_panel.geometry()
                if not panel_geo.contains(click_pos):
                    self.settings_panel.slide_out()
            # 点击历史面板外部时自动收起
            if hasattr(self, '_history_panel') and self._history_panel.isVisible():
                click_pos = event.pos()
                panel_geo = self._history_panel.geometry()
                if not panel_geo.contains(click_pos):
                    self._hide_history()
            # 点击角色面板外部时自动收起
            if hasattr(self, '_persona_panel') and self._persona_panel.isVisible():
                click_pos = event.pos()
                panel_geo = self._persona_panel.geometry()
                if not panel_geo.contains(click_pos):
                    self._hide_persona_panel()
            if event.y() < 36:
                self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
                self._set_dragging(True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() == Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_pos is not None:
            self._set_dragging(False)
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def changeEvent(self, event):
        """窗口激活时同步微信端新消息"""
        super().changeEvent(event)
        if event.type() == event.ActivationChange and self.isActiveWindow():
            if hasattr(self, 'chat_view'):
                self.chat_view.sync_if_needed()

    # ── 设置面板 ──────────────────────────────────────

    def _toggle_settings(self):
        if self.settings_panel.is_expanded:
            self.settings_panel.slide_out()
        else:
            self.settings_panel.slide_in(self.rect())

    def _hide_settings(self):
        self.settings_panel.slide_out()

    # ── 会话历史面板 ────────────────────────────────────

    def _show_persona_panel(self):
        """显示角色切换面板 — 每次重建确保结构一致"""
        # 销毁旧面板
        if hasattr(self, '_persona_panel'):
            try:
                self._persona_panel.hide()
                self._persona_panel.deleteLater()
            except Exception:
                pass
        # 重建
        self._create_persona_panel()
        self._refresh_persona_list()
        self._persona_panel.show()
        self._persona_panel.raise_()
        # 动画滑入
        pr = self.rect()
        titlebar_h = 45
        w = 330
        self._persona_panel.setGeometry(-w, titlebar_h, w, pr.height() - titlebar_h)
        self._persona_panel.show()
        anim = QPropertyAnimation(self._persona_panel, b"pos")
        anim.setDuration(250)
        anim.setStartValue(QPoint(-w, titlebar_h))
        anim.setEndValue(QPoint(0, titlebar_h))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start()
        self._persona_anim = anim

    def _hide_persona_panel(self):
        """隐藏角色切换面板"""
        if hasattr(self, '_persona_panel') and self._persona_panel.isVisible():
            from PyQt5.QtCore import QPoint
            w = self._persona_panel.width()
            anim = QPropertyAnimation(self._persona_panel, b"pos")
            anim.setDuration(200)
            anim.setStartValue(self._persona_panel.pos())
            anim.setEndValue(QPoint(-w, self._persona_panel.y()))
            anim.setEasingCurve(QEasingCurve.InCubic)
            anim.finished.connect(self._persona_panel.hide)
            anim.start()
            self._persona_anim = anim

    def _create_persona_panel(self):
        """创建角色切换面板"""
        t = theme()
        panel = QWidget(self)
        panel.setObjectName("personaPanel")
        panel.setFixedWidth(330)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 标题栏
        header = QWidget()
        header.setFixedHeight(44)
        header.setStyleSheet(f"background: {t.header_bg};")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 0, 10, 0)
        title = QLabel("◆ 切换角色")
        title.setFont(sans_font(12))
        title.setStyleSheet(f"color:{t.neon_cyan};background:transparent;font-weight:700;")
        hlay.addWidget(title)
        hlay.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(32, 32)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(f"color:{t.text_secondary};background:transparent;border:none;border-radius:8px;")
        close_btn.clicked.connect(self._hide_persona_panel)
        hlay.addWidget(close_btn)
        layout.addWidget(header)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0{t.neon_cyan},stop:1 transparent);border:none;")
        layout.addWidget(div)

        # 滚动区域
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(f"""
            QScrollArea{{background:{t.bg_gradient_start};border:none;}}
            QScrollBar:vertical{{background:transparent;width:4px;margin:0;}}
            QScrollBar::handle:vertical{{background:{color_alpha(t.neon_cyan,25)};border-radius:2px;min-height:30px;}}
            QScrollBar::handle:vertical:hover{{background:{color_alpha(t.neon_cyan,45)};}}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{{height:0;border:none;background:none;}}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{{background:none;}}
        """)
        self._persona_scroll_content = QWidget()
        self._persona_scroll_content.setStyleSheet("background:transparent;")
        self._persona_list_layout = QVBoxLayout(self._persona_scroll_content)
        self._persona_list_layout.setContentsMargins(12, 12, 12, 12)
        self._persona_list_layout.setSpacing(8)
        self._persona_list_layout.addStretch()
        scroll.setWidget(self._persona_scroll_content)
        layout.addWidget(scroll, 1)

        panel.setStyleSheet(f"QWidget#personaPanel{{background:{t.bg_gradient_start};border-right:1px solid {t.border};}}")
        self._persona_panel = panel
        panel.hide()

    def _make_persona_card(self, persona_name: str, is_active: bool) -> QWidget:
        """角色卡片 — 无圆角避免Qt裁剪bug，用左侧色条区分选中"""
        t = theme()
        info = self._PERSONA_INFO.get(persona_name, {})
        accent = info.get("color", t.neon_cyan)
        avatar_file = info.get("avatar_file", "")

        # 外层：透明容器 + 鼠标点击
        outer = QWidget()
        outer.setCursor(Qt.PointingHandCursor)
        outer.mousePressEvent = lambda e, pn=persona_name: self._on_persona_card_clicked(pn)

        outer_layout = QHBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # 左侧色条（选中时显示）
        bar = QFrame()
        bar.setFixedWidth(4)
        bar.setStyleSheet(f"background:{accent};border:none;border-top-left-radius:2px;border-bottom-left-radius:2px;" if is_active else "background:transparent;border:none;")
        outer_layout.addWidget(bar)

        # 卡片主体
        card = QFrame()
        card.setStyleSheet(f"""
            QFrame {{
                background: {color_alpha(accent, 12) if is_active else t.bg_card};
                border: 1px solid {color_alpha(accent, 45) if is_active else t.border};
                border-left: none;
                border-radius: 0px;
            }}
        """)
        card.mousePressEvent = lambda e, pn=persona_name: self._on_persona_card_clicked(pn)

        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(12)

        # 头像
        avatar = QLabel()
        avatar.setFixedSize(48, 48)
        avatar.setAlignment(Qt.AlignCenter)
        if avatar_file:
            p = str(project_root() / "assets" / "avatars" / avatar_file)
            if os.path.exists(p):
                px = QPixmap(p).scaled(44, 44, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                rp = QPixmap(44, 44)
                rp.fill(Qt.transparent)
                pt = QPainter(rp)
                pt.setRenderHint(QPainter.Antialiasing)
                cp = QPainterPath()
                cp.addEllipse(0, 0, 44, 44)
                pt.setClipPath(cp)
                pt.drawPixmap(0, 0, 44, 44, px)
                pt.end()
                avatar.setPixmap(rp)
        if not avatar.pixmap() or avatar.pixmap().isNull():
            avatar.setText(persona_name[0])
            avatar.setFont(sans_font(12))
            avatar.setStyleSheet(f"color:{accent};background:{color_alpha(accent,15)};border-radius:22px;border:2px solid {color_alpha(accent,35)};")
        card_layout.addWidget(avatar)

        # 文字
        text = QVBoxLayout()
        text.setSpacing(2)

        name_lbl = QLabel(persona_name)
        name_lbl.setFont(sans_font(9))
        name_lbl.setStyleSheet(f"color:{accent if is_active else t.text_primary};background:transparent;font-weight:700;")
        text.addWidget(name_lbl)

        role_lbl = QLabel(info.get('role', ''))
        role_lbl.setFont(sans_font(7))
        role_lbl.setStyleSheet(f"color:{t.text_secondary};background:transparent;")
        role_lbl.setWordWrap(True)
        text.addWidget(role_lbl)

        tagline = info.get("tagline", "")
        if tagline:
            tl = QLabel(tagline)
            tl.setFont(sans_font(6))
            tl.setStyleSheet(f"color:{color_alpha(accent,80)};background:transparent;")
            tl.setWordWrap(True)
            text.addWidget(tl)

        card_layout.addLayout(text, 1)
        outer_layout.addWidget(card, 1)
        return outer

    def _refresh_persona_list(self):
        """刷新角色卡片列表"""
        if not hasattr(self, '_persona_list_layout'):
            return
        while self._persona_list_layout.count() > 1:
            item = self._persona_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        t = theme()
        current_persona = ""
        if self.chat_manager.current_session:
            current_persona = self.chat_manager.current_session.persona_id
        personas = self.persona_manager.get_all_personas()
        for persona in personas:
            is_active = (persona.name == current_persona)
            card = self._make_persona_card(persona.name, is_active)
            self._persona_list_layout.insertWidget(self._persona_list_layout.count() - 1, card)

    def _on_persona_card_clicked(self, persona_name: str):
        """点击角色卡片——切换人设（带动画过渡）"""
        if self.chat_manager.current_session and self.chat_manager.current_session.persona_id == persona_name:
            return

        # 保存当前会话
        if self.chat_manager.current_session:
            self.chat_manager.storage.save_session(self.chat_manager.current_session)

        # 淡出动画 → 切换 → 淡入动画
        self._animate_persona_transition(persona_name)

        # 切换表情包
        try:
            from ..services.sticker_service import set_active_persona
            set_active_persona(persona_name)
        except Exception:
            pass

        # 刷新面板
        self._refresh_persona_list()

    def _animate_persona_transition(self, persona_name: str):
        """角色切换过渡动画：头部淡出 → 切换数据 → 头部淡入"""
        effect = QGraphicsOpacityEffect(self._persona_header)
        self._persona_header.setGraphicsEffect(effect)

        fade_out = QPropertyAnimation(effect, b"opacity")
        fade_out.setDuration(100)
        fade_out.setStartValue(1.0)
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.OutCubic)

        fade_in = QPropertyAnimation(effect, b"opacity")
        fade_in.setDuration(180)
        fade_in.setStartValue(0.0)
        fade_in.setEndValue(1.0)
        fade_in.setEasingCurve(QEasingCurve.OutCubic)

        def on_faded_out():
            session = self.chat_manager.switch_persona(persona_name)
            self.chat_view._messages_loaded = False
            self.chat_view.clear_messages()
            self.chat_view.load_messages()
            self._update_persona_ui(persona_name)
            QTimer.singleShot(50, self.chat_view._scroll_bottom)
            fade_in.start()

        def on_fade_in_done():
            self._persona_header.setGraphicsEffect(None)
            Toast.info(self, f"已切换到 {persona_name}")

        fade_out.finished.connect(on_faded_out)
        fade_in.finished.connect(on_fade_in_done)
        fade_out.start()

    # ── 主题切换 ──────────────────────────────────────

    def _toggle_theme(self):
        t = theme()
        from .styles import THEME_NIGHT
        new_theme = "day" if t is THEME_NIGHT else "night"
        self._on_theme_switch(new_theme)

    def _on_theme_switch(self, theme_name: str):
        set_theme(theme_name)
        self.config_manager.set("ui.theme", "light" if theme_name == "day" else "dark")
        self.apply_theme()
        self.theme_changed.emit(theme_name)

    def _on_config_changed(self, key_path: str, value):
        """配置变更处理"""
        if key_path == "ui.font_size":
            from .styles import apply_font_size
            apply_font_size(int(value))
            # 刷新聊天界面
            if hasattr(self, 'chat_view'):
                self.chat_view._messages_loaded = False
                self.chat_view.clear_messages()
                self.chat_view.load_messages()

    def _show_shortcut_panel(self):
        """显示快捷键参考面板"""
        from .ui_enhancements import ShortcutPanel
        panel = ShortcutPanel(self)
        panel.exec_()

    # ── 数据仪表盘面板 ──────────────────────────────

    def _show_data_panel(self):
        # 销毁旧面板确保结构一致
        if hasattr(self, '_data_panel'):
            try:
                self._data_panel.hide()
                self._data_panel.deleteLater()
            except Exception:
                pass
        self._create_data_panel()
        self._refresh_data_panel()
        self._data_panel.show()
        self._data_panel.raise_()
        # 滑入动画（与历史面板完全一致的实现）
        pr = self.rect()
        titlebar_h = 46
        w = self._data_panel.width()
        target_x = 0
        self._data_panel.setGeometry(-w, titlebar_h, w, pr.height() - titlebar_h)
        self._data_panel.show()
        anim = QPropertyAnimation(self._data_panel, b"pos")
        anim.setDuration(250)
        anim.setStartValue(QPoint(-w, titlebar_h))
        anim.setEndValue(QPoint(target_x, titlebar_h))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start()
        self._data_anim = anim

    def _hide_data_panel(self):
        if hasattr(self, '_data_panel') and self._data_panel.isVisible():
            w = self._data_panel.width()
            anim = QPropertyAnimation(self._data_panel, b"pos")
            anim.setDuration(200)
            anim.setStartValue(self._data_panel.pos())
            anim.setEndValue(QPoint(-w, self._data_panel.y()))
            anim.setEasingCurve(QEasingCurve.InCubic)
            anim.finished.connect(self._data_panel.hide)
            anim.start()
            self._data_anim = anim

    def _create_data_panel(self):
        """创建数据仪表盘面板 — 现代简洁设计"""
        t = theme()
        panel = QWidget(self)
        panel.setObjectName("dataPanel")
        panel.setFixedWidth(420)

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 标题栏
        header = QWidget()
        header.setFixedHeight(44)
        header.setStyleSheet(f"background:{t.header_bg};")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 0, 10, 0)
        title = QLabel("◆ 数据仪表盘")
        title.setFont(sans_font(13))
        title.setStyleSheet(f"color:{t.neon_cyan};background:transparent;font-weight:700;")
        hlay.addWidget(title)
        hlay.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(32, 32)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(f"color:{t.text_secondary};background:transparent;border:none;border-radius:8px;")
        close_btn.clicked.connect(self._hide_data_panel)
        hlay.addWidget(close_btn)
        layout.addWidget(header)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0{t.neon_cyan},stop:1 transparent);border:none;")
        layout.addWidget(div)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"""
            QScrollArea{{background:{t.bg_gradient_start};border:none;}}
            QScrollBar:vertical{{background:transparent;width:4px;margin:0;}}
            QScrollBar::handle:vertical{{background:{color_alpha(t.neon_cyan,25)};border-radius:2px;min-height:30px;}}
            QScrollBar::handle:vertical:hover{{background:{color_alpha(t.neon_cyan,45)};}}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{{height:0;border:none;background:none;}}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{{background:none;}}
        """)
        scroll_widget = QWidget()
        scroll_widget.setStyleSheet("background:transparent;")
        self._data_content_layout = QVBoxLayout(scroll_widget)
        self._data_content_layout.setContentsMargins(14, 14, 14, 14)
        self._data_content_layout.setSpacing(10)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll, 1)

        panel.setStyleSheet(f"QWidget#dataPanel{{background:{t.bg_gradient_start};border-right:1px solid {t.border};}}")
        self._data_panel = panel
        panel.hide()

    def _refresh_data_panel(self):
        if not hasattr(self, '_data_content_layout'):
            return
        while self._data_content_layout.count():
            item = self._data_content_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        t = theme()
        persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        if not persona:
            lbl = QLabel("请先选择一个人设")
            lbl.setFont(sans_font(12))
            lbl.setStyleSheet(f"color:{t.text_hint};background:transparent;")
            self._data_content_layout.addWidget(lbl)
            self._data_content_layout.addStretch()
            return

        # 获取角色主题色
        info = self._PERSONA_INFO.get(persona, {})
        accent = info.get("color", t.neon_cyan)

        # 数据卡片列表（每张卡片的 data 方法如果失败就跳过）
        cards_data = []

        # 关系状态
        try:
            rel = self.chat_manager._get_relationship(persona)
            stage = rel.get_stage()
            sn = {"stranger":"陌生人","acquaintance":"认识中","friend":"朋友","close":"好朋友","bestie":"无话不谈"}
            cards_data.append(("关系状态", [
                f"阶段  {sn.get(stage, stage)}",
                f"亲密度  {rel.intimacy:.0f} / 100",
                f"信任度  {rel.trust:.0f} / 100",
                f"默契度  {rel.chemistry:.0f} / 100",
            ], accent))
        except Exception:
            pass

        # 本周数据
        try:
            dashboard = self.chat_manager._get_dashboard(persona)
            s = dashboard.get_summary()
            cards_data.append(("本周统计", [
                f"对话  {s.get('week_exchanges', 0)} 轮",
                f"情感  {s.get('top_emotion', '中性')}",
                f"质量  {s.get('avg_quality', 0):.2f}",
            ], accent))
        except Exception:
            pass

        # 聊天节奏
        try:
            rhythm = self.chat_manager._get_rhythm_analyzer(persona)
            a = rhythm.get_analysis()
            if a.get("status") != "数据不足":
                cards_data.append(("聊天节奏", [
                    f"活跃时段  {a.get('peak_hour', '未知')}",
                    f"类型  {a.get('chat_habit', '未知')}",
                    f"日均  {a.get('avg_daily_messages', 0)} 轮",
                ], accent))
        except Exception:
            pass

        # 里程碑
        try:
            ms = self.chat_manager._get_milestone_service(persona)
            unlocked = ms.get_unlocked()
            icons = " ".join([m["icon"] for m in unlocked]) if unlocked else "暂无"
            cards_data.append(("里程碑", [f"已解锁 {len(unlocked)} 个  {icons}"], accent))
        except Exception:
            pass

        # 用户画像
        try:
            profile = self.chat_manager._get_user_profile(persona)
            pt = profile.get_profile_text()
            if pt:
                # 提取所有非空行，去掉标题行和前缀符号
                raw_lines = [l.strip() for l in pt.split("\n") if l.strip()]
                lines = []
                for l in raw_lines:
                    # 跳过纯标题行
                    if l.startswith("#"):
                        continue
                    # 去掉列表前缀
                    clean = l.lstrip("- *>◆◇").strip()
                    if clean and len(clean) > 1:
                        lines.append(clean)
                if lines:
                    cards_data.append(("用户画像", lines[:5], accent))
        except Exception:
            pass

        # 人格进化
        try:
            evo = self.chat_manager._get_persona_evolution(persona)
            report = evo.get_evolution_report()
            if "数据不足" not in report:
                lines = [l for l in report.split("\n") if any(l.startswith(k) for k in ["怼人","关心","关系"])][:3]
                if lines:
                    cards_data.append(("人格进化", lines, accent))
        except Exception:
            pass

        # 书签
        try:
            from src.services.bookmark_service import BookmarkService
            bm = BookmarkService(persona)
            stats = bm.get_stats()
            if stats.get('total', 0) > 0:
                cards_data.append(("书签收藏", [f"已收藏 {stats['total']} 条"], accent))
        except Exception:
            pass

        # 渲染所有卡片
        for title, items, accent in cards_data:
            self._data_content_layout.addWidget(self._make_data_card(title, items, accent))

        self._data_content_layout.addStretch()

    def _make_data_card(self, title: str, items: list, accent: str) -> QWidget:
        """创建数据卡片 — 现代条形风格"""
        t = theme()
        card = QFrame()
        card.setStyleSheet(f"""
            QFrame {{
                background: {t.bg_card};
                border: 1px solid {t.border};
                border-left: 3px solid {accent};
                border-radius: 0px;
            }}
        """)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(4)

        title_lbl = QLabel(title)
        title_lbl.setFont(sans_font(8))
        title_lbl.setStyleSheet(f"color:{accent};background:transparent;font-weight:700;")
        layout.addWidget(title_lbl)

        for line in items:
            item_lbl = QLabel(line)
            item_lbl.setFont(sans_font(7))
            item_lbl.setStyleSheet(f"color:{t.text_primary};background:transparent;")
            item_lbl.setWordWrap(True)
            layout.addWidget(item_lbl)

        return card

    # ── 霓虹边框呼吸动画 ─────────────────────────────

    def _tick_glow(self):
        self._glow_phase += 0.05
        self._glow_intensity = (math.sin(self._glow_phase) + 1) / 2
        self.update()

    def paintEvent(self, event):
        """绘制霓虹边框呼吸发光（拖拽时简化绘制）"""
        super().paintEvent(event)
        t = theme()
        if not t.scanline_enabled:
            return

        central = self.centralWidget()
        if not central:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        geo = central.geometry()
        x, y, w, h = geo.x(), geo.y(), geo.width(), geo.height()

        glow_alpha = int(20 + 50 * getattr(self, '_glow_intensity', 0.5))
        border_color = QColor(t.neon_cyan)
        border_color.setAlpha(glow_alpha)

        pen = QPen(border_color, 2)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(x, y, w - 1, h - 1, 8, 8)

        # 外发光层 — 拖拽时只画1层，静止时画5层
        layers = 1 if getattr(self, '_is_dragging', False) else 5
        for i in range(layers):
            glow_color = QColor(t.neon_cyan)
            glow_color.setAlpha(max(0, glow_alpha - i * 12))
            pen = QPen(glow_color, 1)
            p.setPen(pen)
            p.drawRoundedRect(x - i - 1, y - i - 1, w + i * 2 + 1, h + i * 2 + 1, 8 + i, 8 + i)

        p.end()

    # ── 信号连接 ──────────────────────────────────────

    def connect_signals(self):
        self.chat_view.message_sent.connect(self._handle_user_message)
        self.chat_view.image_sent.connect(self._handle_image_message)
        self.chat_view.stop_requested.connect(self._handle_stop)
        self.chat_view.call_toggled.connect(self._handle_call_toggle)
        self.chat_view.voice_toggled.connect(self._handle_voice_toggle)
        self.chat_view.speak_stop_requested.connect(self.voice_service.stop_speaking)
        self.chat_view.wechat_toggled.connect(self._handle_wechat_toggle)
        self.chat_view.wechat_revoke_requested.connect(self._handle_wechat_revoke)
        self.theme_changed.connect(self._propagate_theme)

    def _propagate_theme(self, theme_name):
        """广播主题变化到所有子组件"""
        self.settings_panel.apply_theme()
        t = theme()
        self._titlebar.setStyleSheet(get_titlebar_style())
        self._sidebar.setStyleSheet("")   # 样式交给 glass_qss(契约 #GlassRail)
        self.setStyleSheet(f"""
            QMainWindow {{ background: transparent; }}
            QWidget#centralWidget {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 {t.bg_gradient_start}, stop:1 {t.bg_gradient_end});
                border: 1px solid {t.border};
                border-radius: 8px;
            }}
        """)
        # 主题变化时销毁角色面板，下次打开时重建
        if hasattr(self, '_persona_panel'):
            self._persona_panel.hide()
            self._persona_panel.deleteLater()
            del self._persona_panel
        # 图标栏样式由 glass_qss 的 #GlassRail* 契约提供, 无需逐个下发按钮样式;
        # 但要重刷整棵树, 否则 QSS 不会按新令牌重新解析(见 glass_decor.apply_glass)
        from .glass_decor import apply_glass
        apply_glass(self._sidebar)

        # 更新角色头部样式
        if hasattr(self, '_persona_header') and self._persona_header.isVisible():
            self._persona_header.setStyleSheet(f"""
                QWidget#personaHeader {{
                    background: {t.header_bg};
                    border-bottom: 1px solid {t.divider};
                }}
            """)
            self._header_name.setStyleSheet(f"color: {t.text_primary}; background: transparent; border: none; font-weight: 700;")
            self._header_desc.setStyleSheet(f"color: {t.text_secondary}; background: transparent; border: none;")
            if hasattr(self, '_header_tagline'):
                self._header_tagline.setStyleSheet(f"color: {t.text_hint}; background: transparent; border: none; font-style: italic;")

    # ── 消息处理 ──────────────────────────────────────

    def _handle_user_message(self, text):
        import asyncio
        asyncio.ensure_future(self._async_handle_message(text))

    def _handle_image_message(self, text: str, image_base64: str):
        """处理带图片的消息"""
        import asyncio
        asyncio.ensure_future(self._async_handle_image_message(text, image_base64))

    def _check_proactive(self):
        """定时检查是否需要主动发消息"""
        try:
            result = self.chat_manager.check_proactive()
            if result and result.get("content"):
                self.chat_view.display_ai_response(result["content"])
                from ..models.chat_message import ChatMessage
                msg = ChatMessage(
                    role="assistant",
                    content=result["content"],
                    metadata={"proactive": True, "type": result.get("type", "")}
                )
                if self.chat_manager.current_session:
                    self.chat_manager.current_session.add_message(msg)
                    self.chat_manager.storage.add_message(self.chat_manager.current_session.id, msg)
        except Exception as e:
            print(f"[MainWindow] 主动消息检查失败: {e}")

    def _db_health_check(self):
        """启动时数据库健康检查"""
        try:
            from ..utils.logger import get_logger
            logger = get_logger(__name__)
            storage = self.chat_manager.storage

            check = storage.check_integrity()
            if not check["ok"]:
                logger.warning(f"数据库异常: {check['issues']}")
                # 尝试修复
                storage.repair_if_corrupt()
            else:
                logger.info(f"数据库健康: {check['size_mb']}MB, {len(check.get('tables', []))}表")

            # 每周自动 VACUUM（检查上次 VACUUM 时间）
            import json
            from ..utils.path_utils import project_root
            state_path = project_root() / "data" / "cache" / "db_state.json"
            last_vacuum = None
            if state_path.exists():
                try:
                    with open(state_path, "r") as f:
                        last_vacuum = json.load(f).get("last_vacuum")
                except Exception:
                    pass

            from datetime import datetime, timedelta
            needs_vacuum = True
            if last_vacuum:
                try:
                    lv = datetime.fromisoformat(last_vacuum)
                    if (datetime.now() - lv).days < 7:
                        needs_vacuum = False
                except Exception:
                    pass

            if needs_vacuum and check["ok"]:
                def _do_vacuum():
                    try:
                        storage.vacuum()
                        state_path.parent.mkdir(parents=True, exist_ok=True)
                        with open(state_path, "w") as f:
                            json.dump({"last_vacuum": datetime.now().isoformat()}, f)
                    except Exception:
                        pass
                import threading
                threading.Thread(target=_do_vacuum, daemon=True).start()

        except Exception:
            pass

    def _update_realtime_info(self):
        """更新实时信息（天气/热梗/节日）"""
        import asyncio
        try:
            from ..services.realtime_info import get_realtime_service
            rt = get_realtime_service()
            # 使用主事件循环运行异步更新
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(rt.update_all())
            else:
                loop.run_until_complete(rt.update_all())
        except Exception as e:
            from ..utils.logger import get_logger
            logger = get_logger(__name__)
            logger.debug(f"实时信息更新失败: {e}")

    def _check_wechat_sync(self):
        """定时从 SQLite 检查微信端写入的新消息（双向同步）

        使用消息 (timestamp, role, content) 三元组去重，避免位置索引不同步导致重复。
        优先以数据库为准——数据库有但内存没有的消息才追加到UI。
        """
        try:
            if not self.chat_manager.current_session:
                return
            session_id = self.chat_manager.current_session.id
            db_session = self.chat_manager.storage.load_session(session_id)
            if not db_session or not db_session.messages:
                return

            mem_msgs = self.chat_manager.current_session.messages
            db_msgs = db_session.messages

            # 构建内存消息的去重集合 (timestamp, role, content)
            mem_keys = set()
            for m in mem_msgs:
                ts = m.timestamp.isoformat() if hasattr(m.timestamp, 'isoformat') else str(m.timestamp)
                mem_keys.add((ts, m.role, m.content))

            # 只追加数据库中存在但内存中没有的消息
            new_appended = False
            for db_msg in db_msgs:
                ts = db_msg.timestamp.isoformat() if hasattr(db_msg.timestamp, 'isoformat') else str(db_msg.timestamp)
                key = (ts, db_msg.role, db_msg.content)
                if key not in mem_keys:
                    self.chat_manager.current_session.messages.append(db_msg)
                    self.chat_view._add_message(db_msg.role, db_msg.content,
                                                db_session.persona_id,
                                                getattr(db_msg, 'timestamp', None))
                    mem_keys.add(key)
                    new_appended = True

            # 更新会话时间戳
            if new_appended:
                self.chat_manager.current_session.updated_at = db_session.updated_at

        except Exception:
            pass

    async def _async_handle_image_message(self, text: str, image_base64: str):
        """处理图片消息 — 先用视觉服务理解图片，再生成回复"""
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)

        # 先保存图片描述
        image_desc = ""
        try:
            from ..services.vision_service import describe_image_base64
            image_desc = describe_image_base64(
                image_base64,
                self.chat_manager._get_config().config.deepseek_model if self.chat_manager else "",
            )
        except Exception as e:
            logger.warning(f"图片识别失败: {e}")

        # 构建包含图片描述的消息
        full_text = text or "[图片]"
        if image_desc:
            full_text += f"\n\n[系统: 用户发送了一张图片，内容是: {image_desc}]"

        # 发送给 AI
        self.chat_manager.add_user_message(full_text)
        try:
            response = await self.chat_manager.get_ai_response()
            if response and response.content:
                self.chat_view.display_ai_response(response.content)
                self._maybe_speak(response.content)
                self._update_pet_emotion(response.content)
            else:
                self.chat_view.display_ai_response("[无回复 — 请检查API配置]")
        except Exception as e:
            logger.error(f"图片消息处理失败: {e}")
            self.chat_view.display_ai_response(f"[错误] {e}")

    async def _async_handle_message(self, text):
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        self.chat_manager.add_user_message(text)
        try:
            response = await self.chat_manager.get_ai_response()

            if response and response.content:
                self.chat_view.display_ai_response(response.content)
                self._maybe_speak(response.content)
                self._update_pet_emotion(response.content)
            else:
                self.chat_view.display_ai_response("[无回复 — 请检查API配置]")

            # 里程碑通知
            try:
                milestones = self.chat_manager.pop_pending_milestones()
                for ms in milestones:
                    self.chat_view._add_milestone_notification(ms)
            except Exception:
                pass

        except asyncio.TimeoutError:
            self.chat_view.display_stream_end()
            logger.warning("API 请求超时 (60s)")
            self.chat_view.display_ai_response("[请求超时 — 请检查网络和API配置]")
            Toast.error(self, "API 请求超时")
        except Exception as e:
            self.chat_view.display_stream_end()
            import traceback
            logger.error(f"API 调用失败: {traceback.format_exc()}")
            self.chat_view.display_ai_response(f"[API错误] {type(e).__name__}: {e}")
            Toast.error(self, f"API 错误: {type(e).__name__}")

    def _handle_stop(self):
        try:
            from ..core.local_llm_queue import LocalLLMQueue
            q = LocalLLMQueue.get_instance_sync()
            if q:
                q.stop()
        except Exception:
            pass

    def _handle_call_toggle(self):
        if self.chat_view.call_state == CallState.IDLE:
            self.chat_view.set_call_state(CallState.LISTENING)
            self.voice_service.start_recording(call_mode=True)
        else:
            self.chat_view.set_call_state(CallState.IDLE)
            self.voice_service.stop_recording()

    def _handle_voice_toggle(self, checked):
        if checked:
            self.voice_service.start_recording(call_mode=False)
        else:
            self.voice_service.stop_recording()

    def _on_voice_recognized(self, text):
        if text and text.strip():
            self._handle_user_message(text.strip())

    def _on_voice_error(self, msg):
        Toast.error(self, msg)

    def _on_speaking_status(self, active: bool):
        """朗读状态 → 通话区状态标签(朗读中可点击停止)"""
        try:
            if active:
                self.chat_view.set_call_state(CallState.SPEAKING)
            elif self.chat_view.call_state == CallState.SPEAKING:
                self.chat_view.set_call_state(CallState.IDLE)
        except Exception:
            pass

    def _maybe_speak(self, text):
        try:
            cfg = self.config_manager.config
            if not (cfg.tts_enabled and cfg.auto_speak):
                return
            if not text or text.startswith("["):
                return
            persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
            self.voice_service.speak(text, persona)
        except Exception:
            pass

    def _update_pet_emotion(self, text):
        try:
            if not hasattr(self, 'pet_overlay') or not text:
                return
            mapping = {
                "开心": "happy", "高兴": "happy", "得意": "smug", "兴奋": "happy",
                "生气": "angry", "愤怒": "angry", "伤心": "sad", "悲伤": "sad", "难过": "sad",
                "惊讶": "surprised", "震惊": "surprised", "思考": "thinking", "困惑": "thinking",
                "害羞": "shy", "爱": "love", "喜欢": "love",
            }
            for tag, emotion in mapping.items():
                if f"({tag})" in text or f"（{tag}）" in text:
                    self.pet_overlay.set_emotion(emotion)
                    return
        except Exception:
            pass

    def _on_pet_clicked(self):
        try:
            if hasattr(self, 'pet_engine'):
                self.pet_engine.interact()
        except Exception:
            pass

    def _tick_pet(self):
        try:
            if not hasattr(self, 'pet_engine'):
                return
            state = self.pet_engine.update()
            if state.get("behavior") == "talk":
                Toast.info(self, state.get("desc", ""))
        except Exception:
            pass

    # ── 微信桥接（委托给 WeChatController）──

    def _handle_wechat_toggle(self):
        if self.chat_view.wechat_btn.isChecked():
            persona_name = "银狼"
            if self.chat_manager.current_session:
                persona_name = self.chat_manager.current_session.persona_id
            self._wechat_ctrl.start(persona_name)
        else:
            self._wechat_ctrl.stop()

    def _handle_wechat_revoke(self):
        """退出微信登录——清除 token，下次需要重新扫码"""
        if self._wechat_ctrl.is_running:
            self.chat_view.wechat_btn.setChecked(False)
        self._wechat_ctrl.revoke()
        Toast.info(self, "微信已退出登录")

    def _update_persona_ui(self, persona_name):
        self._persona_label.setText(f"// {persona_name}")
        self.chat_view._current_persona = persona_name
        self._update_persona_header(persona_name)
        # P2-3c: 令牌层角色专属色跟随; 未命中会回落默认角色并在 styles 里记 debug
        set_persona_accent(persona_name)
        if hasattr(self, 'settings_panel') and self.settings_panel.is_expanded:
            self.settings_panel.apply_theme()
        # 桌面宠物同步人设
        if hasattr(self, 'pet_overlay'):
            self.pet_overlay.set_persona(persona_name)
        if hasattr(self, 'pet_engine'):
            self.pet_engine.set_persona(persona_name)

    def _update_status(self):
        try:
            from ..core.local_llm_queue import LocalLLMQueue
            q = LocalLLMQueue.get_instance_sync()
            if q and q.is_loaded():
                self.status_dot.set_status("ready")
                self.status_dot.setToolTip("模型状态：已就绪 ✓")
            else:
                self.status_dot.set_status("error")
                self.status_dot.setToolTip("模型状态：未加载 ✗")
        except Exception:
            self.status_dot.set_status("error")
            self.status_dot.setToolTip("模型状态：检测失败 ✗")

    def _check_api_health(self):
        """启动时检查 API 连通性（后台线程，不阻塞 UI）"""
        import threading
        from ..utils.logger import get_logger
        logger = get_logger(__name__)

        def _check():
            try:
                provider = self.api_client._resolve_provider()
                available = self.api_client.is_available(provider)
                if available:
                    logger.info(f"API 健康检查通过: {provider.value}")
                    # 测试实际连接
                    import asyncio
                    loop = asyncio.new_event_loop()
                    try:
                        ok = loop.run_until_complete(self.api_client.test_connection(provider))
                        if ok:
                            self.status_dot.set_status("ready")
                            self.status_dot.setToolTip(f"API 状态：{provider.value} 已就绪 ✓")
                        else:
                            self.status_dot.set_status("error")
                            self.status_dot.setToolTip(f"API 状态：{provider.value} 连接失败 ✗")
                    finally:
                        loop.close()
                else:
                    logger.warning(f"API 不可用: {provider.value}")
                    self.status_dot.set_status("error")
                    self.status_dot.setToolTip(f"API 状态：{provider.value} 未配置 ✗")
            except Exception as e:
                logger.warning(f"API 健康检查失败: {e}")
                self.status_dot.set_status("error")
                self.status_dot.setToolTip(f"API 状态：检查失败 ✗")

        threading.Thread(target=_check, daemon=True).start()

    # ── 图标和托盘 ────────────────────────────────────

    def set_window_icon(self):
        ico = str(project_root() / "assets" / "icon.ico")
        if os.path.exists(ico):
            self.setWindowIcon(QIcon(ico))

    def init_tray(self):
        self.tray_icon = QSystemTrayIcon(self)
        ico = str(project_root() / "assets" / "icon.ico")
        if os.path.exists(ico):
            self.tray_icon.setIcon(QIcon(ico))
        self.tray_icon.setToolTip("PURESIS")

        menu = QMenu()
        menu.setStyleSheet(get_menu_style())
        menu.addAction("显示", self.show_and_raise)
        menu.addSeparator()
        menu.addAction("退出", QApplication.quit)
        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.show_and_raise()

    def show_and_raise(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        """关闭时保存会话、停止微信桥接并弹出确认对话框"""
        # 保存当前会话和状态
        if self.chat_manager.current_session:
            self.chat_manager.storage.save_session(self.chat_manager.current_session)
            self.config_manager.set("state.last_persona", self.chat_manager.current_session.persona_id)
            self.config_manager.set("state.last_session_id", self.chat_manager.current_session.id)
        if hasattr(self, '_wechat_ctrl'):
            self._wechat_ctrl.stop()
        t = theme()
        dialog = QMessageBox(self)
        dialog.setWindowTitle("退出确认")
        dialog.setText("您希望如何处理？")
        dialog.setInformativeText("隐藏到托盘：程序继续在后台运行\n退出程序：完全关闭应用")
        dialog.setIcon(QMessageBox.Question)

        # 自定义按钮
        tray_btn = dialog.addButton("隐藏到托盘", QMessageBox.AcceptRole)
        exit_btn = dialog.addButton("退出程序", QMessageBox.DestructiveRole)
        cancel_btn = dialog.addButton("取消", QMessageBox.RejectRole)

        # 设置按钮样式
        dialog.setStyleSheet(f"""
            QMessageBox {{
                background: {t.bg_card};
                color: {t.text_primary};
            }}
            QLabel {{
                color: {t.text_primary};
                background: transparent;
            }}
            QPushButton {{
                background: {t.bg_hover};
                color: {t.text_primary};
                border: 1px solid {t.border};
                border-radius: 6px;
                padding: 8px 20px;
                min-width: 80px;
            }}
            QPushButton:hover {{
                border-color: {t.neon_cyan};
                color: {t.neon_cyan};
            }}
        """)

        dialog.exec_()
        clicked = dialog.clickedButton()

        if clicked == tray_btn:
            self.hide()
            event.ignore()
        elif clicked == exit_btn:
            event.accept()
        else:
            event.ignore()

    # ── 主题应用 ──────────────────────────────────────

    def apply_theme(self):
        t = theme()
        set_theme("day" if self.config_manager.config.theme == "light" else "night")
        t = theme()
        self.setStyleSheet(f"""
            QMainWindow {{ background: transparent; }}
            QWidget#centralWidget {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 {t.bg_gradient_start}, stop:1 {t.bg_gradient_end});
                border: 1px solid {t.border};
                border-radius: 8px;
            }}
        """)
        # 应用字体大小
        from .styles import apply_font_size
        apply_font_size(self.config_manager.config.font_size)
        # 刷新聊天界面
        if hasattr(self, 'chat_view'):
            self.chat_view._messages_loaded = False
            self.chat_view.clear_messages()
            self.chat_view.load_messages()
