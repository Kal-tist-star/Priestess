"""主窗口 V4 — 深度赛博朋克银狼风格

布局：侧边栏导航 + 聊天区 + 浮动设置面板
特效：粒子背景 + 霓虹呼吸边框 + 六边形底纹
"""

import os
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QApplication,
    QSystemTrayIcon, QMenu, QMessageBox, QFrame, QGraphicsOpacityEffect,
    QScrollArea,
)
from PyQt6.QtCore import (
    Qt, QTimer, pyqtSignal, QPropertyAnimation, QEasingCurve, QSize, QEvent,
)
from PyQt6.QtGui import (
    QIcon, QPixmap, QPalette, QColor, QShortcut, QKeySequence,
)

from .styles import (
    theme, apply_px_font, set_theme, get_menu_style,
    get_titlebar_style, get_persona_header_style, get_persona_header_text_styles,
    color_alpha, set_persona_accent,
    resolved_tokens,
)
from .layout_breakpoints import RAIL_WIDTH
from .sw_decor import NeonDivider, StatusDot, ParticleSystem, NeonBadge
from .icons import IconProvider
from .dpi import scale_pixmap, circular_pixmap
from .toast import Toast
from .chat_view import ChatView, CallState
from .settings_panel import SettingsPanel
from ..models.config import ConfigManager
from ..models.persona import PersonaManager
from ..core.api_client import APIClient
from ..core.chat_manager import ChatManager
from ..services.notification_service import NotificationService
from ..utils.path_utils import data_root, project_root
from .history_panel import HistoryPanelMixin

# 图标栏图标的原生绘制尺寸。必须与按钮的 setIconSize 同源 —— P3A-3 质量审查实测:
# _reset_nav_except 曾硬写 instance(24) 而按钮是 20, 于是首次点任意导航键, 三个
# 图标全被换成"24px 画好再缩到 20"的另一套位图(6 key×2 态×2 模式全部不同),
# 描边立刻变粗变糊。
#
# 附带代价(P3A-6 终审 C4, 现状已订正为 20 ↔ 18, 不再是 20↔24): IconProvider.instance()
# 是**单例置换**语义(`if _instance is None or _instance._size != size: 重建`), 所以
# 尺寸不一致时不是"两套 provider 并存", 而是**后开的那处把前一处整个换掉**: 开一次
# 历史抽屉(18px)就把 Rail 的 20px provider 丢掉, 回到 Rail 再重建一次、缓存全清。
# 所以尺寸只该有两处来源 —— 本常量与 history_panel.HISTORY_HEADER_ICON_PX ——
# 且各处图标按钮都必须与自己那次 instance() 的尺寸同源(测试用 availableSizes() 钉住)。
RAIL_ICON_PX = 20

# 角色切换过渡的两段(spec §8.1)。提成具名常量不为别的, 只为门禁能"拨动常量看消费方
# 跟不跟" —— 仓规不许断字面量形式: 值与硬写逐字节相同时, 比对分辨不出来。
PERSONA_FADE_OUT_MS = 100
PERSONA_FADE_IN_MS = 180
# spec §8.1 记录的**总预算**。故意不写成上面两项之和 —— 那样它只能跟着一起漂,
# 拦不住"往这条路径上再加第三段"(门禁 test_persona_switch_animation_stays_within_budget)。
PERSONA_FADE_BUDGET_MS = 280


def _resolve_persona_accent(persona_name: str, mode: str) -> str:
    """**指定角色**的主色(按模式折叠) —— 卡片这类"每个角色各一张"的地方用它

    与 `styles.resolved_tokens()["primary"]` 的区别: 后者是**当前**角色的色, 拿它
    画所有卡片会让四张卡同色。浅色档必须走同一条折叠(resolve 内部取
    light_primary), 否则浅底上会用了深色档的主色。
    """
    from .design_tokens import resolve
    return resolve(persona_name, mode)["primary"]


class MainWindow(HistoryPanelMixin, QMainWindow):
    """主窗口 — 侧边栏 + 聊天区 + 浮动面板 + 粒子背景 + 霓虹呼吸边框"""

    theme_changed = pyqtSignal(str)
    _wechat_status_signal = pyqtSignal(str, str)

    def __init__(self, hardware_info=None):
        super().__init__()
        self._hardware_info = hardware_info
        self._drag_pos = None
        self._is_dragging = False
        # 三只抽屉的遮罩(挂在 host 上, 不是挂在抽屉上) —— 供 eventFilter 认领点击
        self._drawer_backdrops = set()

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
        # 窗口宽度档位(spec §4.2); init_ui 里的 setGeometry 之后取才是真宽度
        from .layout_breakpoints import layout_mode
        self._layout_mode = layout_mode(self.width())
        # 转达给输入行工具组(P3C-4): 档位的**唯一**驱动源是这里 —— chat_view 不监听
        # 自己的 resize(宽窄只由窗口像素宽决定, 两侧各算一次就是两套真相)。
        # 构造期这一发是必须的: 窗口若一开始就是窄档(测试/未来的下界调整), 不转达
        # 就没人会调 _relayout_tools, 六个键会一直全显示。宽/中档下它是纯空转
        # (六个键本来就在显示) —— 空转是刻意的, 见 _relayout_tools 里 ensurePolished
        # 那段: 此刻的令牌层还停在 light, 谁在这时被拨过谁就会把浅色样式带进 show。
        self.chat_view._relayout_tools(self._layout_mode)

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

        # 启动玻璃接线: _create_sidebar 阶段令牌层尚未初始化(角色/模式在 __init__
        # 末尾才设), 所以 Rail 的 #GlassRail* 样式必须在这里补一次; 否则要等用户
        # 切一次主题才出现(P3A-3 实测 _sidebar.styleSheet() 启动后为 '')
        self._refresh_rail()

        # 桌面宠物（桌宠）
        from .desktop_overlay import DesktopOverlay
        _p = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else "银狼"
        self.pet_overlay = DesktopOverlay(persona=_p)
        self.pet_overlay.double_clicked.connect(self.show_and_raise)
        # 换装偏好: 菜单里选的那一档由浮层发信号, 这里落盘(浮层不碰配置 —— 与
        # double_clicked 同形); 再把它推回去, 于是下次启动还是那一套。
        self.pet_overlay.outfit_changed.connect(self._on_outfit_changed)
        self._restore_pet_outfit()
        self.pet_overlay.show()
        # 输入行的宠物键必须**如实**反映浮层现状(P3C-4): 这里是浮层唯一被显示的地方
        # (桌宠右键菜单只有"隐藏"), 所以启动态 = 已显示 = 键已勾选。不这么设的话,
        # 第一次点它是"勾上但什么都没发生"(setVisible(True) 打不开已经开着的浮层),
        # 用户得点两下才关得掉。
        self.chat_view.pet_btn.setChecked(True)

        # 桌宠行为引擎
        from ..services.desktop_pet import DesktopPet
        self.pet_engine = DesktopPet(persona=_p)
        self.pet_overlay.clicked.connect(self._on_pet_clicked)
        self._pet_timer = QTimer(self)
        self._pet_timer.timeout.connect(self._tick_pet)
        self._pet_timer.start(5000)

        # 霓虹边框呼吸动画已于 P5-T5 摘除绘制(paintEvent 从未画过); 其 50ms
        # 空转定时器(主窗 20Hz 无意义重绘)于 2026-09-21 整组移除 —— 渲染路径
        # 不读这些变量, 移除逐像素等价(复活由 test_no_glow_ghost 拦截)。

        # API 健康检查（延迟执行，不阻塞 UI）
        QTimer.singleShot(2000, self._check_api_health)

        # 自动连接微信（延迟 3 秒，不阻塞启动）
        QTimer.singleShot(3000, self._auto_start_wechat)

        # QQ 桥接（B2）。配置里 enabled=false 时 build_bridge 返回 None，
        # 一个套接字都不建、一个文件都不写 —— 零副作用靠"没东西可调"保证。
        QTimer.singleShot(3500, self._auto_start_qq_bridge)

        # 生活时钟（A 线 P1）。排在 QQ 桥接之后：补算要调 LLM，别跟启动期的
        # 网络活抢带宽；更要紧的是**先让界面出来**，她"这几天干了什么"晚 5 秒
        # 知道完全没关系，但启动卡住一秒都看得见。
        QTimer.singleShot(5000, self._start_life_clock)

    def _auto_start_wechat(self):
        """启动时自动连接微信"""
        try:
            if not self._wechat_ctrl.is_running:
                # setChecked(True) 会触发 toggled 信号 → _handle_wechat_toggle → start()
                # 不需要再直接调用 start()，否则会启动两次
                self.chat_view.wechat_btn.setChecked(True)
        except Exception:
            pass

    def _auto_start_qq_bridge(self):
        """启动 QQ 桥接（NapCat 反向 WS）。B2.0 只收不发。

        失败一律吞掉：桥接起不来不该影响桌面端正常聊天 —— 她先能用最要紧，
        QQ 是附加通道。真实原因写日志。
        """
        try:
            import asyncio
            from ..services.qq_bridge import build_bridge
            bridge = build_bridge(self.config_manager, self.chat_manager)
            if bridge is None:
                return
            self._qq_bridge = bridge
            self._qq_last_connections = 0
            # B2.1: 发送器跟着桥一起建 —— 它要 outbox 与 settings, 单例挂窗口上,
            # 审核面板批准后由 _drain_qq_outbox 驱动它把话送出去
            try:
                from ..services.outbox import Outbox
                from ..services.qq_sender import QqSender
                self._qq_sender = QqSender(bridge, Outbox(self.chat_manager.storage),
                                           bridge.settings)
            except Exception:
                self._qq_sender = None
            asyncio.ensure_future(bridge.start())
            # B2.3: 同步器跟着桥一起建。桥没起来时它不启动（下面那一行
            # 才会 start 定时器），所以断线期不会有任何空转的网络动作。
            try:
                from ..services.qq_profile_sync import QqProfileSync, SYNC_INTERVAL_S
                persona = getattr(bridge.settings, "persona", "") or \
                    self._current_persona_name()
                self._qq_profile_sync = QqProfileSync(
                    bridge, self.chat_manager._get_persona_self(persona))
                self._qq_profile_timer.start(int(SYNC_INTERVAL_S * 1000))
            except Exception:
                self._qq_profile_sync = None
        except Exception as exc:
            self._qq_bridge = None
            try:
                import logging as _logging
                _logging.getLogger(__name__).warning("QQ 桥接启动失败: %s", exc)
            except Exception:
                pass

    def _sync_qq_profile(self):
        """每 30 秒推一次本地改动；每 5 分钟拉一次 QQ 侧状态记 drift。

        ``sync_once`` 在没改动时不发任何 action；``pull`` 读不到 ``get_user_status``
        时也只打一条 debug —— 每 30 秒一次日志会把真正的问题淹掉，所以拉取
        压到 5 分钟一次，且首次运行就拉（接口通不通，启动后 30 秒内可见）。
        """
        # B2.4：先看桥是不是刚从"断"变"通"，断了就把积压的 approved 补发。
        self._check_qq_reconnect()
        # L1：自动放行的行不会有人点审核面板 —— 每轮同步钟都让发送器
        # 扫一眼。没有 approved 行时 `claim_next` 立刻返回 None，开销只是
        # 一次 SQLite 查询。断着的时候 `_drain_qq_outbox` 自己会挡。
        self._drain_qq_outbox()
        sync = getattr(self, "_qq_profile_sync", None)
        if sync is None:
            return
        try:
            import asyncio
            asyncio.ensure_future(self._qq_sync_tick(sync))
        except Exception:
            pass

    async def _qq_sync_tick(self, sync):
        await sync.sync_once()
        self._qq_sync_rounds = getattr(self, "_qq_sync_rounds", 0) + 1
        if self._qq_sync_rounds % 10 == 1:
            await sync.pull()

    def _start_life_clock(self):
        """起生活时钟：先补算离线空白，再开 60 秒轮询。

        **两步的顺序不能反**：先 catch_up 再 start 定时器，否则定时器的第一次
        `due()` 会看见"上次是三天前"而立刻 tick 一条 —— 于是三天的空白被压成
        一条"刚才在打排位"，补算的白做了。
        """
        try:
            import asyncio
            from ..services.life_clock import LifeClock
            names = []
            try:
                names = [p.name for p in self.persona_manager.get_all_personas()]
            except Exception:
                names = []
            if not names:
                pid = getattr(self.chat_manager.current_session, "persona_id", None)
                names = [pid] if pid else ["银狼"]
            self._life_clocks = [LifeClock(self.chat_manager, n) for n in names]
            for clock in self._life_clocks:
                # catch_up 内部已吞掉 LLM 失败；这里再兜一层，生活推进失败
                # 不该弹出任何 UI（她"今天没动"比"桌面端报错"轻得多）
                asyncio.ensure_future(self._safe_catch_up(clock))
            self._life_timer.start(60000)
        except Exception as exc:
            self._life_clocks = []
            try:
                import logging as _logging
                _logging.getLogger(__name__).warning("生活时钟启动失败: %s", exc)
            except Exception:
                pass

    @staticmethod
    async def _safe_catch_up(clock):
        try:
            await clock.catch_up()
        except Exception:
            pass

    def _check_life_clocks(self):
        """60 秒一拍：到点的时钟各推进一步（没到点的一次 API 都不发）"""
        import asyncio
        for clock in list(getattr(self, "_life_clocks", []) or []):
            try:
                if not clock.due():
                    continue
                asyncio.ensure_future(self._safe_tick(clock))
            except Exception:
                continue

    @staticmethod
    async def _safe_tick(clock):
        try:
            await clock.tick()
        except Exception:
            pass

    def init_ui(self):
        self.setWindowTitle("PURESIS")
        self.setGeometry(80, 80, 1200, 750)
        self.setMinimumSize(900, 600)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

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

        # 角色色分隔线(条的下沿)。**必须留住引用**(P5-A): 它是自绘件且**没有定时器**,
        # 只在 resize/曝光时重画 —— 匿名件(原先的 addWidget(NeonDivider()))在切主题/
        # 切角色时想刷都刷不到, 那正是它"跟主题、不跟角色"的另一半原因。
        self._neon_divider = NeonDivider()
        main_layout.addWidget(self._neon_divider)

        # 角色装饰头部（切换人设时更新）
        self._persona_header = self._create_persona_header()
        main_layout.addWidget(self._persona_header)

        # 内容区：侧边栏 + 聊天区
        content = QWidget()
        content.setObjectName("mwContent")
        content.setStyleSheet("#mwContent { background: transparent; }")
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        # 侧边栏(图标栏) —— 右缘分隔线已由 #GlassRail 的 border-right 提供,
        # 再插一条 QFrame 就是双线(且那条还取色自旧 Theme)
        self._sidebar = self._create_sidebar()
        content_layout.addWidget(self._sidebar)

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

        # 生活时钟（60 秒问一次"到点没到"）。**不复用 _proactive_timer**：
        # 那个问的是"要不要说话"，这个问的是"时间到没到"。合并会让"她刚过完
        # 一件事，紧接着 5 分钟一次的主动检查就把新鲜事说出去"，跳过限流。
        # 这里只建表不启动 —— 真正的启动在 _start_life_clock（要先 catch_up）。
        self._life_timer = QTimer(self)
        self._life_timer.timeout.connect(self._check_life_clocks)
        self._life_clocks = []

        # 自我形象同步（B2.3）：把本地换的头像/签名/在线状态推去 QQ。
        # **只建表不启动** —— 桥接起不来时这个定时器没有目标，启动要等
        # `_auto_start_qq_bridge` 建好同步器，和 `_life_timer` 同一个理由。
        self._qq_profile_timer = QTimer(self)
        self._qq_profile_timer.timeout.connect(self._sync_qq_profile)
        self._qq_profile_sync = None
        self._qq_sync_rounds = 0
        # B2.4 断线对账：上一次看到的连接数。同步钟发现 0→1 时补发积压。
        self._qq_last_connections = 0

        # 实时信息更新定时器（每12小时）
        self._realtime_timer = QTimer(self)
        self._realtime_timer.timeout.connect(self._update_realtime_info)
        self._realtime_timer.start(12 * 3600 * 1000)
        # 启动后延迟 5 秒执行首次更新
        QTimer.singleShot(5000, self._update_realtime_info)

        # Ctrl+T 快捷键切换主题
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_T), self, self._toggle_theme)
        # Ctrl+H 快捷键切换历史 —— 必须走 _on_nav_history 而不是 btn.toggle():
        # QAbstractButton.toggle() 只发 toggled 不发 clicked, 旧写法按下去只会把
        # 按钮勾上, 抽屉根本不建、图标也还是 inactive 那份(_reset_nav_except 没跑)。
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_H), self,
                  lambda: self._on_nav_history(self._nav_buttons["history"]))
        # Ctrl+N 新建会话
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_N), self, self._new_session_from_sidebar)
        # Ctrl+F 搜索消息
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_F), self, self.chat_view._show_search)
        # Ctrl+K 快捷键参考
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_K), self, self._show_shortcut_panel)
        # Ctrl+P 角色切换 —— P3A-3 起 Rail 的角色入口是头像位(不再是 _nav_buttons["persona"],
        # 旧写法在新键集下会 KeyError), 直接走同一条路径: 开角色抽屉。
        # P3C-6 起是 **toggle**(计划决策 4): 旧版恒开, 抽屉开着时再按一次毫无反馈。
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_P), self, self._toggle_persona_drawer)
        # Ctrl+1..4 直切第 1..4 个角色 —— 顺序**只以 PersonaManager 的列表为准**
        # (与角色抽屉 _refresh_persona_list 同一个来源), 不硬编码角色名。
        # 与 Ctrl+P 的分工: Ctrl+P 是"把列表摆出来"(浏览), Ctrl+1..4 是"直接换人"
        # —— 落到 _on_persona_card_clicked 那条既有切换路, 反馈是现成的(标题栏 /
        # Rail 头像改色 + 淡入结束的"已切换到 X" toast); 抽屉那时若正开着,
        # _update_persona_ui 会照既有规则把它按新角色重开, 高亮跟着走。
        # 越界(列表短于 4 个)是空操作, 见 _switch_persona_by_index。
        # **四条显式写开**(不写成 for 循环): 键位要能被 AST 门禁直接扫到 ——
        # tests/test_chat_glass.py::test_shortcut_panel_entries_are_backed_... 按
        # "QShortcut 键位实参里的 Qt.Key_*"核面板条目, 循环里键名藏在 enumerate 的
        # 元组里(实参是变量 `digit`, 门禁扫不到); 顺带也免了 lambda 捕获循环变量。
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_1), self, lambda: self._switch_persona_by_index(0))
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_2), self, lambda: self._switch_persona_by_index(1))
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_3), self, lambda: self._switch_persona_by_index(2))
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_4), self, lambda: self._switch_persona_by_index(3))
        # Ctrl+Shift+Delete 清空聊天记录
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Modifier.SHIFT | Qt.Key.Key_Delete), self, self._clear_all_messages)
        # Ctrl+G 切换游戏模式 —— P3C-4 起 game_mode_button 是**输入行里的行内键**
        # (原先是不挂在任何布局里的隐藏代理键), 但取值路径不变: 它仍是 chat_view 的
        # 属性。这一行按 bound method 取(不带括号) → 属性改名/搬走就是启动期
        # AttributeError; 别顺手换成名字相近的 game_chat_btn(那只是游戏聊天标志)。
        # 结构由 tests/test_chat_glass.py::test_ctrl_g_points_at_a_live_inline_game_key
        # 钉住。
        QShortcut(QKeySequence(Qt.Modifier.CTRL | Qt.Key.Key_G), self, self.chat_view.game_mode_button.toggle)
        # Esc —— 朗读中中止朗读, 否则回聊天(收掉全部抽屉, 与点遮罩同一条路径)。
        # 分支在 _on_esc 里显式写(判 call_state), 不靠信号连接顺序碰运气。
        self._esc_shortcut = QShortcut(Qt.Key.Key_Escape, self, self._on_esc)

    def _create_titlebar(self):
        # 本函数**不再读旧 `Theme`**(P4-3 收口后条内色值的唯一出口是
        # get_titlebar_style()); 条底那处旧取色在 styles.py 里, 属 P5。
        bar = QWidget()
        bar.setFixedHeight(42)
        bar.setObjectName("titleBar")
        bar.setStyleSheet(get_titlebar_style())

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 0, 8, 0)
        layout.setSpacing(10)

        # Logo — 霓虹发光菱形
        # P4-3: 色由 get_titlebar_style() 的 #titleBarLogo 下发(角色色), 这里**不许**
        # 再挂内联表 —— 它离控件更近, 会压过条上那份(就近级联覆盖)。
        logo = QLabel("◆")
        logo.setObjectName("titleBarLogo")
        apply_px_font(logo, 13, "mono", bold=True)
        layout.addWidget(logo)

        # 标题
        # P4-3: 色与字距由 get_titlebar_style() 的 #titleBarTitle 下发;
        # **字重 2026-09-15 已挪到下面这行登记**(原先契约自己写 font-weight: 700,
        # 与本件登记的字号抢同一个 QFont —— 详见 get_titlebar_style 的 docstring)
        title = QLabel("PURESIS")
        title.setObjectName("titleBarTitle")
        apply_px_font(title, 12, "mono", bold=True)
        layout.addWidget(title)

        # 版本标签 —— 角色色徽记(P4-3 同 P4-2 的头部标签: 色走令牌层,
        # 且切角色/切主题都要重下发 —— set_color() 烘进控件**自己**的样式表,
        # 不落在 get_titlebar_style() 的覆盖范围里。重发在 _refresh_titlebar)
        self._titlebar_version_badge = NeonBadge("v4", resolved_tokens()["primary"])
        layout.addWidget(self._titlebar_version_badge)

        # 角色指示
        # P4-3: 色与 margin-left 由 get_titlebar_style() 的 #titleBarPersona 下发
        self._persona_label = QLabel("")
        self._persona_label.setObjectName("titleBarPersona")
        apply_px_font(self._persona_label, 9, "mono")
        layout.addWidget(self._persona_label)

        # 模型状态指示灯（标题栏内）
        self.status_dot = StatusDot()
        self.status_dot.setToolTip("模型状态：等待加载...")
        layout.addWidget(self.status_dot)

        # 微信连接状态
        # 色由条下发(get_titlebar_style() 的 [wxState="..."] 那组规则), 运行期
        # WeChatController 只改 **wxState 属性**、不再写样式表 —— 所以它**全程**
        # 跟条走, 切主题/切角色都自动跟上。(改前是 9 处硬编码色覆写本控件,
        # 那份已在 P4 微信批次收口, 见 wechat_controller.py 模块 docstring。)
        self._wechat_status = QLabel("")
        self._wechat_status.setObjectName("titleBarWechat")
        apply_px_font(self._wechat_status, 9, "mono")
        layout.addWidget(self._wechat_status)

        layout.addStretch()

        # 标题栏按钮 —— 基色与各 hover 色都在 get_titlebar_style() 里按 objectName
        # 分发(P4-3)。原先三只共用一段内联表、只有 hover 色不同, 于是只能靠循环变量
        # 传色; 现在名字就是取色键。
        # ⚠️ 别给单只挂回内联表 —— 它落在**更近**的一层, 会压过条上下发的同名属性
        # (就近级联覆盖, 见 CLAUDE.md「UI 口径」)。注意别把这条理由写成"裸类型选择器
        # 会漏到条外": 实测**不会** —— 控件自己的表只命中它自己, 条自己的表也只往下
        # 命中子树, 不向上、不向兄弟。真正会扫到整棵子树的是**把裸类型选择器挂在条上**。
        for obj_name, text, slot in [
            ("titleBarSettings", "⚙", self._toggle_settings),
            ("titleBarMin", "─", self.showMinimized),
            ("titleBarClose", "✕", self.close),
        ]:
            btn = QPushButton(text)
            btn.setObjectName(obj_name)
            btn.setFixedSize(38, 30)
            apply_px_font(btn, 11, "mono", bold=True)   # 字重原由契约给, 见上
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(slot)
            layout.addWidget(btn)

        return bar

    def _create_sidebar(self):
        """图标栏(Rail) — 46px, spec §4.1: 角色(头像)/历史/记忆/设置 + ⋯ 溢出"""
        from .chat_widgets import AvatarLabel

        sidebar = QWidget()
        sidebar.setObjectName("GlassRail")
        sidebar.setFixedWidth(RAIL_WIDTH)
        sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(5, 10, 5, 8)
        layout.setSpacing(2)

        icons = IconProvider.instance(RAIL_ICON_PX)

        # 角色头像位 —— 显示当前角色, 点击开角色抽屉
        # 头像环用角色专属色(令牌层), 不用旧主题的 neon_cyan
        self._rail_avatar = AvatarLabel("", resolved_tokens()["primary"], 30)
        self._rail_avatar.setObjectName("GlassRailItem")
        self._rail_avatar.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rail_avatar.setToolTip("角色")
        self._rail_avatar.mousePressEvent = lambda e: self._on_nav_persona(None)
        layout.addWidget(self._rail_avatar, 0, Qt.AlignmentFlag.AlignHCenter)

        nav_items = [("history", "历史"), ("memory", "记忆"),
                     ("qq", "QQ 待审"), ("settings", "设置")]

        self._nav_buttons = {}
        self._nav_labels = {}
        for key, tooltip in nav_items:
            btn = QPushButton()
            btn.setFixedSize(36, 36)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tooltip)
            btn.setCheckable(True)
            btn.setObjectName("GlassRailItem")
            btn.setIconSize(QSize(RAIL_ICON_PX, RAIL_ICON_PX))
            btn.setIcon(getattr(icons, key)(active=False))
            if key == "history":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_history(b))
            elif key == "memory":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_memory(b))
            elif key == "qq":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_qq(b))
            elif key == "settings":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_settings(b))
            self._nav_buttons[key] = btn
            layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        layout.addStretch()

        # ⋯ 溢出: 数据仪表盘 + 新建会话(spec §4.1「⋯ 收纳低频入口」)
        self._rail_more = QPushButton("⋯")
        self._rail_more.setFixedSize(36, 36)
        self._rail_more.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rail_more.setToolTip("更多")
        self._rail_more.setObjectName("GlassRailItem")
        apply_px_font(self._rail_more, 14, "sans")
        # 可勾选: 数据抽屉没有自己的按钮(在 ⋯ 菜单里), 不勾就没人提示"抽屉开着"
        # —— _reset_nav_except("data") 会勾上它。挂了 QMenu 的按钮点击不翻转
        # checked, 状态完全由 _reset_nav_except 决定。
        self._rail_more.setCheckable(True)
        more_menu = QMenu(self._rail_more)
        # 其他菜单都会下发样式(chat_view / history_panel / tray), 不发的这个在
        # 浅色模式下会脱离配色
        more_menu.setStyleSheet(get_menu_style())
        # 必须包一层 lambda: QMenu.addAction(text, callable) 对 bound method 传
        # **0 个实参**, 直接给 self._on_nav_data 会 TypeError(_on_nav_data 要 btn),
        # 装 app 自带 logger hook 时表现为"面板永不打开", 默认 hook 下直接 abort
        # 整个进程。且删掉 Rail 的数据按钮后, 这里是数据仪表盘唯一入口。
        more_menu.addAction("数据仪表盘", lambda: self._on_nav_data(None))
        more_menu.addAction("新建会话", self._new_session_from_sidebar)
        self._rail_more.setMenu(more_menu)
        layout.addWidget(self._rail_more, 0, Qt.AlignmentFlag.AlignHCenter)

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
        text_styles = get_persona_header_text_styles()
        header = QWidget()
        header.setObjectName("personaHeader")
        header.setFixedHeight(78)
        # 单出口 styles.get_persona_header_style()(P3C-1e): 原先与
        # _refresh_theme_surfaces 里各写一份字面量, 改色漏改一份就是漂移
        header.setStyleSheet(get_persona_header_style())

        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 10, 16, 10)
        layout.setSpacing(12)

        # 左：头像 + 文字（单行紧凑布局）
        from .chat_widgets import AvatarLabel
        # P4-2: 兜底色也取令牌层(旧串 t.neon_cyan 是两套色板并存的残留)。它只在
        # **无立绘**时可见 —— AvatarLabel.paintEvent 里 `_bg_color` 就是那支圆盘填充
        # 与光晕(有 _pixmap 时光晕走令牌 primary)。真实值由 _update_persona_header
        # 按当前角色下发。
        self._header_avatar = AvatarLabel("", resolved_tokens()["primary"], 36)
        layout.addWidget(self._header_avatar)

        # 文字区
        text_layout = QVBoxLayout()
        text_layout.setSpacing(1)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self._header_name = QLabel("")
        # 字重走登记(F3 2026-09-16): 原先由 PERSONA_HEADER_TEXT 第三格的
        # `font-weight: 700;` 下发 —— 宿主已登记 ⇒ 两个写入者且 QSS 赢。700(=87)
        # 与 bold(=75)在 Cascadia Code(只有 Regular/Bold)上是同一张字面, 零变化。
        apply_px_font(self._header_name, 13, "mono", bold=True)
        self._header_name.setStyleSheet(text_styles["name"])
        name_row.addWidget(self._header_name)
        # P4-2: 构造期缺省色也取令牌层(旧串 t.neon_cyan 是两套色板并存的残留)。
        # 真实颜色由 _update_persona_header 按当前角色下发; 主题切换时由
        # _refresh_theme_surfaces 重下发(模式折叠后深浅两档的色不同)。
        self._header_style_badge = NeonBadge("", resolved_tokens()["primary"])
        name_row.addWidget(self._header_style_badge)
        name_row.addStretch()
        text_layout.addLayout(name_row)

        desc_row = QHBoxLayout()
        desc_row.setSpacing(8)
        self._header_desc = QLabel("")
        apply_px_font(self._header_desc, 10, "mono")
        self._header_desc.setStyleSheet(text_styles["desc"])
        desc_row.addWidget(self._header_desc)
        self._header_tagline = QLabel("")
        apply_px_font(self._header_tagline, 9, "mono")
        self._header_tagline.setStyleSheet(text_styles["tagline"])
        desc_row.addWidget(self._header_tagline)
        desc_row.addStretch()
        self._header_active_dot = StatusDot()
        desc_row.addWidget(self._header_active_dot)
        text_layout.addLayout(desc_row)

        layout.addLayout(text_layout, 1)

        # 右：装饰全身边缘图
        self._header_deco = QLabel()
        self._header_deco.setFixedSize(100, 64)
        self._header_deco.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        self._header_deco.setObjectName("personaHeaderDeco")
        self._header_deco.setStyleSheet("#personaHeaderDeco { background: transparent; border: none; }")
        layout.addWidget(self._header_deco)

        header.hide()
        return header

    def _update_persona_header(self, persona_name: str):
        """更新角色装饰头部（含全身边缘图）"""
        from .chat_widgets import AvatarLabel
        # 记住当前角色: 切主题要按新档重下发标签色(模式折叠后深浅两档不同色),
        # 而那条路径(_refresh_theme_surfaces)拿不到角色名。
        self._header_persona = persona_name
        info = self._PERSONA_INFO.get(persona_name, {})

        # 头像
        avatar_path = AvatarLabel.get_avatar_path(persona_name)
        if avatar_path:
            px = QPixmap(avatar_path)
            if not px.isNull():
                # 按 dpr 铺物理像素(125% 下 36 逻辑像素要 45 物理像素), 几何不变
                self._header_avatar._pixmap = scale_pixmap(
                    px, 36, 36, Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            else:
                self._header_avatar._pixmap = None
        else:
            self._header_avatar._pixmap = None

        # 名称 + 描述
        role = info.get("role", "")
        style = info.get("style", "")
        self._header_name.setText(persona_name)
        self._header_desc.setText(f"{role} · {style}" if role else style)

        # 风格标签 —— P4-2: 角色色统一走令牌层(与角色卡/抽屉数据卡同一条口径)。
        # 换皮前这里是 `_PERSONA_INFO[...]["color"]` 的旧霓虹串: 银狼的头部标签是
        # 霓虹青 #00e5ff, 而紧挨着的气泡/发送键用的是令牌层电光蓝紫 #6f7bff ——
        # 同一个角色在同一个界面里两个颜色。
        accent = _resolve_persona_accent(persona_name, resolved_tokens()["mode"])
        # 头像的**无立绘兜底色**同源: 它只在没有立绘时可见(圆盘填充 + 光晕), 但那时
        # 若还是构造期留下的旧值, 就与同屏的令牌圆环不是一个色 —— 自定义人设或
        # assets/avatars 缺图时就是一个霓虹青圆盘配令牌色圆环。
        self._header_avatar._bg_color = accent
        tagline = info.get("tagline", "")
        self._header_style_badge.setText(role if role else "")
        self._header_style_badge.set_color(accent)
        self._header_tagline.setText(tagline)

        # 全身边缘装饰图（缩放到新的 100x64）
        deco_path = self._get_decoration_path(persona_name)
        if deco_path:
            deco_px = QPixmap(deco_path)
            if not deco_px.isNull():
                scaled = scale_pixmap(deco_px, 100, 64)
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
        self._hide_other_drawers(None)
        self.chat_view.show()
        self.chat_view.sync_if_needed()  # 同步微信端新消息
        self.chat_view.input_field.setFocus()

    def _on_esc(self):
        """Esc —— 朗读中优先中止朗读, 否则收掉抽屉回聊天(spec §4.3)

        **显式分支**(计划 Step 1): 判据是 chat_view.call_state, 不靠"两个信号谁先
        连上谁先跑"碰运气 —— 中止朗读会让 voice_service.stop_speaking() 真跑起来,
        与"收抽屉"是两件互不相干的事, 交给连接顺序就是掷硬币。

        中止朗读走的是 chat_view.speak_stop_requested(与鼠标点 call_status_label
        **同一条信号**, 由 chat_view 的 eventFilter 那一支发出), 不绕过控件去直调
        voice_service —— 那样两条路会各自演化。

        两态是**二选一**: 朗读中的 Esc 不收抽屉(收抽屉留给下一次 Esc / 点遮罩),
        _on_nav_chat 里那串副作用(收面板 / setFocus)因此不会插进"中止朗读"里。

        **为什么"中止朗读"优先于"收浮层"(而不是反过来先收浮层)** —— 这是本取舍的
        决定性命中理由, 规格审查曾建议改成"先收浮层", 质量审查独立复核实测后推翻:
        抽屉开着时它的遮罩是 (轨道右缘, 0, 剩余宽, 全高) 且 open() 里 raise_() 过
        (glass_drawer._Backdrop.sync_to_host + GlassDrawer.open) —— Z 序上盖住输入行
        与 call_status_label, 那个状态下"鼠标点状态标签中止朗读"本来就被物理挡住
        (点下去只会被遮罩吃掉 → 变成收抽屉)。若 Esc 也改成先收浮层, 则
        **朗读中 + 抽屉开着时没有任何一次按键/点击能停音频**(得先按两次 Esc);
        而现行为下抽屉还有三条退路(Ctrl+P / 点遮罩 / 再按一次 Esc)。
        拿不走的那件事(正在播的声音)占唯一入口, 拿得走的那件事(抽屉)留三条 ——
        取舍按"谁的入口更少"定, 不按"遮罩在界面上更靠前"定。
        """
        if self.chat_view.call_state == CallState.SPEAKING:
            self.chat_view.speak_stop_requested.emit()
            return
        self._on_nav_chat(None)

    def _on_nav_history(self, btn):
        """导航到历史记录 — 显示会话列表"""
        self._reset_nav_except("history")
        self._hide_settings()
        self._hide_other_drawers("_history_drawer")
        self._show_history()

    def _on_nav_persona(self, btn):
        """导航到角色管理 — 显示角色切换面板"""
        self._reset_nav_except("persona")
        self._hide_settings()
        self._hide_other_drawers("_persona_drawer")
        self._show_persona_panel()

    def _toggle_persona_drawer(self):
        """Ctrl+P —— 角色抽屉开/关(计划决策 4: toggle)

        ⚠️ 计划那句"与 Ctrl+H/Ctrl+G 同构"只对一半, 别照抄: **Ctrl+H 是恒开不是
        toggle**(审查实测连按两次 is_open 仍为 True; 代码路径同结论 ——
        _on_nav_history → _show_history() → _history_drawer.open() 无条件执行)。
        真同构的只有 Ctrl+G(拨按钮的 toggle)。本轮按决策 4 把 Ctrl+P 做成 toggle,
        是向 Ctrl+G 对齐, 不是向 Ctrl+H。

        旧写法是 lambda 恒开: 抽屉开着再按一次毫无反馈(用户以为键坏了)。
        开的半边 = _on_nav_persona(Rail 头像位那条路); 关的一半走 _on_nav_chat,
        与 Esc / 点遮罩同一条"收掉全部抽屉"的路 —— 不用 _hide_persona_panel() 单独
        收: 那只关抽屉, 图标栏头像的激活态还亮着, 与"已经收了"成两套真相。
        is_open 在 open()/close() 里都是同步翻的(动画只影响像素), 所以开合途中
        再按一次也不会数错状态。
        """
        d = getattr(self, "_persona_drawer", None)
        if d is not None and d.is_open:
            self._on_nav_chat(None)
        else:
            self._on_nav_persona(None)

    def _on_nav_memory(self, btn):
        """导航到记忆 — 显示 AI 对这个用户的学习成果

        必须走 _reset_nav_except/_hide_other_drawers 这两条共用路径: 旧实现是
        pass(死按钮), 点它会自翻转勾选态 —— 历史开着点"记忆"时两只键同时 checked,
        历史抽屉还留在那儿(P3A-4 质量审查实测)。
        """
        self._reset_nav_except("memory")
        self._hide_settings()
        self._hide_other_drawers("_memory_drawer")
        self._show_memory_drawer()

    def _on_nav_qq(self, btn):
        """导航到 QQ 待审 —— 只看不改: 这一页的每个动作都要主人自己点"""
        self._reset_nav_except("qq")
        self._hide_settings()
        self._hide_other_drawers("_qq_drawer")
        self._show_qq_panel()

    def _on_nav_settings(self, btn):
        """导航到设置 — 打开设置面板并切换到外观页"""
        self._reset_nav_except("settings")
        # 与另外两个导航键对称: 否则"历史开着点设置"会留下历史抽屉
        self._hide_other_drawers(None)
        self.chat_view.show()
        if not self.settings_panel.is_expanded:
            self.settings_panel.slide_in(self.rect())
        self.settings_panel.switch_to_page(3)  # 外观页索引=3

    def _on_nav_data(self, btn):
        """导航到数据仪表盘"""
        self._reset_nav_except("data")
        self._hide_settings()
        self._hide_other_drawers("_data_drawer")
        self._show_data_panel()

    def _reset_nav_except(self, active_key):
        """重置除active_key外的所有导航按钮状态，并交换图标

        除三个导航键外, 还要给"没有自己按钮"的两个入口激活态: 数据抽屉在 ⋯ 菜单里
        (勾 ⋯)、角色抽屉挂在头像位上(头像高亮)。active_key="chat" 时(回聊天)两者
        都不匹配, 于是全部取消 —— 正是"什么都没开"该有的样子。
        """
        icons = IconProvider.instance(RAIL_ICON_PX)
        for key, btn in self._nav_buttons.items():
            is_active = (key == active_key)
            btn.setChecked(is_active)
            icon_method = getattr(icons, key, None)
            if icon_method:
                btn.setIcon(icon_method(active=is_active))
        self._rail_more.setChecked(active_key == "data")
        self._rail_avatar.set_active(active_key == "persona")

    # ── 窗口拖拽（性能优化：拖拽时暂停动画）─────────

    def _set_dragging(self, dragging: bool):
        """拖拽时暂停粒子系统(霓虹呼吸定时器已随 2026-09-21 清理移除)"""
        self._is_dragging = dragging
        # 暂停/恢复粒子系统
        self._particles.set_paused(dragging)

    def resizeEvent(self, event):
        """窗口尺寸变化: 重排打开的抽屉 + 应用断点(spec §4.2)"""
        super().resizeEvent(event)
        from .layout_breakpoints import layout_mode
        self._layout_mode = layout_mode(self.width())
        # 转达给输入行工具组(P3C-4)。拖窗口时本事件**每个像素**都会到, 跨档判断
        # 在 _relayout_tools 里(同档直接返回 False, 不重排布局)。
        self.chat_view._relayout_tools(self._layout_mode)
        # 实测锚点与窗口尺寸无关(900x600 ~ 3000x1500 都是 (48, 123): 图标栏右缘由
        # 固定边距决定、角色头部是定高), 重取只是防御布局改动; 这里真正要更新的是
        # 抽屉的宽高与遮罩的铺满范围
        left, top = self._drawer_anchor()
        for attr in self._DRAWER_WIDTHS:
            d = getattr(self, attr, None)
            if d is not None:
                d.relayout(left, top)

    def toast_bottom_inset(self) -> int:
        """Toast 的底边离**窗底**至少多远 = 输入行顶再留 8px(见 toast.py)

        实测(1200x750): 贴窗底的 Toast 落在 (500,686)-(700,730), 而输入框
        `GlassInput` 占 (116,632)-(843,742) —— 整个压在打字区里。2026-09-17
        用户裁决抬到输入行之上; 输入行会随多行输入/字号长高, 所以这里**每次
        现算**, 不烘常数。
        """
        ic = self.chat_view.input_container
        top = ic.mapTo(self, ic.rect().topLeft()).y()
        return max(0, self.height() - top + 8)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # 点击设置面板外部时自动收起面板
            if self.settings_panel.is_expanded:
                click_pos = event.position().toPoint()
                panel_geo = self.settings_panel.geometry()
                if not panel_geo.contains(click_pos):
                    self.settings_panel.slide_out()
            # 三个抽屉的"点空白收起"由各自的遮罩负责(GlassDrawer._Backdrop),
            # 事件根本到不了这里 —— 遮罩点击还会经 eventFilter 走 _on_nav_chat
            if event.position().y() < 36:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                self._set_dragging(True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() == Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_pos is not None:
            self._set_dragging(False)
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def changeEvent(self, event):
        """窗口激活时同步微信端新消息"""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            if hasattr(self, 'chat_view'):
                self.chat_view.sync_if_needed()

    # ── 设置面板 ──────────────────────────────────────

    def _toggle_settings(self):
        """标题栏 ⚙ 开合设置面板 —— 必须与 _on_nav_settings 同一套语义

        P3A-6 终审实测: 旧实现只做 slide_in/slide_out, 于是历史抽屉开着点 ⚙ 时
        历史不会被收(两块浮层叠着), Rail 的 history 键也一直勾着。开的那一侧
        直接复用 _on_nav_settings(它含 _hide_other_drawers(None) + 勾选态复位),
        收起的一侧按"回聊天"复位勾选态。
        """
        if self.settings_panel.is_expanded:
            self.settings_panel.slide_out()
            self._reset_nav_except("chat")
        else:
            self._on_nav_settings(None)

    def _hide_settings(self):
        self.settings_panel.slide_out()

    # ── 角色/数据/历史/记忆 四个面板共用的抽屉开合 ────────────
    # 宽度(生产口径): 角色 330 / 数据 420 / 历史 340 / 记忆 340
    # **抽屉集合的两张表**(P3A-6 起是两张, 职责不同故不合并: 宽度是几何常量、
    # opener 是方法名, 混在一张表里两类信息会互相污染):
    #   _DRAWER_WIDTHS —— _hide_other_drawers / resizeEvent / _propagate_theme
    #   _DRAWER_OPENERS —— 切角色时重开还开着的那只
    # 键集必须一致(加第五只抽屉时两张都要补一行), 由
    # tests/test_smoke_glass.py::test_drawer_tables_are_keyed_alike 钉住 ——
    # 漏补 OPENERS 只会让"切角色跟随"静默失效, 没有任何断言会红。
    _DRAWER_WIDTHS = {"_persona_drawer": 330, "_data_drawer": 420,
                      "_history_drawer": 340, "_memory_drawer": 340,
                      "_qq_drawer": 380}

    # 抽屉属性名 → 打开它的方法。切角色后要重开还开着的那只(内容是按角色烘出来的)。
    _DRAWER_OPENERS = {"_persona_drawer": "_show_persona_panel",
                       "_data_drawer": "_show_data_panel",
                       "_history_drawer": "_show_history",
                       "_memory_drawer": "_show_memory_drawer",
                       "_qq_drawer": "_show_qq_panel"}

    def _drawer_width(self, attr: str) -> int:
        return self._DRAWER_WIDTHS[attr]

    def _drawer_anchor(self):
        """抽屉该贴住的两条边 —— 取**真实控件位置**而非常量。

        常量(42+78 / RAIL_WIDTH)算不出: ① 标题栏与角色头部之间那道
        NeonDivider 的 3px; ② main_layout 左右各 2px 的边距。实测常量会让
        抽屉压住角色头部最后 3px、盖掉图标栏右缘 2px(规格审查实测)。
        结果与窗口尺寸无关(定高 + 固定边距), 900x600 ~ 3000x1500 都是 (48, 123)。
        前提: 窗口显示过一次(布局激活后子控件才有真几何; 生产上抽屉都是
        用户点出来的, 那时窗口早显示着)。
        """
        rail = self._sidebar
        left = rail.mapTo(self, rail.rect().topRight()).x() + 1
        hdr = self._persona_header
        top = hdr.mapTo(self, hdr.rect().bottomLeft()).y() + 1
        return left, top

    def _drawer(self, attr: str, width: int) -> "GlassDrawer":
        """按属性名取/建抽屉(三个面板共用一份开合逻辑)"""
        from .glass_drawer import GlassDrawer
        d = getattr(self, attr, None)
        if d is None:
            content = QWidget(self)
            content.setObjectName("GlassDrawerSurface")
            left, top = self._drawer_anchor()
            d = GlassDrawer(self, content, width, left=left, top=top)
            self._watch_drawer_backdrop(d)
            setattr(self, attr, d)
        return d

    def _watch_drawer_backdrop(self, drawer):
        """把遮罩点击接进 eventFilter —— 遮罩自己会关抽屉, 但"收掉全部抽屉+清掉
        图标栏勾选态"的语义归 _on_nav_chat(与 Esc 同一条路径), 否则点空白关掉
        抽屉后 Rail 上还留着一个勾着的键。"""
        drawer.backdrop.installEventFilter(self)
        self._drawer_backdrops.add(drawer.backdrop)

    def _hide_other_drawers(self, active_attr):
        """收掉除 active_attr 之外的所有抽屉(active_attr=None = 全收)

        抽屉集合只有 _DRAWER_WIDTHS 一处真相 —— 五个导航方法原先各手写三行
        hide, 加一只抽屉要改五处 + resizeEvent, 漏一处就是"两只抽屉同时开着"。
        """
        for attr in self._DRAWER_WIDTHS:
            if attr == active_attr:
                continue
            d = getattr(self, attr, None)
            if d is not None:
                d.close()

    def _dispose_drawer(self, attr: str):
        """拆掉一只抽屉 —— 必须走 dispose(): 内容与遮罩的父都是 host,
        只 deleteLater 内容会每次遗留一个全窗隐形遮罩(P3A-2 实测)"""
        d = getattr(self, attr, None)
        if d is not None:
            bd = getattr(d, "backdrop", None)
            if bd is not None:
                self._drawer_backdrops.discard(bd)
            d.dispose()
            delattr(self, attr)

    def _rebuild_drawer_content(self, attr: str, builder, refresher):
        """重建抽屉内容(沿用原先"每次重建确保结构一致"的做法)

        必须**整只抽屉一起拆**(`dispose()`): 遮罩的父是 host 而非抽屉,
        只 deleteLater 内容的话, 每点一次导航就留下一个 (46,0,W,H) 的
        全窗隐形遮罩与一个 GlassDrawer, 会话内无限累积
        —— P3A-2 质量审查实测模拟 4 次重建后旧对象 3/3 仍存活。

        内容面统一在这里走 #GlassDrawerSurface 契约(不透明 overlay_bg +
        朝图标栏那侧的圆角): P3A-4 时三个 builder 各自内联了一份同名规则,
        而 glass_decor 里那条契约规则**送不到任何控件**(apply_glass 当时只下发给
        _sidebar 与设置面板) —— 契约有名有规则有断言, 没有一个控件吃它。
        调用顺序**不是**硬要求(P3A-6 复核: 挪到 builder 之前结果相同 —— 旧注释
        写的"必须在 builder 之后"是 P3A-4 的机制描述, 当时成立是因为三个 builder
        自己给内容面写了内联样式表)。真正的前提是: builder **不得**再给内容面写
        内联样式表 —— setStyleSheet 是替换不是合并, 谁后写谁生效, builder 里再写
        一份就会把整份契约盖掉。
        """
        from .glass_decor import apply_glass
        self._dispose_drawer(attr)
        d = self._drawer(attr, self._drawer_width(attr))
        builder(d.content)
        apply_glass(d.content)
        refresher()
        return d

    def eventFilter(self, obj, event):
        """遮罩被点 = 回聊天(Esc 同路径)"""
        from PyQt6.QtCore import QEvent
        if (event.type() == QEvent.Type.MouseButtonPress
                and obj in self._drawer_backdrops):
            self._on_nav_chat(None)
        return super().eventFilter(obj, event)

    def _show_persona_panel(self):
        """显示角色切换面板 — 每次重建确保结构一致"""
        d = self._rebuild_drawer_content(
            "_persona_drawer", self._build_persona_into, self._refresh_persona_list)
        d.open()

    def _hide_persona_panel(self):
        d = getattr(self, "_persona_drawer", None)
        if d is not None:
            d.close()

    def _build_persona_into(self, content):
        """把角色切换面板的内容建进抽屉内容面(开合/宽度由 GlassDrawer 管)

        chrome 取令牌层(P3A-6): 标题走 #GlassDrawerTitle 契约(色 = primary),
        标题条/分隔线/关闭键取同色系令牌 —— 旧写法用 t.neon_cyan(与角色无关),
        切角色后这只抽屉的标题恒为旧霓虹青, 与已换色的 Rail 同屏两套色。
        """
        t = resolved_tokens()
        p = t["primary"]
        panel = content
        panel.setObjectName("GlassDrawerSurface")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 标题栏
        header = QWidget()
        header.setFixedHeight(44)
        header.setObjectName("personaDrawerHeader")
        header.setStyleSheet(f"#personaDrawerHeader {{ background: {t['bg_hover']}; }}")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 0, 10, 0)
        title = QLabel("◆ 切换角色")
        title.setObjectName("GlassDrawerTitle")
        # 字重走 bold= 进登记, 不写内联表 —— 契约件自带表会以更近的级联压过契约(P7-G1)
        apply_px_font(title, 12, "sans", bold=True)
        hlay.addWidget(title)
        hlay.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(32, 32)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setObjectName("personaDrawerClose")
        close_btn.setStyleSheet(f"#personaDrawerClose {{ color:{t['text_secondary']};background:transparent;border:none;border-radius:8px; }}")
        close_btn.clicked.connect(self._hide_persona_panel)
        hlay.addWidget(close_btn)
        layout.addWidget(header)

        div = QFrame()
        div.setFixedHeight(1)
        div.setObjectName("personaDrawerDivider")
        div.setStyleSheet(f"#personaDrawerDivider {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0{p},stop:1 transparent);border:none; }}")
        layout.addWidget(div)

        # 滚动区域 —— 认领 #GlassScroll: 底由契约给(transparent → 露出抽屉内容面的
        # overlay_bg), 滚动条也走契约的 8px 细条。原先内联的旧主题
        # (background:bg_gradient_start + 霓虹滚动条)声明的是**同一批属性**, 滚动区
        # 自己那份在就近级联里比契约近 ⇒ 它声明了的那几条直接压过契约, 于是"契约
        # 送到了也看不见"(规格审查实测: 可见区 50% 还是旧主题的 #1a1035)。
        # 口径见 tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_cascade_
        # not_truncation —— 是"就近覆盖它声明了的属性", 不是"整棵子树被截断"。
        scroll = QScrollArea()
        scroll.setObjectName("GlassScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._persona_scroll_content = QWidget()
        self._persona_scroll_content.setObjectName("personaScrollContent")
        self._persona_scroll_content.setStyleSheet("#personaScrollContent { background:transparent; }")
        self._persona_list_layout = QVBoxLayout(self._persona_scroll_content)
        self._persona_list_layout.setContentsMargins(12, 12, 12, 12)
        self._persona_list_layout.setSpacing(8)
        self._persona_list_layout.addStretch()
        scroll.setWidget(self._persona_scroll_content)
        layout.addWidget(scroll, 1)
        # 内容面的底/边框/圆角由 #GlassDrawerSurface 契约提供(见 _rebuild_drawer_content:
        # 这里不再内联样式表, 否则会整份盖掉契约)

    def _make_persona_card(self, persona_name: str, is_active: bool) -> QWidget:
        """角色卡片 — 无圆角避免Qt裁剪bug，用左侧色条区分选中

        P4-1: 取色全部改走**令牌层**。换皮前这里是两套色板并存的现场之一 ——
        角色色取 `_PERSONA_INFO[...]["color"]` 的旧霓虹串(银狼 #00e5ff / 凯尔希
        #00ff88 / 流萤 #ff6b9d / 普瑞赛斯 #ffaa00), 底与文字取旧 `theme()` 的
        bg_card/border/text_*(深色 #221840 那套)。于是同一个角色在卡片上与在
        气泡/抽屉/发送键上**不是同一个颜色**(普瑞赛斯的琥珀 #ffaa00 vs 令牌层的
        幽紫 #a98cf0), 切浅色档时卡片底也跟令牌层对不上。
        现在: 角色色 = `design_tokens.resolve(角色, 当前模式)["primary"]`(浅色档自动
        折叠到 light_primary), 底/描边/文字 = `resolved_tokens()` 的同名键。
        """
        tok = resolved_tokens()
        info = self._PERSONA_INFO.get(persona_name, {})
        # 按**当前模式**折叠: resolve_accent() 只有深色主色, 浅色档要用 light_primary
        accent = _resolve_persona_accent(persona_name, tok["mode"])
        avatar_file = info.get("avatar_file", "")

        # 外层：透明容器 + 鼠标点击
        outer = QWidget()
        outer.setCursor(Qt.CursorShape.PointingHandCursor)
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
        # ⚠️ 选择器必须**按 objectName 限定**: 裸 `QFrame {{…}}` 是类型选择器, 会匹配
        # 整棵子树里的每一个 QFrame —— **QLabel 继承自 QFrame**, 所以"卡里没有
        # QFrame 子件"这个前提根本不成立: 旧写法把描边与左色条一并漏到了每个条目
        # 文字上(离屏实测: 每个条目 QLabel 左缘 3px 全是 accent 色)。与 P3C 里
        # "里程碑卡片 QWidget{…}" 踩的是同一个坑。
        card = QFrame()
        card.setObjectName("PersonaCard")
        card.setStyleSheet(f"""
            #PersonaCard {{
                background: {color_alpha(accent, 12) if is_active else tok['bg_card']};
                border: 1px solid {color_alpha(accent, 45) if is_active else tok['border']};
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
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if avatar_file:
            p = str(project_root() / "assets" / "avatars" / avatar_file)
            if os.path.exists(p):
                # 圆形头像走 dpi.circular_pixmap：画布按物理像素开、QPainter 先
                # scale(dpr) 再按**逻辑** 44 画 —— 两套坐标系各走各的才不会偏。
                avatar.setPixmap(circular_pixmap(QPixmap(p), 44))
        if not avatar.pixmap() or avatar.pixmap().isNull():
            avatar.setText(persona_name[0])
            apply_px_font(avatar, 12, "sans")
            avatar.setObjectName("personaCardAvatar")
            avatar.setStyleSheet(f"#personaCardAvatar {{ color:{accent};background:{color_alpha(accent,15)};border-radius:22px;border:2px solid {color_alpha(accent,35)}; }}")
        card_layout.addWidget(avatar)

        # 文字
        text = QVBoxLayout()
        text.setSpacing(2)

        name_lbl = QLabel(persona_name)
        # 字重走登记(F3 2026-09-16): 原表尾那句 `font-weight:700` 是同一个 QFont 的
        # **第二个**写入者, 而 QSS 是确定性赢家 ⇒ 登记形同虚设; 700(=87)与 bold(=75)
        # 本机落在同一张字面(Noto Sans SC 只有 Regular/Bold), 实测逐字节零变化。
        apply_px_font(name_lbl, 9, "sans", bold=True)
        name_lbl.setObjectName("personaCardName")
        name_lbl.setStyleSheet(f"#personaCardName {{ color:{accent if is_active else tok['text_primary']};background:transparent; }}")
        text.addWidget(name_lbl)

        role_lbl = QLabel(info.get('role', ''))
        apply_px_font(role_lbl, 7, "sans")
        role_lbl.setObjectName("personaCardRole")
        role_lbl.setStyleSheet(f"#personaCardRole {{ color:{tok['text_secondary']};background:transparent; }}")
        role_lbl.setWordWrap(True)
        text.addWidget(role_lbl)

        tagline = info.get("tagline", "")
        if tagline:
            tl = QLabel(tagline)
            apply_px_font(tl, 6, "sans")
            tl.setObjectName("personaCardTagline")
            tl.setStyleSheet(f"#personaCardTagline {{ color:{color_alpha(accent,80)};background:transparent; }}")
            tl.setWordWrap(True)
            text.addWidget(tl)

        card_layout.addLayout(text, 1)
        outer_layout.addWidget(card, 1)
        return outer

    def _refresh_persona_list(self):
        """刷新角色抽屉的卡片列表"""
        # 同上: hasattr 挡不住死壳 —— 切主题 dispose() 掉抽屉后再调本方法,
        # 旧写法会 RuntimeError: wrapped C/C++ object of type QVBoxLayout has been deleted
        self._fill_persona_cards(getattr(self, '_persona_list_layout', None))

    def _refresh_settings_persona_cards(self):
        """刷新**设置面板「角色管理」页**的卡片列表(P4: 那一页从前是只空框)

        面板本身不认识 PersonaManager(它只提供内容面 `persona_cards_layout`,
        见 settings_panel._make_persona_page) —— 卡片由这里填, 与角色抽屉**同一份**
        构造器(_make_persona_card)和同一份填充逻辑(_fill_persona_cards): 全仓只有
        一个卡片来源, 抽屉与设置页长得一样、点下去的落点也一样。
        """
        self._fill_persona_cards(
            getattr(self.settings_panel, 'persona_cards_layout', None))

    def _fill_persona_cards(self, layout):
        """把角色卡片按**当前角色**重灌进 layout —— 抽屉与设置页共用的唯一一份填充

        0 基顺序 == `persona_manager.get_all_personas()` 的顺序(与
        _switch_persona_by_index 同源): 卡片区的第 N 张就是角色列表的第 N 位,
        **不硬编码角色名**。末尾那项是调用方预留的 addStretch。
        """
        from .glass_drawer import widget_alive
        if not widget_alive(layout):
            return
        while layout.count() > 1:
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        current_persona = ""
        if self.chat_manager.current_session:
            current_persona = self.chat_manager.current_session.persona_id
        personas = self.persona_manager.get_all_personas()
        for persona in personas:
            is_active = (persona.name == current_persona)
            card = self._make_persona_card(persona.name, is_active)
            layout.insertWidget(layout.count() - 1, card)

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

    def _switch_persona_by_index(self, index: int):
        """Ctrl+1..4 —— 切到角色列表(0 基)里的第 index 位

        顺序**只认 PersonaManager 的列表**(与角色抽屉 _refresh_persona_list 同一
        来源、同一顺序): 不硬编码角色名 —— 用户自定义角色也会按位排进去。
        列表短于 4 个时: 快捷键表无条件注册 4 条, 越界的按下**早退空操作**(不是
        "按可用数量截断"那种改表行为 —— 这里什么都不做, 只保证不 IndexError)。

        只挡上界: 键盘表只喂 0..3, 传 -1 会被 Python 的负索引绕到列表尾(取最后一个
        角色)。当下没有别的调用方, 不为不可达路径加判断; 将来若有调用方喂可能为负的
        值, 改成 `if not 0 <= index < len(personas)` 即可。

        落点复用抽屉卡片那条路(_on_persona_card_clicked): 存档 → 淡出/淡入 →
        chat_manager.switch_persona → _update_persona_ui(**唯一漏斗**)。别在这里
        直调 set_persona_accent —— 那是第二个入口, 会做出"Rail 换了、输入行没换"
        的半截皮, 且 tests/test_chat_glass.py::test_persona_accent_has_one_funnel
        会当场红。
        """
        personas = self.persona_manager.get_all_personas()
        if index >= len(personas):
            return
        self._on_persona_card_clicked(personas[index].name)

    def _animate_persona_transition(self, persona_name: str):
        """角色切换过渡动画：头部淡出 → 切换数据 → 头部淡入

        两段时长见 `PERSONA_FADE_OUT_MS` / `PERSONA_FADE_IN_MS`(合计即
        `PERSONA_FADE_BUDGET_MS`, spec §8.1 记的那个数)。

        两只动画必须挂到 self 上保引用: QPropertyAnimation(target, b"prop") 的
        target 是 **动画的目标不是父对象**, 它没有 C++ 父 —— 局部变量一出栈就被
        GC 连 C++ 对象一起销毁, finished 永不触发, 于是角色永远切不过去
        (glass_drawer._animate 里同一个坑: "必须留住返回值")。
        """
        effect = QGraphicsOpacityEffect(self._persona_header)
        self._persona_header.setGraphicsEffect(effect)

        fade_out = QPropertyAnimation(effect, b"opacity")
        fade_out.setDuration(PERSONA_FADE_OUT_MS)
        fade_out.setStartValue(1.0)
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.Type.OutCubic)

        fade_in = QPropertyAnimation(effect, b"opacity")
        fade_in.setDuration(PERSONA_FADE_IN_MS)
        fade_in.setStartValue(0.0)
        fade_in.setEndValue(1.0)
        fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._persona_fade_out = fade_out
        self._persona_fade_in = fade_in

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
        # ⚠️ 不变式: **发射前必须先 apply_theme()**。本信号全仓只有这一个发射点,
        # 而订阅方 _propagate_theme() 只负责附属面板/抽屉(settings_panel、抽屉重建、
        # Rail) —— 主窗口**自身**的主题面(chat_view 那几处玻璃根、标题栏、角色头部)
        # 全靠上面那行, 订阅方不会代劳(P3C-1c/1d 删除重复调用时的裁定)。
        # ("七处内联样式表"是 P3C-3/P3C-5 之前的说法: 输入行与滚动区先后改由
        #  apply_glass 下发契约, 这七处**主题面**已全部走契约。说法收窄成"主题面"
        #  是必要的 —— chat_view 里仍有别的 setStyleSheet(里程碑卡片/时间分隔线/
        #  贴纸/加载更多按钮等), 只是都与主题无关、不在本行负责的面上。
        #  P3C-7 起 thinking_row 的透明底也不在其中了: 思考行三件套改认领契约,
        #  那行"中间层样式表"已删。)
        # 将来若要新增发射点, 先让它也走 apply_theme(); 否则会出现"面板换了、
        # 聊天区/chrome 还是旧皮"的半截主题, 而门禁(只测这一条路径)抓不到。
        self.theme_changed.emit(theme_name)

    def _restore_pet_outfit(self):
        """把存着的换装偏好推给桌宠 —— **启动后**与**每次切角色**都要调

        存的是 **{角色名: key}**, 只记"被显式选过"的角色。两条规则缺一不可:

        ① **只在存过这一格时才推**。浮层的 `_outfit` 是**跨角色的单值** —— 换到一个
           没存过的角色时推空串, 会把用户刚选的那一档冲掉, 于是"凯尔希(时遗) →
           银狼 → 凯尔希"回来就不是时遗了。不推的后果与推空串**一样**(浮层自己落
           在该角色的第一档), 但那个 key 保住了。
        ② 已经在那一档上就不推: 白重装一遍动画 = 换角色时画面闪一下。

        只在构造之后调一次是不够的(那是第一版): 上次退出时停的角色若不是凯尔希,
        "凯尔希: sale14"这一格就永远读不到 —— 切到凯尔希画面回默认档、菜单勾默认,
        而配置里明写着 sale14; 下次启动恰好又停凯尔希, 它又变回来。用户看见的是
        "忽记忽忘"。所以它挂在 `_update_persona_ui` 那条**唯一漏斗**上。
        """
        saved = self.config_manager.get("ui.pet_outfits", {})
        if not isinstance(saved, dict):
            return                      # 手改坏的 json —— 当没存过, 别把启动打挂
        want = saved.get(self.pet_overlay.persona(), "")
        if want and self.pet_overlay.outfit() != want:
            self.pet_overlay.set_outfit(want)

    def _on_outfit_changed(self, key: str):
        """桌宠换了装 ⇒ 落盘。**按角色名分格存**

        ⚠️ 键路径只能是 `ui.pet_outfits`(两段)。写成 `ui.pet_outfits.<角色名>` 的话
        `ConfigManager.set` 会把点号当层级切出嵌套字典, 存成 `{"凯": {"尔希": ...}}`
        —— 不报错, 只是下次读不到(见 config._str_map 的说明)。
        整格重写而不是逐角色 set: `pet_outfits` 是一整个字段, 走 to_dict/from_dict
        往返时必须一次给全, 否则别的角色的偏好会被这一格覆盖掉。
        """
        outfits = self.config_manager.get("ui.pet_outfits", {})
        outfits = dict(outfits) if isinstance(outfits, dict) else {}
        outfits[self.pet_overlay.persona()] = key
        self.config_manager.set("ui.pet_outfits", outfits)

    def _on_config_changed(self, key_path: str, value):
        """配置变更处理"""
        if key_path.startswith("api."):
            # 模型名 / 端点 / key 一改就得重建 SDK 客户端：它们是在
            # APIClient.__init__ 里按当时的配置快照构造的，不重建则改了设置
            # 也要重启才生效（旧版只有 key 有 update_api_keys 一条窄路，
            # 模型名与 base_url 根本没有落地通道）。
            try:
                if hasattr(self, 'api_client') and self.api_client is not None:
                    self.api_client._initialize_clients()
            except Exception as e:
                from ..utils.logger import get_logger
                get_logger(__name__).warning(f"配置文件变更后重建客户端失败: {e}")
        if key_path == "ui.pet_outfits":
            # 设置面板改了换装偏好 ⇒ 浮层跟着换(与字号那条同一个漏斗)。**形状不对、
            # 或形状对但不含本角色那一格, 都是"没有偏好"而不是"偏好是默认档"** ——
            # 与 _restore_pet_outfit 同一条口径(它连"存过"都要求), 拿垃圾或缺格去
            # 复位, 用户会看见画面自己换了, 而设置里没人动过这一格。
            if (hasattr(self, 'pet_overlay') and isinstance(value, dict)
                    and self.pet_overlay.persona() in value):
                self.pet_overlay.set_outfit(value[self.pet_overlay.persona()])
        elif key_path == "ui.font_size":
            from .styles import apply_font_size
            apply_font_size(int(value))
            # 刷新聊天界面
            if hasattr(self, 'chat_view'):
                # P3C-3c: 字号变了 → 契约里那份字号也得重出。clear/load 只重建
                # 消息, 输入行(与滚动区)是**按当时的字号烘出来的**, 不重发就会让
                # "输入行字号随用户缩放"这条口径只剩一半(实测: 改字号后气泡变了、
                # 输入行不变)。refresh_theme() 是 Task 1 建的唯一出口, 两条路径共用。
                self.chat_view.refresh_theme()
                self.chat_view._messages_loaded = False
                self.chat_view.clear_messages()
                self.chat_view.load_messages()

    def _show_shortcut_panel(self):
        """显示快捷键参考面板"""
        from .ui_enhancements import ShortcutPanel
        panel = ShortcutPanel(self)
        panel.exec()

    # ── 记忆抽屉 ────────────────────────────────────

    def _current_persona_name(self) -> str:
        """当前角色名 —— 记忆按角色存储, 与 chat_view 的口径一致(没有则回落默认角色)"""
        return self.chat_view._current_persona or "银狼"

    def _show_memory_drawer(self):
        """显示记忆抽屉 — 每次重建确保结构一致"""
        d = self._rebuild_drawer_content(
            "_memory_drawer", self._build_memory_into, self._refresh_memory_view)
        d.open()

    def _build_memory_into(self, content):
        """把 MemoryView 装进抽屉内容面(开合/宽度/玻璃皮都由抽屉与契约管)"""
        from .memory_view import MemoryView
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        self._memory_view = MemoryView(self._current_persona_name())
        layout.addWidget(self._memory_view)

    def _refresh_memory_view(self):
        """重取记忆 —— 切角色/重开抽屉都走这里(记忆按角色存, 数据随对话增长)"""
        from .glass_drawer import widget_alive
        if not widget_alive(getattr(self, "_memory_view", None)):
            return
        self._memory_view.refresh(self._current_persona_name())

    # ── QQ 出站审核抽屉(B2.1 L0)──────────────────────

    def _show_qq_panel(self):
        """每次重建确保结构一致; 重建会重读 outbox, 所以刚批完的立刻消失"""
        d = self._rebuild_drawer_content(
            "_qq_drawer", self._build_qq_into, self._refresh_qq_panel)
        d.open()

    def _build_qq_into(self, content):
        from .qq_review_panel import QqReviewPanel
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        self._qq_view = QqReviewPanel(
            self.chat_manager.storage, self._current_persona_name(),
            on_changed=self._drain_qq_outbox)
        layout.addWidget(self._qq_view)

    def _refresh_qq_panel(self):
        from .glass_drawer import widget_alive
        if widget_alive(getattr(self, "_qq_view", None)):
            self._qq_view.refresh()

    def _drain_qq_outbox(self):
        """主人刚批了一条 —— 顺手让发送器把它送出去。

        没有连接就不发(发不出去的行留在 approved, 由 `expire_stale` 兜底),
        绝不因为"点得太快"而丢消息。B2.4 起它同时是"重连补发"的执行端：
        `_check_qq_reconnect` 发现 0→1 后调这里，积压的批次一次送出去。

        `connections == 0` 也要挡：`is_running` 只说明端口在听，不等于
        真有人连着。断着还硬发，每一行都会走 `mark_failed` 白烧一次
        `MAX_RETRY` 额度，两轮之后积压就从 `approved` 掉进 `failed`。
        """
        import asyncio
        bridge = getattr(self, "_qq_bridge", None)
        sender = getattr(self, "_qq_sender", None)
        if bridge is None or sender is None or not bridge.is_running:
            return
        try:
            if int(getattr(bridge, "connections", 0) or 0) <= 0:
                return
        except Exception:
            return
        try:
            asyncio.ensure_future(sender.send_approved())
        except Exception:
            pass

    def _check_qq_reconnect(self):
        """B2.4：桥从"断"变"通"时补发断线期积压的已批准消息。

        为什么不在 `QqBridge._handler` 里回调：那里跑在 WS 服务线程的
        asyncio 循环上，直接碰 QTimer/发送器是跨线程操作。这里借已有的
        30 秒同步钟比较连接数 —— 最迟 30 秒补上，但在 GUI 线程里、零竞态。

        只认 0→1：已经连着的时候每轮 tick 都补发，会让"反复重扫 outbox"
        变成常态；掉线再连上才算一次新的"需要补发"。
        """
        bridge = getattr(self, "_qq_bridge", None)
        if bridge is None:
            return
        try:
            now_conns = int(getattr(bridge, "connections", 0) or 0)
        except Exception:
            return
        prev = int(getattr(self, "_qq_last_connections", 0) or 0)
        self._qq_last_connections = now_conns
        if now_conns > 0 and prev <= 0:
            self._drain_qq_outbox()

    # ── 数据仪表盘面板 ──────────────────────────────

    def _show_data_panel(self):
        d = self._rebuild_drawer_content(
            "_data_drawer", self._build_data_into, self._refresh_data_panel)
        d.open()

    def _hide_data_panel(self):
        d = getattr(self, "_data_drawer", None)
        if d is not None:
            d.close()

    def _build_data_into(self, content):
        """把数据仪表盘的内容建进抽屉内容面 — 现代简洁设计(开合/宽度由抽屉管)

        chrome 取令牌层(P3A-6), 口径与角色/历史/记忆三只一致: 标题走
        #GlassDrawerTitle 契约(色 = primary), 标题条/分隔线取同色系令牌。
        """
        t = resolved_tokens()
        p = t["primary"]
        panel = content
        panel.setObjectName("GlassDrawerSurface")

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 标题栏
        header = QWidget()
        header.setFixedHeight(44)
        header.setObjectName("dataDrawerHeader")
        header.setStyleSheet(f"#dataDrawerHeader {{ background:{t['bg_hover']}; }}")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 0, 10, 0)
        title = QLabel("◆ 数据仪表盘")
        title.setObjectName("GlassDrawerTitle")
        # 字重走 bold= 进登记, 不写内联表 —— 契约件自带表会以更近的级联压过契约(P7-G1)
        apply_px_font(title, 13, "sans", bold=True)
        hlay.addWidget(title)
        hlay.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(32, 32)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setObjectName("dataDrawerClose")
        close_btn.setStyleSheet(f"#dataDrawerClose {{ color:{t['text_secondary']};background:transparent;border:none;border-radius:8px; }}")
        close_btn.clicked.connect(self._hide_data_panel)
        hlay.addWidget(close_btn)
        layout.addWidget(header)

        div = QFrame()
        div.setFixedHeight(1)
        div.setObjectName("dataDrawerDivider")
        div.setStyleSheet(f"#dataDrawerDivider {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0{p},stop:1 transparent);border:none; }}")
        layout.addWidget(div)

        # 滚动区域同样走 #GlassScroll 契约(底与滚动条), 不再内联旧主题皮肤
        scroll = QScrollArea()
        scroll.setObjectName("GlassScroll")
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_widget.setObjectName("dataScrollContent")
        scroll_widget.setStyleSheet("#dataScrollContent { background:transparent; }")
        self._data_content_layout = QVBoxLayout(scroll_widget)
        self._data_content_layout.setContentsMargins(14, 14, 14, 14)
        self._data_content_layout.setSpacing(10)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll, 1)
        # 内容面的底/边框/圆角由 #GlassDrawerSurface 契约提供(见 _rebuild_drawer_content)

    def _refresh_data_panel(self):
        # 守卫必须查"控件是否还活着", 不能只用 hasattr: 切主题会 dispose() 掉抽屉,
        # 属性名还在但 C++ 对象已销毁 —— 一碰布局就 RuntimeError(见 widget_alive)
        from .glass_drawer import widget_alive
        if not widget_alive(getattr(self, '_data_content_layout', None)):
            return
        while self._data_content_layout.count():
            item = self._data_content_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        tok = resolved_tokens()
        persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        if not persona:
            lbl = QLabel("请先选择一个人设")
            apply_px_font(lbl, 12, "sans")
            lbl.setObjectName("dataEmptyLabel")
            lbl.setStyleSheet(f"#dataEmptyLabel {{ color:{tok['text_hint']};background:transparent; }}")
            self._data_content_layout.addWidget(lbl)
            self._data_content_layout.addStretch()
            return

        # 角色主题色 —— P4-2: 与角色卡/头部标签同一条口径(令牌层, 按模式折叠)。
        # 换皮前是 `info.get("color", t.neon_cyan)`, 于是数据卡的四条主色恒为旧霓虹串,
        # 且**切主题不变**(旧串与模式无关)。
        accent = _resolve_persona_accent(persona, tok["mode"])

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
        """创建数据卡片 — 现代条形风格

        P4-2: 底/描边/文字改走**令牌层**(换皮前是旧 `theme()` 的 bg_card/border/
        text_primary —— 与角色卡同一个病: 两套色板在**两档都不是同一组值**, 切主题
        也就跟不动)。`accent` 由调用方按令牌层该角色的主色传入。
        ⚠️ 选择器按 objectName 限定: 裸 `QFrame {{…}}` 是类型选择器, 会匹配整棵子树
        —— **QLabel 继承自 QFrame**, 所以旧写法一直把 `border-left: 3px solid accent`
        漏在每个条目文字的左缘上(不是"侥幸没穿帮", 是**真的在漏**; 与角色卡 P4-1
        修的是同一个坑)。
        """
        tok = resolved_tokens()
        card = QFrame()
        card.setObjectName("DataCard")
        card.setStyleSheet(f"""
            #DataCard {{
                background: {tok['bg_card']};
                border: 1px solid {tok['border']};
                border-left: 3px solid {accent};
                border-radius: 0px;
            }}
        """)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(4)

        title_lbl = QLabel(title)
        # 同上(name_lbl): 字重从表里挪进登记(F3 2026-09-16), 观感零变化。
        apply_px_font(title_lbl, 8, "sans", bold=True)
        title_lbl.setObjectName("dataCardTitle")
        title_lbl.setStyleSheet(f"#dataCardTitle {{ color:{accent};background:transparent; }}")
        layout.addWidget(title_lbl)

        for line in items:
            item_lbl = QLabel(line)
            apply_px_font(item_lbl, 7, "sans")
            item_lbl.setObjectName("dataCardItem")
            item_lbl.setStyleSheet(f"#dataCardItem {{ color:{tok['text_primary']};background:transparent; }}")
            item_lbl.setWordWrap(True)
            layout.addWidget(item_lbl)

        return card

    # ── 霓虹边框呼吸动画（历史三段） ──
    # ① 原 paintEvent 从未画过(scanline_enabled 恒 False) → P5-T5 摘除;
    # ② 遗下的定时器 50ms 一次 `self.update()` = 主窗 20Hz 无意义重绘
    #    (P5 登记为「活着的空转」, 当时按零观感范围不动);
    # ③ 2026-09-21 冻结裁决整组移除(四个影子变量 + import math) ——
    #    渲染路径不读这些变量, 移除逐像素等价; 复活由 test_no_glow_ghost 拦截。

    # ── 信号连接 ──────────────────────────────────────

    def connect_signals(self):
        self.chat_view.message_sent.connect(self._handle_user_message)
        self.chat_view.image_sent.connect(self._handle_image_message)
        self.chat_view.stop_requested.connect(self._handle_stop)
        self.chat_view.call_toggled.connect(self._handle_call_toggle)
        self.chat_view.voice_toggled.connect(self._handle_voice_toggle)
        self.chat_view.pet_toggled.connect(self._handle_pet_toggle)
        self.chat_view.speak_stop_requested.connect(self.voice_service.stop_speaking)
        self.chat_view.wechat_toggled.connect(self._handle_wechat_toggle)
        self.chat_view.wechat_revoke_requested.connect(self._handle_wechat_revoke)
        self.theme_changed.connect(self._propagate_theme)

    def _refresh_titlebar(self):
        """重下发标题栏的角色色(P4-3) —— 条上那几件 + v4 徽记

        两个调用点, 缺一个就是"只跟一半":
          · _refresh_theme_surfaces() —— 切主题。角色色按模式折叠(浅色档取
            light_primary), 不重发则浅色档留着深色档的色;
          · _update_persona_ui() —— 切角色(唯一漏斗)。不重发则条上还亮着上一个
            角色的色, 而同屏的 Rail / 输入行 / 角色头部都已换好(P3C-3 同款病)。

        前四件(◆ logo / ⚙ ─ ✕ / PURESIS / // 角色名)的色由 get_titlebar_style()
        从**条**统一下发(这几件身上零内联表), 所以这里给条设一次就够。

        ⚠️ "零内联表"**只对上面点名的这几件成立**, 不是条内的通则 —— 条内还有
        **两件不跟条走**(别照"零内联表"这个说法外推):
          · v4 徽记 —— NeonBadge.set_color() 把色烘进它**自己**的样式表, 必须单独
            再喊一声(与 _refresh_theme_surfaces 里头部风格标签那段同理);
          · StatusDot —— 自绘, 色是 sw_decor 里的类常量(状态语义色), 本轮不动。

        (微信状态原先是第三件"运行期不跟条走"的 —— P4 微信批次已收口: 它现在
        只认条的 [wxState="..."] 规则, 归到"跟条走"那半边, 这里不再单列。)

        条**下沿**那道 3px 分隔线是**第四件**(P5-A 收口): 它取的是同一份角色色, 但
        压根不是条的子控件(main_layout 里另占一行)。同样归这里 —— 它自绘且**没有
        定时器**, 不会自己重画, 不踢这一脚就留着上一个角色/上一档主题的色。
        """
        self._titlebar.setStyleSheet(get_titlebar_style())
        self._titlebar_version_badge.set_color(resolved_tokens()["primary"])
        self._neon_divider.update()

    def _refresh_theme_surfaces(self):
        """重下发**构造期烘死**的那几面: 标题栏 + 角色头部(P3C-1c)

        这两面在 init_ui 里按当时的令牌烘死(_create_titlebar → get_titlebar_style,
        _create_persona_header), 原先**只有 _propagate_theme 刷**, 于是启动路径漏刷:
        ui.theme=light 的用户重启后标题栏/角色头部仍是 #1c1230(实测, 手动切一次才
        正常)。与 ChatView.refresh_theme 同理 —— **只由 apply_theme() 调用**(P3C-1d):
        它是"主窗口自身各面反映当前主题"的唯一出口, 启动与切换都必经它; 在
        _propagate_theme 里再刷一遍是冗余且零覆盖的重复(实测删掉它三条用例全绿)。

        角色头部那段原来挂着 `isVisible()` 守卫, 这里**去掉** —— 头部在
        _create_persona_header 末尾是 hide() 的, 而 __init__ 里 _update_persona_ui()
        排在 apply_theme() **之后**, 所以启动那一刻它必然还不可见,
        守卫会让整段被跳过(那正是本缺陷的一半)。给隐藏控件下发样式表本就无害。
        """
        # 标题栏的角色色(◆ logo / ⚙ ✕ 的 hover / v4 徽记)整段走这一个出口
        self._refresh_titlebar()
        if hasattr(self, '_persona_header'):
            self._persona_header.setStyleSheet(get_persona_header_style())
            text_styles = get_persona_header_text_styles()
            self._header_name.setStyleSheet(text_styles["name"])
            self._header_desc.setStyleSheet(text_styles["desc"])
            if hasattr(self, '_header_tagline'):
                self._header_tagline.setStyleSheet(text_styles["tagline"])
            # P4-2: 风格标签的色**随模式折叠**(深色 primary / 浅色 light_primary),
            # 所以切主题必须重下发 —— 它是 set_color() 烘进控件**自己**样式表的,
            # 不在这几条 QSS 的覆盖范围内。角色名取自 _update_persona_header 记下的
            # 那个; 启动路径上 apply_theme() 跑在 _update_persona_ui() **之前**,
            # 那时还没有角色名, 于是这里用 getattr 缺省空串跳过(与上面去掉
            # isVisible() 守卫是同一类"构造顺序"问题, 别改成无条件调用)。
            pn = getattr(self, "_header_persona", "")
            if pn:
                self._header_style_badge.set_color(
                    _resolve_persona_accent(pn, resolved_tokens()["mode"]))

        # 桌宠浮层(P5-A 补): 它的名字色/光晕/菜单底也是**构造期按当时的令牌烘死**的,
        # 与标题栏/角色头部同一类。两个轴各一个漏斗(与主窗口那套一致):
        #   · 角色轴 —— _update_persona_ui() → pet_overlay.set_persona()(那边内部
        #     自己调 apply_theme, 不经过这里);
        #   · 模式轴 —— 本方法。不补这一脚, 切主题后浮层名字/菜单底/光晕留着上一档
        #     的色(浮层是常驻顶层窗口, 不像抽屉那样切主题会被拆掉重建)。
        # hasattr 是**必需**的: __init__ 里 apply_theme() 在 :124, 而 pet_overlay 在
        # :150 才建 —— 启动那一刻它还不存在(与 _handle_pet_toggle 同一口径)。
        if hasattr(self, 'pet_overlay'):
            self.pet_overlay.apply_theme()

    def _propagate_theme(self, theme_name):
        """广播主题变化到所有子组件"""
        self.settings_panel.apply_theme()
        # 设置面板的角色卡片同理: 它整张是按**当时的主题**烘出来的(卡片底/描边取
        # 旧 Theme 的 bg_card/border), 而面板是常驻的、不像抽屉那样切主题就被拆掉
        # 重建 —— 不在这里重灌, 浅色档下那几行卡片会留着深色档的底。
        self._refresh_settings_persona_cards()
        # 窗口底(QWidget#centralWidget 的渐变/描边)原先在这里也抄了一份 —— **已删**
        # (P5-A): 那条 QSS 现在只有两个调用点, 都写在 _apply_window_base() 的说明里;
        # _on_theme_switch 必先走 apply_theme(), 这里再发一遍是冗余且零覆盖的重复
        # (与 P3C-1d 删掉本方法里那两行 chat_view.refresh_theme() 同一个裁定)。
        # 主题变化时把抽屉都拆掉(颜色按主题烘在内容里), 下次打开时重建。
        # 集合同样只认 _DRAWER_WIDTHS: 加第四只抽屉时这里不用再补一行。
        if any(getattr(self, a, None) is not None for a in self._DRAWER_WIDTHS):
            # 抽屉被拆, Rail 上的激活态要一并重算 —— 否则留下悬空的勾选/高亮。
            # 设置面板不销毁, 它开着就把"设置"这个激活态还给它。
            self._reset_nav_except("settings" if self.settings_panel.is_expanded else "chat")
        for attr in self._DRAWER_WIDTHS:
            self._dispose_drawer(attr)
        # 图标栏样式由 glass_qss 的 #GlassRail* 契约提供, 无需逐个下发按钮样式;
        # 但要重刷整棵树(样式 + 图标墨色), 否则 QSS 不会按新令牌重新解析
        self._refresh_rail()

        # 主窗口**自身**的主题面(chat_view 那几处玻璃根 + 标题栏 + 角色头部)
        # 不在这里刷 —— 归 apply_theme()(P3C-1c/1d 裁定): 切换路径 _on_theme_switch
        # 必先走 apply_theme()(set_theme → apply_theme → theme_changed.emit → 这里),
        # 它是唯一出口。本方法只负责**附属面板/抽屉**这部分: settings_panel 重刷、
        # 抽屉销毁重建(颜色烘在内容里)、Rail 重刷、激活态复位。
        # 曾经这里还各留了一行 chat_view.refresh_theme() 与 _refresh_theme_surfaces(),
        # 两处都是冗余且零覆盖(实测删掉后三条用例全绿) → 已删, 别再加回来。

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
                # A 线 P3: 分享型主动消息投递成功后才标记"已分享"，否则素材留到下次
                try:
                    self.chat_manager._get_proactive(
                        self.chat_manager.current_session.persona_id
                    ).ack_proactive(result)
                except Exception:
                    pass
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
            from ..utils.path_utils import data_root
            state_path = data_root() / "cache" / "db_state.json"
            last_vacuum = None
            if state_path.exists():
                try:
                    with open(state_path, "r") as f:
                        last_vacuum = json.load(f).get("last_vacuum")
                except Exception:
                    pass

            from datetime import datetime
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
            # 用 get_running_loop 而不是 get_event_loop：3.12 起后者在没有运行中的
            # 循环时会 DeprecationWarning，3.14 直接 RuntimeError。这里分两种情形：
            #   - 有运行中的循环（qasync 常态）：挂个 task，不阻塞 UI；
            #   - 没有（单元测试 / 退出期间）：asyncio.run 跑完即可。
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                asyncio.ensure_future(rt.update_all())
            else:
                asyncio.run(rt.update_all())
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
            # 不传 deepseek_model —— 它是对话模型（v4-pro），不支持图像理解。
            # 视觉模型由 vision_service 自己从配置的 deepseek_vision_model 取。
            image_desc = describe_image_base64(image_base64)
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
                self._update_pet_emotion(response.metadata)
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
        # P0 流式 TTS: 语音开启时走逐句流式(TTS 与 LLM 生成并行, 首音 -30~50%);
        # 任何异常回退旧非流式路径 —— 零功能损失
        import os
        if (os.environ.get('PURESIS_STREAM_TTS', '1') == '1'
                and self.config_manager.config.tts_enabled
                and self.config_manager.config.auto_speak):
            try:
                await self._async_handle_message_stream(text)
                return
            except Exception as e:
                logger.warning(f'流式 TTS 路径失败, 回退非流式: {e}')
        try:
            response = await self.chat_manager.get_ai_response()

            if response and response.content:
                self.chat_view.display_ai_response(response.content)
                self._maybe_speak(response.content)
                self._update_pet_emotion(response.metadata)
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
            logger.warning("API 请求超时 (60s)")
            self.chat_view.display_ai_response("[请求超时 — 请检查网络和API配置]")
            Toast.error(self, "API 请求超时")
        except Exception as e:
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

    def _handle_pet_toggle(self, checked):
        """输入行的宠物键 → 桌宠浮层的开合(P3C-4; 此前只有 show, 没有回来的入口)

        hasattr 守卫是**必需**的: 键在 init_ui 里就建好了, 而 pet_overlay 在 __init__
        末尾才建 —— 两者之间若有任何路径拨到这只键, 裸引用就是 AttributeError。
        (与 _tick_pet / _on_pet_clicked 同一口径。)
        已知残余: 用户走桌宠右键菜单的"隐藏"时不会回写按钮状态(那条路径直连
        hide(), 不经过控制台) —— 要同步得给 DesktopOverlay 加可见性回调, 属周边
        改造(P4/P5), 本轮只登记。
        """
        if hasattr(self, 'pet_overlay'):
            self.pet_overlay.setVisible(bool(checked))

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

    async def _async_handle_message_stream(self, text):
        """P0 流式 TTS 消费: get_ai_response_stream 逐句 → display 攒全文(不变) +
        每句推入流式 TTS(与 LLM 生成并行) —— 首音延迟 = LLM 首句 + 合成, 而非全文+合成"""
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        started = self.voice_service.speak_stream_begin(persona)
        if not started:
            # 有朗读在进行 —— 回退非流式(调用方 catch)
            raise RuntimeError('tts busy')
        parts = []
        metadata = None
        try:
            async for sentence in self.chat_manager.get_ai_response_stream(
                    is_call_mode=False):
                parts.append(sentence)
                clean = sentence.strip()
                if clean and not clean.startswith('['):
                    self.voice_service.speak_stream_sentence(clean)
            full_text = ''.join(parts).strip()
            if full_text:
                self.chat_view.display_ai_response(full_text)
                # pet_emotion 门禁: 调用处必须是 X.metadata 形态(直取入库消息)
                session = self.chat_manager.current_session
                if session and session.messages:
                    self._update_pet_emotion(session.messages[-1].metadata)
            else:
                self.chat_view.display_ai_response('[无回复 — 请检查API配置]')
        finally:
            self.voice_service.speak_stream_end()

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

    def _update_pet_emotion(self, metadata):
        """按助手消息的 metadata 拨桌宠表情

        情绪在**入库前**就被 `extract_pet_emotion` 剥走了(见
        chat_manager.get_ai_response), 所以正文里根本没有可扫的东西 —— 只能从
        metadata 拿。旧实现是 16 键中文子串扫描: 新机制下它**永不命中**(标记在
        入库前就剥走了, 形态又是方括号), 却会把 **AI 回复里**任何一处括号词
        (正文里随手写的"（微笑）"也算)当成情绪去拨桌宠; 而且它按 mapping 的
        **插入序**取第一个命中, 与 DesktopPet.react_to_text 取 matches[-1] 的
        裁定相反, 两处对"一句话里俩情绪"给出的答案不同而各自读着都合理。
        """
        try:
            if not hasattr(self, 'pet_overlay') or not metadata:
                return
            emotion = metadata.get("pet_emotion")
            if emotion:
                self.pet_overlay.set_emotion(emotion)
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

    def _refresh_rail_avatar(self, persona_name: str):
        """Rail 头像位接上人设图(原先只是个空圆, 注释写着"显示当前角色")"""
        from .chat_widgets import AvatarLabel
        path = AvatarLabel.get_avatar_path(persona_name)
        px = QPixmap(path) if path else QPixmap()
        self._rail_avatar._pixmap = (
            scale_pixmap(px, 30, 30, Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            if not px.isNull() else None)
        self._rail_avatar.update()

    def _refresh_rail(self):
        """Rail 全量刷新: 玻璃样式 + 图标墨色 + 头像

        图标必须重画: IconProvider 的缓存键是 f"{key}_{active}_{size}", 不含模式与
        角色色, 而 Rail 的图标是 init_ui() 里画的 —— 早于 apply_theme() 与
        set_persona_accent()。不清缓存 + 不重设图标, 浅色用户会一直看着深色墨画的
        位图(切主题/切角色都不会变), #GlassRailItem:checked 也一直用旧角色色。
        """
        from .glass_decor import apply_glass
        icons = IconProvider.instance(RAIL_ICON_PX)
        icons._cache.clear()
        for key, btn in self._nav_buttons.items():
            icon_method = getattr(icons, key, None)
            if icon_method:
                btn.setIcon(icon_method(active=btn.isChecked()))
        self._rail_avatar.update()
        apply_glass(self._sidebar)

    def _update_persona_ui(self, persona_name):
        self._persona_label.setText(f"// {persona_name}")
        self.chat_view._current_persona = persona_name
        self._update_persona_header(persona_name)
        # P2-3c: 令牌层角色专属色跟随; 未命中会回落默认角色并在 styles 里记 debug
        set_persona_accent(persona_name)
        # P5-A: 窗口底也得跟着重发 —— 令牌的 bg_start/bg_end 里揉进了普瑞赛斯的紫底
        # (PersonaAccent.bg_override, 仅深色档), 所以它不只是"主题面"。⚠️ 必须在
        # set_persona_accent **之后**(上面那行), 否则算出来的还是上一个角色的色。
        self._apply_window_base()
        # 令牌层变了 → 图标栏的样式(角色色)与图标墨色都得跟着重画
        self._refresh_rail_avatar(persona_name)
        self._refresh_rail()
        # P4-3: 标题栏同理 —— 条上那几件现在取的是**角色色**(令牌 primary/error),
        # 而它们是构造期按**旧 Theme 的霓虹常量**烘死的(neon_cyan/neon_pink: 与角色
        # 无关, 切角色永远不变)。改走令牌层之后就挂在同一个唯一漏斗上重发。
        self._refresh_titlebar()
        # P3C-3: 聊天区输入行同理 —— 它整段是 refresh_theme() 按**当时的令牌**烘出来
        # 的(发送键的实心角色色、工具键 hover、输入框 focus 边框), 不重发就会停在
        # 切角色前那个色。实测(离屏): 启动时角色已是普瑞赛斯, 发送键却还是银狼紫
        # #6f7bff —— 那次是构造期烘死的那一份, 与 Rail 同一个病(P2-3c 修过)。
        self.chat_view.refresh_theme()
        if hasattr(self, 'settings_panel') and self.settings_panel.is_expanded:
            self.settings_panel.apply_theme()
        # 设置面板「角色管理」页的卡片也要跟着高亮走(P4): 它是按**当时**的角色烘出来
        # 的(选中态 = 左色条 + 角色色底), 不重灌就会停在上一个角色上。挂在这里 =
        # 挂在**唯一漏斗**上 —— 不论从哪儿换的角色(抽屉卡片 / 设置页卡片 / Ctrl+1..4 /
        # Ctrl+P 开出抽屉再点 / 历史里点一条旧会话)都过这一行。构造期那一发
        # 也已经能刷 —— 面板在 init_ui 里先于它建好。
        if hasattr(self, 'settings_panel'):
            self._refresh_settings_persona_cards()
        # 桌面宠物同步人设
        if hasattr(self, 'pet_overlay'):
            self.pet_overlay.set_persona(persona_name)
            # 换完人还得把**这一格**的换装偏好读回来 —— 偏好是按角色分开存的, 只在
            # 启动那一刻读一次的话, "上次退出时停的不是这个角色"就永远读不到它。
            # 挂在这条唯一漏斗上 = 不论从哪儿换角色(抽屉卡片 / 设置页 / Ctrl+1..4 /
            # Ctrl+P / 历史里点旧会话)都过这一行。
            self._restore_pet_outfit()
        if hasattr(self, 'pet_engine'):
            self.pet_engine.set_persona(persona_name)
        # 四只抽屉的内容与 chrome 色都是**开抽屉那一刻**按当时的角色烘出来的:
        # 切角色时不重开, 里面的角色色/角色数据就还是上一个角色的(P3A-6 终审实测:
        # 切到流萤后 Rail 已换色, 角色/数据/历史三只抽屉的标题恒为旧霓虹青)。
        # 重开只针对**当前开着**的那只(至多一只, 互斥由 _on_nav_* 保证)。
        for attr, opener in self._DRAWER_OPENERS.items():
            d = getattr(self, attr, None)
            if d is not None and d.is_open:
                getattr(self, opener)()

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
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_and_raise()

    def show_and_raise(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        """关闭时保存会话、停止微信桥接并弹出确认对话框

        P5-B1: 确认框迁令牌层 —— 它是 P3A-6 漏掉的**第四处**(另三处在
        `history_panel` 的 删会话/新建/清空)。旧写法 `t = theme()` 逐字取旧 `Theme`
        的 `bg_card`/`text_primary`/`bg_hover`/`border`，hover 取 `t.neon_cyan`
        (#00e5ff, **与角色无关** —— 切角色纹丝不动)；现在取 `resolved_tokens()`，
        hover 取**角色色** `primary`。
        """
        # 保存当前会话和状态
        if self.chat_manager.current_session:
            self.chat_manager.storage.save_session(self.chat_manager.current_session)
            self.config_manager.set("state.last_persona", self.chat_manager.current_session.persona_id)
            self.config_manager.set("state.last_session_id", self.chat_manager.current_session.id)
        if hasattr(self, '_wechat_ctrl'):
            self._wechat_ctrl.stop()
        # QQ 桥接：先停监听再退。不 await —— 退出路径上等 IO 只会让窗口卡住，
        # 而 inbox 里的 pending 本来就是为了"进程随时可以死"设计的。
        _qq = getattr(self, "_qq_bridge", None)
        if _qq is not None:
            try:
                import asyncio
                asyncio.ensure_future(_qq.stop())
            except Exception:
                pass
            self._qq_bridge = None
        t = resolved_tokens()
        dialog = QMessageBox(self)
        dialog.setWindowTitle("退出确认")
        dialog.setText("您希望如何处理？")
        dialog.setInformativeText("隐藏到托盘：程序继续在后台运行\n退出程序：完全关闭应用")
        dialog.setIcon(QMessageBox.Icon.Question)

        # 自定义按钮
        tray_btn = dialog.addButton("隐藏到托盘", QMessageBox.ButtonRole.AcceptRole)
        exit_btn = dialog.addButton("退出程序", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        # #8 后半(对话框皮批次): 根/三只自建按钮/内部 QLabel(Qt 自建, findChildren
        # 逐只点名)全部认领名字 —— `QLabel`/`QPushButton` 裸类型在本子树内等价 `*{...}`。
        tray_btn.setObjectName("exitAskBtnTray")
        exit_btn.setObjectName("exitAskBtnExit")
        cancel_btn.setObjectName("exitAskBtnCancel")
        dialog.setObjectName("exitAskDlg")
        # 标签颜色走 palette 下发(QSS color 不沿树继承, 实测); 本框 label 规则本就
        # 无 font-size, 根规则不加字号。⚠️ 实测坑: 给 Qt 自建 QLabel setObjectName
        # **本身**就改变其 sizeHint 度量 ⇒ labels 必须零触碰。
        _pal = dialog.palette()
        _pal.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Inactive, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        for _lab in dialog.findChildren(QLabel):
            _lab.setPalette(_pal)

        # 设置按钮样式
        dialog.setStyleSheet(f"""
            QMessageBox#exitAskDlg {{
                background: {t['bg_card']};
                color: {t['text_primary']};
            }}
            QPushButton#exitAskBtnTray, QPushButton#exitAskBtnExit, QPushButton#exitAskBtnCancel {{
                background: {t['bg_hover']};
                color: {t['text_primary']};
                border: 1px solid {t['border']};
                border-radius: 6px;
                padding: 8px 20px;
                min-width: 80px;
            }}
            QPushButton#exitAskBtnTray:hover, QPushButton#exitAskBtnExit:hover, QPushButton#exitAskBtnCancel:hover {{
                border-color: {t['primary']};
                color: {t['primary']};
            }}
        """)

        dialog.exec()
        clicked = dialog.clickedButton()

        if clicked == tray_btn:
            self.hide()
            event.ignore()
        elif clicked == exit_btn:
            event.accept()
        else:
            event.ignore()

    # ── 主题应用 ──────────────────────────────────────

    def _apply_window_base(self):
        """主窗口最底下那层: 底/渐变/描边(P5-A)

        取值全走令牌 `bg_start`/`bg_end`/`border` —— 换皮前取旧 `Theme` 的
        `bg_gradient_start/end`(深色是紫底 `#1a1035`, 浅色是淡紫 `#ede4ff`),
        那是过渡态遗留; 令牌层给的才是 spec §3.1/§3.2 的蓝灰底与近白底。

        ⚠️ **为什么有两个调用点**(别把其中任何一个当冗余删掉): `bg_start`/`bg_end`
        **同时受角色影响** —— 普瑞赛斯的紫底来自 `PersonaAccent.bg_override`(仅深色档,
        在 `resolve()` 里换值)。所以它既要跟**主题**走, 也要跟**角色**走:
          · `apply_theme()` —— 主题的唯一出口(启动 + 切换都必经)
          · `_update_persona_ui()` —— 切角色的唯一漏斗
        实测(构造期烘死、切角色不重发的写法): 启动后窗口底仍是**银狼的蓝灰**
        `#101622`(y=400, 正好是 base 渐变在 0.533 处的插值), 而同一刻令牌层已是
        普瑞赛斯的紫 `#120c2b` —— 要手动切一次主题才变。P5-A 之前不露馅, 是因为
        旧 Theme 的底色与角色无关。

        ⚠️ **渐变的轴**不再硬写(P5): 那四个坐标由 `bg_gradient_line()` 换出来 ——
        它是令牌层 `BG_ANGLE` 唯一的消费口。改前这里是硬写的竖直, 而 `BG_ANGLE`
        却挂着 140°、注释写着"唯一真相源", **没有任何消费方**(全仓只有 `__all__`、
        它自己的注释、和一条 `assert BG_ANGLE == 140` 的测试 —— 常量对常量, 断不出
        没人用, 于是那句"真相源"是假的且一直绿着)。用户裁决: 竖直才是既定方向
        (spec §3.1 那支 140deg 从来没实现过, 而实现/像素门禁/验收都是竖直),
        故 `BG_ANGLE` 改 180 追认、渲染改成真读它, spec §3.1/§3.2 同步更正。
        **换出来的坐标与原来硬写的那四个数逐字节等价** ⇒ 本轮视觉零变化。

        门禁(tests/test_chat_theme_switch.py): 把 `BG_ANGLE` 拨到 90° 后 —— ①表里的轴
        必须跟着变(**不能**拿当前值比对: 竖直档"读常量"与"硬写"两串完全相同, 值比对
        分辨不出来) ②同一 y 上左右两点的像素必须不再同色(只断字符串证明不了"画的就是
        那层")。
        """
        from .design_tokens import bg_gradient_line
        gx1, gy1, gx2, gy2 = bg_gradient_line()
        tok = resolved_tokens()
        self.setObjectName("puresisMainWindow")
        self.setStyleSheet(f"""
            QMainWindow#puresisMainWindow {{ background: transparent; }}
            QWidget#centralWidget {{
                background: qlineargradient(x1:{gx1}, y1:{gy1}, x2:{gx2}, y2:{gy2},
                    stop:0 {tok['bg_start']}, stop:1 {tok['bg_end']});
                border: 1px solid {tok['border']};
                border-radius: 8px;
            }}
        """)

    def apply_theme(self):
        set_theme("day" if self.config_manager.config.theme == "light" else "night")
        self._apply_window_base()
        # 应用字体大小
        from .styles import apply_font_size
        apply_font_size(self.config_manager.config.font_size)
        # ★ 主题刷新的**唯一出口**(P3C-1c): 构造期烘死的两面在这里重发 ——
        #   ① chat_view 的玻璃根(滚动区那一支 + 输入行, 都走 apply_glass —— 那七处
        #      **主题面**已全部改由契约下发, 聊天区底自 P3C-5 起由 #GlassScroll 给;
        #      该文件里剩下的 setStyleSheet 都与主题无关, 见 ChatView.refresh_theme)
        #   ② 标题栏 + 角色头部(见 _refresh_theme_surfaces)
        # 切换路径 _on_theme_switch 必先走 apply_theme(), 所以 _propagate_theme
        # 不再重复下发(冗余会让"注释掉接线必须变红"的变异基线失效);
        # 启动路径(__init__ 的 init_ui(:93, 按 night 烘死)→ :105 apply_theme)只有这里。
        self._refresh_theme_surfaces()
        if hasattr(self, 'chat_view'):
            self.chat_view.refresh_theme()
            self.chat_view._messages_loaded = False
            self.chat_view.clear_messages()
            self.chat_view.load_messages()
