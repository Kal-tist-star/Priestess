"""聊天视图 V5 — N.E.K.O. 风格参考

视觉语言：柔和紫黑底 + 霓虹青渐变气泡 + 圆角毛玻璃输入区 + 紧凑布局
参考：Project N.E.K.O. 的 Steam UI 设计
"""

import os
from datetime import datetime
from enum import Enum

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton, QScrollArea, QFrame,
    QLabel, QSizePolicy, QGraphicsDropShadowEffect, QMenu, QApplication,
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer, QEvent
from PyQt6.QtGui import QColor, QPixmap

from .styles import (
    resolved_tokens, px_font, px_mono_font, px_family_font, get_menu_style,
    color_alpha,
)
from .layout_breakpoints import visible_input_tools, CHAT_MAX_WIDTH
from .design_tokens import FONT_SIZES
from .glass_decor import apply_glass
from .sw_decor import PixelLabel, PixelButton, NeonRing
from .bg_grid import BackgroundGrid
from .chat_widgets import AvatarLabel, AiBubble, WaveformWidget
from .dpi import scale_pixmap
from .chibi_pet import ChibiPet
from .radial_menu import RadialMenu


class CallState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"


class ChatView(QWidget):
    """聊天视图 — 主聊天区"""
    message_sent = pyqtSignal(str)
    image_sent = pyqtSignal(str, str)  # (text, base64_image)
    stop_requested = pyqtSignal()
    call_toggled = pyqtSignal()
    voice_toggled = pyqtSignal(bool)
    pet_toggled = pyqtSignal(bool)     # 桌宠浮层的开合(真正 setVisible 在 main_window)
    settings_requested = pyqtSignal()
    persona_switch_requested = pyqtSignal(str)
    wechat_toggled = pyqtSignal()
    wechat_revoke_requested = pyqtSignal()
    speak_stop_requested = pyqtSignal()

    def __init__(self, chat_manager, config_manager, parent=None):
        super().__init__(parent)
        self.chat_manager = chat_manager
        self.config_manager = config_manager
        self.call_state = CallState.IDLE
        self._messages_loaded = False
        self._current_persona = ""
        self._thinking_frame = 0
        self._game_chat_mode = False

        self.init_ui()

    def init_ui(self):
        self.setObjectName("chatArea")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── 消息滚动区 ──
        # 认领 #GlassScroll(P3C-5): 底由玻璃契约给(transparent → 透出主窗口渐变),
        # 契约从祖先链上最近的那一份来(见 init_ui 末尾的下发点说明)。
        # 认领与内联互斥: 滚动区自带一份样式表就落在**更近的一层**上 —— 它声明的
        # 属性会以更高优先级压过契约(就近级联覆盖, 不是"截断": 判据与实测见
        # tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_cascade_not_
        # truncation), 而且样式停在构造那一刻、切主题不刷新(P3C-1)。旧皮肤
        # get_scrollable_style() 的平底 bg_gradient_start 就此退场 —— 它同时也是
        # "聊天区底永远是旧主题口径"的来源。
        self.scroll = QScrollArea()
        self.scroll.setObjectName("GlassScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.msg_container = QWidget()
        # 不给消息容器写内联样式表(P3B-4): 它自己声明的属性(如 background)会压过
        # 契约里同名的那条, 于是气泡底全透 —— 就近级联覆盖的现场之一(机制见上面
        # 那条用例)。裸 QWidget 不设样式表时不画任何底, 与原先的
        # "background: transparent" 等价。
        self.msg_layout = QVBoxLayout(self.msg_container)
        self.msg_layout.setContentsMargins(20, 16, 20, 16)
        self.msg_layout.setSpacing(8)
        self.msg_layout.addStretch()

        # ── 居中包装层(P3C-5, spec §4.2「聊天居中 max-width 760」) ──
        # 夹在滚动区与消息区之间, 职责只有一条: 把消息列限宽并居中。它是**纯几何
        # 层** —— 零样式表、零 objectName 认领: 它一旦自带样式表, 就落在比
        # msg_container 更近的一层上, 声明的属性会压过那份契约(就近级联覆盖),
        # 而带可见底时更会当场盖住身后的渐变。
        #
        # ⚠️ **列的 stretch 因子是承重的**(实测): 只写 addStretch() + addWidget(列)
        # + addStretch() 时列因子为 0, qGeomCalc 把富余全给两个可扩展的 spacer, 列
        # 只拿到自己的 sizeHint —— 空消息流下就是左右边距合起来的 40px(实测), 限宽
        # 形同虚设、宽度还会随内容在 40~sizeHint 之间跳。给列**因子 1** 才是"先把
        # 富余分给列、由 maximumWidth 封顶, 封顶后剩下的回流给两侧" ⇒ 宽时恰好 760,
        # 窄时压到视口宽(也试过 1/1/1: 那会变成三等分, 列只有 ~1/3 宽, 不是限宽)。
        #
        # ⚠️ setWidget() 会把 autoFillBackground 打开(见下), 必须显式关掉。
        # 限宽值消费 layout_breakpoints.CHAT_MAX_WIDTH(此前零消费者)。
        self.msg_wrap = QWidget()
        wrap_layout = QHBoxLayout(self.msg_wrap)
        wrap_layout.setContentsMargins(0, 0, 0, 0)
        wrap_layout.setSpacing(0)
        wrap_layout.addStretch()
        wrap_layout.addWidget(self.msg_container, 1)
        wrap_layout.addStretch()
        # ⚠️ 只有 max 没有 min(plan Task 5 的 M5 登记): 极窄时内容会把列顶出视口
        # (列的最小宽由内容撑), 今天 setMinimumSize(900, 600) 使其不可达 —— 与
        # Task 4 登记③ 的窄档不可达同一处境。要治得先定"极窄档怎么办"这条口径。
        self.msg_container.setMaximumWidth(CHAT_MAX_WIDTH)

        self.scroll.setWidget(self.msg_wrap)
        # QScrollArea.setWidget() 会给"被滚动的那个 widget"打开 autoFillBackground
        # (Qt 的既定行为: 滚动内容按不透明处理)。包装层身上零样式表 ⇒ 没有 QSS 去
        # 接管它的底, 于是它按**调色板 Window 色**整块填 —— P3A-5 那条机制(视口
        # 按调色板画底)在**滚动区的 widget** 上的同款现场。
        #
        # ⚠️ 实测范围(别把它读成线上缺陷): **裸 ChatView(未挂主窗口)才是白板**
        # (本机 #efefef, 与深浅档无关); 真主窗口里包装层继承到的 Window 画刷
        # **alpha=0**(受 main_window 里 content 的 "background: transparent" 影响)
        # ⇒ autoFill 是**空操作**(把 autoFill 设 True, 真窗口采样像素与基线逐通道
        # 相同)。这行仍然保留: 纯几何层不该赌"环境调色板恰好透明" —— 裸视图/换宿主
        # 时它是实打实的白板, 而"什么都不画"本来就该由这层自己声明(门禁在裸视图上
        # 断它: tests/test_chat_glass.py::test_scroll_viewport_is_transparent_...)。
        # 别的滚动区没踩到, 是因为它们的 widget 自己挂着 "background: transparent"
        # (被 QSS 接管的底), 而这层**不许**有样式表。
        self.msg_wrap.setAutoFillBackground(False)

        layout.addWidget(self.scroll)

        # 背景六边形底纹
        # P3C-5 记账 | P5-T5 更新: 视口认领 #GlassScroll 之后是透明的, 于是这层底纹
        # (挂在滚动区上、被 lower 到视口之下)会从消息列两侧透出来 —— 它**仍在画**。
        # T5 摘的是**扫描线**那三层; 网格退场是**另一笔**(计划书 B3, 尚未执行, 且它写的
        # 「做法」没提 `test_chat_glass.py:3161` 这条门禁正读着 `chat.bg_grid`)。
        # 扫描线那层(原挂在视口**之上**)已随 P5-T5 整件退场: 它的 paintEvent 首行
        # 按 `theme().scanline_enabled` 早退, 而该令牌深浅两档都是 False ⇒ 从未画过一线;
        # ⚠️ `scanline_enabled` 令牌字段本身**还在**(长在旧 Theme 上; T7 登记)。
        self.bg_grid = BackgroundGrid(self.scroll)
        self.bg_grid.setGeometry(0, 0, 4000, 4000)
        self.bg_grid.lower()

        # ── 声波纹区域（通话中显示） ──
        self.waveform_widget = WaveformWidget(self)
        self.waveform_widget.hide()
        layout.addWidget(self.waveform_widget)

        # ── 通话状态文字 ──
        # P3C-7: 三处旧霓虹串(通话状态/思考中/■ STOP 的 #00e5ff 与 #ff2d78)已改
        # **认领契约** —— 控件零内联样式表, 色从玻璃根(ChatView, 见 refresh_theme
        # 的 apply_glass(self))下发, 切角色/切主题跟着走(换皮前它们是 PixelLabel/
        # PixelButton 的构造参数, 色烘在控件自己的样式表里, 切角色纹丝不动)。
        # 字号不写进契约: 10/11 都不在令牌三档的**档位**上(11 恰好等于 hint 档的
        # 值、10 在档外; 硬套档位会顺手改观感 —— 同径向菜单 16 档的裁定), 由控件的
        # apply_px_font(..., bold=) **登记**下发(P6 的 px 出口; 从前这里写的是
        # setFont(px_mono_font(...)), 那是烘焙式, 拨字号到不了它)。
        self.call_status_label = PixelLabel("", size=10, bold=True)
        self.call_status_label.setObjectName("GlassCallStatus")
        self.call_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.call_status_label.hide()
        self.call_status_label.installEventFilter(self)  # 朗读中点击可中止
        layout.addWidget(self.call_status_label)

        # ── 思考动画 + 停止按钮 ──
        # 不给思考行写样式表(P3C-7 删掉了那行 "background: transparent"): 裸
        # QWidget 不设样式表时不画底, 与它等价。而它**不能**再挂回去 —— 危险不在
        # "截断"(那个说法不准, 见 tests/test_smoke_glass.py::test_midlayer_
        # stylesheet_is_near_cascade_not_truncation), 在于**就近级联覆盖**: 那行的
        # 裸声明会被解析成 `* {…}`, 匹配到 thinking_label/stop_btn 这两个认领控件,
        # 且 depth 比契约近 ⇒ 它声明的属性直接压过契约(实测: 加回去之后 STOP 键
        # 按下时的底从实心 primary 变成 #000000)。
        # 判据是"中间层声明了契约也声明的属性, 且选择器匹配到子孙"。
        self.thinking_row = QWidget()
        self.thinking_row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        thinking_layout = QHBoxLayout(self.thinking_row)
        thinking_layout.setContentsMargins(28, 3, 28, 3)

        # 加载环(自绘, 每帧读令牌)
        self._loading_ring = NeonRing(self, size=28)
        thinking_layout.addWidget(self._loading_ring)

        self.thinking_label = PixelLabel("", size=11, bold=True)
        self.thinking_label.setObjectName("GlassThinkingLabel")
        thinking_layout.addWidget(self.thinking_label)
        thinking_layout.addStretch()

        self.stop_btn = PixelButton("■ STOP", bold=True)
        self.stop_btn.setObjectName("GlassStopBtn")
        self.stop_btn.clicked.connect(self._on_stop)
        self.stop_btn.hide()
        thinking_layout.addWidget(self.stop_btn)
        self.thinking_row.hide()
        layout.addWidget(self.thinking_row)

        # ── 底部输入区 ──
        # P3C-3: 六件控件全部改为**认领契约**(setObjectName), 样式(色/边框/圆角/
        # 内边距/hover/focus)与字号一律由 glass_qss 出, 下发点 = refresh_theme()
        # 对**本容器**的 apply_glass(见那里的说明)。尺寸/宽高留在代码里 ——
        # QSS 分不清单个控件的尺寸, 只有样式该进契约。
        #
        # 字形键/字数统计的**家族**由 setFont(px_family_font("mono")) 给 —— 刻意
        # **只给家族**: QSS 管不到家族(font-size 只改字号), 而三件套换皮前是等宽的
        # mono_font(...)。若不给, 它们会**悄悄**回落到默认无衬线 —— 与 P3C-2b 的
        # 裁定("用户报的是太大, 不是想换字体")冲突, 而本机离屏平台没有字体、
        # 像素门禁抓不到。
        #
        # **字号不在这里给**: 契约 #GlassIconBtn/#GlassSendBtn/#GlassInputHint 里
        # `font-size: {input_px|hint_px}px` 是 scaled_px(令牌, base) **现算**下发的,
        # 而 QSS 在 polish 时按"就近级联覆盖"把它压到控件字体上。从前这里写的是
        # setFont(px_mono_font(档)) —— 那个像素值**从未生效过**(死写入), 它只是
        # "看着像在给字号", 实际是同一属性的**第二个写入者**(谁赢取决于时序)。
        # 2026-09-15 清理: 四个 call site 全改成只给家族, 加 family 门禁钉住。
        # 档位仍与契约同源(sub / hint), 见 test_bubble_fonts_scale_from_one_source。
        self.input_container = QFrame()
        self.input_container.setObjectName("inputContainer")
        self.input_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        ia = QHBoxLayout(self.input_container)
        ia.setContentsMargins(12, 6, 12, 6)
        ia.setSpacing(8)

        # ── 角色 Chibi 头像（桌宠组件）──
        self.chibi_label = ChibiPet(size=48)
        ia.addWidget(self.chibi_label)

        # ── 输入框 ──
        self.input_field = QTextEdit()
        self.input_field.setObjectName("GlassInput")
        self.input_field.setPlaceholderText("输入消息... (Enter 发送, Shift+Enter 换行)")
        self.input_field.setMaximumHeight(110)
        self.input_field.setMinimumHeight(48)
        self.input_field.setAcceptRichText(False)
        self.input_field.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.input_field.installEventFilter(self)
        ia.addWidget(self.input_field, 1)

        # ── 字数统计 ──
        # 字号/颜色由 #GlassInputHint 契约给(超限态走动态属性选择器, 见
        # _update_char_count); setFont 只负责**家族**(等宽), 字号由契约钉住 ——
        # 与气泡同一套"两件套"(说明见上面输入区那段)。旧代码在这里
        # setFont(mono_font(9)), 颜色有两个写入者, 是 P3C-2/PT 白名单里最后三处
        # 豁免之一。
        self.char_count = QLabel("")
        self.char_count.setObjectName("GlassInputHint")
        self.char_count.setFont(px_family_font("mono"))
        self.char_count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        ia.addWidget(self.char_count)

        # ── 图片按钮 ──
        # 它**不在**[visible_input_tools] 的六个键里(那是 spec §4.1 定义的"工具组"),
        # 所以断点不治理它 —— 窄档也不收(它是"发图片"这一撰写动作的入口, 与发送键
        # 同类, 不是模式开关)。要收得先改纯函数的键集, 别在 _relayout_tools 里另立
        # 一套规则(见 tests/test_chat_glass.py::test_narrow_keeps_the_ungoverned_...)。
        self._pending_image = None  # base64 string
        self.image_btn = QPushButton("◇")
        self.image_btn.setObjectName("GlassIconBtn")
        self.image_btn.setFont(px_family_font("mono"))
        self.image_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.image_btn.setFixedSize(40, 40)
        self.image_btn.setToolTip("发送图片")
        self.image_btn.clicked.connect(self._pick_image)
        ia.addWidget(self.image_btn)

        # ── 行内工具组(spec §4.1) ──
        # 顺序 = 麦克风 · 通话 · 游戏模式 · 宠物 · ⋯(溢出) · 发送 —— 左→右的摆放顺序
        # 就是这里 addWidget 的顺序, 与 visible_input_tools(mode) 的元组顺序**同源**
        # (键名映射见 _tool_buttons; 档位只改显隐, 不改序)。
        # **相对 base 真正挪了位置的只有 ⋯**: 它原在输入框**左侧**(折叠菜单键),
        # 现按 §4.1 的固定顺序落到 宠物 与 发送 之间 —— 这是 Step 1 的顺序所必需。
        # chibi/输入框/字数统计/◇/发送 的相对位置一律没动(◇ 本来就在字数统计之后、
        # 发送之前; 四个新键插在 ◇ 与 ⋯ 之间)。
        #
        # 尺寸: 开关键 36×36、⋯ 36×36(沿用换皮前 ⋯ 的 36), ◇ 40×40、发送 48×40 ——
        # "开关"与"动作"差一档是刻意的视觉区分, 不是漏改。样式(色/边框/圆角/hover/
        # checked)一律认领 #GlassIconBtn, 尺寸留在代码里(QSS 分不清单个控件的尺寸)。
        # 家族: 行内**所有字形键**(含 ⋯/◇/↑)统一等宽(`px_family_font("mono")`) ——
        # **只给家族, 不给字号**: 字号由契约 #GlassIconBtn/#GlassSendBtn 现算下发
        # (2026-09-15 收口; 从前这里写 setFont(px_mono_font(档)), 那个像素值是**死
        # 写入** —— 实测删掉后家族门禁与 G3 都仍绿)。这
        # 是 P3C-4 定下的口径(此前 ⋯ 是 app 默认无衬线, 是唯一例外; 理由与门禁见
        # tests/test_chat_glass.py::test_input_row_glyphs_keep_the_mono_family)。
        #
        # 字形取 spec §4.1 那张图(🎙 ☎ 🎮 🐾): 与搬进来之前径向菜单里的图标同一套
        # emoji 口径(系统彩色字体渲染, 故契约的 color 对它们不显色 —— 选中态由
        # :checked 的光斑底 + 角色色边框表达, 那只键照样认领同一契约)。
        self.voice_btn = self._make_tool_key("🎙", "语音输入", checkable=True)
        self.voice_btn.toggled.connect(self._on_voice_toggled)
        self.call_btn = self._make_tool_key("☎", "通话模式", checkable=True)
        self.call_btn.toggled.connect(self._on_call_toggled)
        self.game_mode_button = self._make_tool_key("🎮", "游戏模式", checkable=True)
        self.game_mode_button.toggled.connect(self._on_game_mode_toggled)
        self.pet_btn = self._make_tool_key("🐾", "显示/隐藏桌宠", checkable=True)
        self.pet_btn.toggled.connect(self._on_pet_toggled)
        for _btn in (self.voice_btn, self.call_btn, self.game_mode_button, self.pet_btn):
            ia.addWidget(_btn)

        # ⋯ = 溢出菜单(只装搬不进行内的那两项: 微信连接 / 搜索消息)
        # 注: 上面的 ◇ 与下面的 ↑ **没走 _make_tool_key** —— 它们尺寸不同(40/48 宽)
        # 且 ↑ 认领的是另一个契约(#GlassSendBtn), 只共用"同一形状"而已; 这是有意
        # 不一致, 不是漏迁移(工厂只覆盖六个 36×36 的 #GlassIconBtn 工具键)。
        self.tool_menu_btn = self._make_tool_key("⋯", "更多功能")
        self.tool_menu_btn.clicked.connect(self._show_tool_menu)
        ia.addWidget(self.tool_menu_btn)

        # ── 发送按钮 ── 底 = 角色专属色实心 + 墨色(spec §4.1): 换皮前是
        # get_neon_button_style("primary") 的霓虹青渐变, 与角色无关(P3C-3)
        self.send_btn = QPushButton("↑")
        self.send_btn.setObjectName("GlassSendBtn")
        self.send_btn.setFont(px_family_font("mono"))
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setFixedSize(48, 40)
        self.send_btn.clicked.connect(self._send)
        ia.addWidget(self.send_btn)

        # 断点键名 → 控件(唯一映射表): _relayout_tools 只认这张表, 键名与
        # layout_breakpoints.visible_input_tools 的元组逐字对应(测试侧另有一份
        # 独立字面表, 免得两边一起错)。
        self._tool_buttons = {
            "mic": self.voice_btn, "call": self.call_btn,
            "game": self.game_mode_button, "pet": self.pet_btn,
            "more": self.tool_menu_btn, "send": self.send_btn,
        }
        # 当前行内工具组的档位(None = 还没算过 → 首次调用必定应用一次)。
        # memo 的代价(约束, 写在这里免得后人踩): **档位内不幂等** —— 同档再次调用
        # 直接返回, 不会纠正"有人绕过本函数改过的可见性"。今天没有这种写者(六个键
        # 的可见性只有 _relayout_tools 一处); Task 5/7 若加"藏 X 显 Y"这类状态,
        # 请同样收在本函数里, 或改档位(否则状态会跨档残留)。
        self._tools_mode = None

        layout.addWidget(self.input_container)

        # ── 隐藏代理键(不进行内布局, 只作开关状态的载体) ──
        # wechat: 微信桥接的入口在 ⋯ 菜单里, 但**状态**在 main_window 手上(它按
        # wechat_btn.isChecked()/setChecked 驱动 start/stop), 故留一只不可见载体键。
        # game_chat_btn: 只记 _game_chat_mode 这个内部标志 —— 与"游戏模式"(屏幕监控
        # + Ctrl+G 那一只)不是一回事, 两者名字相近, 别再合并。
        self.game_chat_btn = QPushButton()
        self.game_chat_btn.setCheckable(True)
        self.game_chat_btn.toggled.connect(self._on_game_chat_toggled)

        self.wechat_btn = QPushButton()
        self.wechat_btn.setCheckable(True)
        self.wechat_btn.toggled.connect(self._on_wechat_toggled)

        # 思考动画定时器
        self.think_timer = QTimer(self)
        self.think_timer.timeout.connect(self._animate_thinking)

        # 字数统计
        self.input_field.textChanged.connect(self._update_char_count)

        # ── 消息区契约样式下发(P3B-4) ──
        # 气泡/时间戳是动态创建的, 样式表只需在消息区下发一次(后插入的子控件会被
        # 重新 polish)。但**挂在哪一层**是硬要求, 实测口径如下(minimal repro 三组
        # 对照, P3B-4):
        #
        #   ⚠️ 机制口径 P3C-7d 改准(审查读 Qt 5.15.2 的 qstylesheetstyle.cpp +
        #   合成树实测, 判别表见 tests/test_chat_glass.py::test_midlayer_
        #   stylesheet_is_near_cascade_not_truncation): Qt **合并**祖先链上所有
        #   样式表(沿 parentObject 走, 与本层有没有样式表无关), 合并时按远近赋
        #   depth ⇒ **越近的层优先级越高, 且先于选择器特异度**; 无选择器的裸声明
        #   会被解析成 `* {…}` ⇒ 匹配整棵子树。
        #   所以中间层不是"截断送达", 而是**就近级联覆盖**: 它**声明了的**属性、
        #   且选择器匹配到子孙的, 直接压过契约(实测: 近处的 `QWidget` 类型选择器
        #   都压得过远处的 `#Target` ID 选择器); 没声明的属性照常从契约来 ——
        #   这正是"恰好 `background: transparent` 出事、而别的不出事"的原因。
        #
        # 所以: ①下发点取 msg_container(消息行的直接容器), ②**消息行里不得再给
        # 容器写内联样式表** —— 这是 main_window._rebuild_drawer_content 记下的同一
        # 条口径(builder 不得再给内容面写内联样式表, 谁后写谁生效)。
        # 原本这四处写的 "background: transparent" 恰好就是压过气泡底的那四层
        # (裸声明 → `*` → depth 更近), 必须让开; 裸 QWidget 不设样式表时不画底,
        # 观感等价。
        #
        # 不直接挂在 self.scroll 上的原因(P3C-5 复述): apply_glass 就是"给这一层写
        # 一份样式表", 挂到滚动区就等于说"滚动区自己带样式表" —— 它声明的属性
        # (如 #GlassScroll 的 background: transparent)会以更近的 depth 压过祖先
        # 那份契约里同名的那条(就近级联覆盖)。
        # 滚动区的底改由**祖先**那份契约里的 #GlassScroll 给。
        apply_glass(self.msg_container)

        # ── 滚动区的契约从哪来(P3C-5 的下发形状) ──
        # 滚动区与消息区是**两兄弟分支**, 不是一条链: 滚动区的父是 ChatView, 消息区
        # 的父是包装层(在视口里)。所以消息区那份契约根本到不了滚动区 —— 要让
        # #GlassScroll 送到滚动区, 玻璃根得**上移到 ChatView**(apply_glass(self),
        # 见 refresh_theme), 让滚动区作为它的后代收到。三处的分工:
        #   · ChatView(玻璃根, 在 refresh_theme 里下发)→ 覆盖滚动区/视口/包装层这一支
        #   · msg_container(这里 + clear_messages)→ 消息行与气泡那一支
        #   · input_container(在 refresh_theme 里)→ 底部输入行那一支
        # 三份样式表内容同源(同一个 glass_qss), 谁离得近谁生效, 不是三个真相。

        # 构造期与主题切换共用的**唯一**样式出口(必须放在最后: 上面这些控件得先存在)
        self.refresh_theme()

    def refresh_theme(self):
        """按**当前**主题重下发本视图的全部样式 —— **构造期与主题切换的唯一出口**

        P3C-1(用户实测报障): 这一批 setStyleSheet 原先散在 init_ui 里——**构造期
        下发一次, 此后永不刷新**, 而 main_window._propagate_theme() 一行都没碰
        chat_view。于是切"浅紫白天"只换掉一半界面: 玻璃件(气泡/抽屉/Rail/角色头部)
        走 glass_qss 每次按新令牌重新出图, 跟得上; 而这批内联样式表永远停在构造
        那一刻的深色 —— 实测切浅色后聊天区底仍是 #1a1035、输入行 #221840、发送键
        #00d0e7, 白气泡贴在深底上。

        所以样式来源只能有这一处, 且**构造与切换必须共用它**: 新增内联样式表时写在
        这里, 别再写回 init_ui(写回去就是同一个 bug 的第二份拷贝)。往返是好的
        —— 重下发按当前令牌取值, 浅→深也能完整回去。

        P3C-3: **输入行整段改走玻璃契约** —— 这里不再给那一批控件写任何内联样式表,
        只对**输入行容器**调一次 apply_glass: 容器的样式表在祖先链上离那些控件最近,
        depth 压过更远处的任何一份, 于是它的子控件(含后加的, 如 P3C-4 的四个工具键)
        全部吃到(机制与判别表见 init_ui 里"消息区契约样式下发"那段)。
        别改成逐件 setStyleSheet —— 那既会就近压过契约里同名的属性,
        又会退回"两个来源"。

        **准入线**: 这里只放**没有别的重建路径**的面 ——
        - **本视图自己**(P3C-5 起): 滚动区那一支的玻璃根。滚动区认领 #GlassScroll
          后身上零样式表, 它的底只能从祖先那份契约来(见 init_ui 里"滚动区的契约从
          哪来"那段); 而它也没有第二个重建路径 —— 不在这里重发就再没机会(切角色
          也走本函数, 见 _update_persona_ui)。P3C-5 之前这里是滚动区旧皮肤的
          `setStyleSheet(get_scrollable_style())`: 那是**内联**, 且是"聊天区底永远
          读旧主题"的来源 —— 整条移出去, 不是留着兜底(留着就是两个来源)。
        - 输入行容器: 同上(契约只在这里下发)。
        - 字数统计的超限态: 它是**同一份契约**上的动态属性, 重发后必须按当前文本
          重算(否则被按回常规色)。
        不并进来的两处:
        - `apply_glass(self.msg_container)`: 消息区**另有重建路径** ——
          apply_theme() 每次切换都 clear+load 重排消息, clear_messages() 里已经
          apply_glass 一次; 并进来就是同一件事的第二份拷贝(与"令牌来源不同"无关,
          输入行容器用的是同一个来源)。
        (原第三处 "不并进来" 的 thinking_row `background: transparent` 已随 P3C-7
        删掉 —— 思考行三件套改认领契约后, 那行的裸声明(→ `*`)会以更近的 depth
        压过契约里的同名属性。机制与判别表见 init_ui 里"消息区契约样式下发"那段。)
        """
        # 玻璃根(滚动区那一支): 一次下发覆盖 滚动区/视口/包装层 —— 别改成
        # apply_glass(self.scroll)(那等于给滚动区一份自己的样式表: 它声明的属性
        # 会以更近的 depth 压过本份契约里同名的那些)
        #
        # ⚠️ 本份契约在**这一支**实际只有 `#GlassScroll` 一条规则可达(其余规则服务
        # 的是消息行与输入行那两支) —— 每次切主题都要重解析/重 polish 这一整份
        # (~10KB)。将来若要抽"滚动区专用表", 入口就在这里(plan Task 5 的 M1 登记)。
        apply_glass(self)
        # 输入行: 契约 + 令牌, 一次下发整条行
        apply_glass(self.input_container)
        # 字数统计的底**另有一态**(>80% 变 error 色), 由它按当前文本重算 ——
        # 否则重下发会把这个态按回常规色(#GlassInputHint 的 [over] 规则)。
        self._update_char_count()

    def _make_tool_key(self, glyph, tip, checkable=False):
        """建一只行内工具键 —— 认领 #GlassIconBtn, 尺寸/家族留在这里

        样式(色/边框/圆角/hover/:checked 光斑)全部由契约出; 尺寸与家族 QSS 管不到。
        家族统一等宽(口径见 init_ui 输入区那段与 family 门禁)。
        checkable 由调用方给: 四个工具键是开关(语音/通话/游戏/宠物), 而 ⋯ 与 ◇ 是
        按钮 —— 全勾选的话, 点一下 ⋯ 就陷进一个再也弹不出来的 checked 态。
        """
        btn = QPushButton(glyph)
        btn.setObjectName("GlassIconBtn")
        btn.setFont(px_family_font("mono"))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedSize(36, 36)
        btn.setToolTip(tip)
        btn.setCheckable(checkable)
        return btn

    # ── 断点: 工具组显隐(spec §4.2) ────────────────────

    def _relayout_tools(self, mode):
        """按档位显隐行内工具组 —— **只改可见性, 不重建控件**; 跨档才动手

        返回 True 表示档位变了(真的重排了), False 表示同档空转。
        ⚠️ 这个返回值目前是 **test-facing**(生产侧没有消费者, main_window 不看它):
        门禁靠它证明"同档空转/跨档才动手"。Task 5 若要用它做别的判断, 先想清楚
        "空转"的语义(见 init_ui 里 memo 那条约束: 档位内不幂等)。

        **由 main_window 的 resizeEvent 转达**(取宽度 → 问档位 → 调这里): 本视图
        不监听自己的 resize —— 档位只由窗口像素宽决定(layout_breakpoints 的立论),
        两侧各算一次就是两套真相。

        "跨档才执行"不是优化而是必须: resizeEvent 在拖窗口时**每个像素**都会到,
        不空转就是每像素重排一次布局。

        不重建控件的原因: 四个开关键的状态属于用户(语音/通话/游戏/宠物) —— 重建会
        把开着的游戏模式悄悄关掉。所以这里只有 setVisible。

        窄档的**已知取舍(照纯函数字面执行, 别默默改 spec)**:
          · _NARROW_TOOLS 不含 "more" → ⋯ 在窄档被隐藏。溢出菜单两项里因此**只有
            微信连接**失去入口(搜索消息另有窗口级 `Ctrl+F`, 任何宽度都有效, 且写在
            快捷键面板里 —— 见 main_window.py:265 与 ui_enhancements 的快捷键表);
            菜单**正开着**时收进窄档也不会把它收走(它是顶层窗口, 按 Esc 或重新点一次
            ⋯ 即关)。
          · 于是 spec §4.2 那句"工具组**收进 ⋯**"在窄档并不成立: 工具是被**隐藏**
            的, 不是搬进菜单 —— 菜单入口本身也在这批里被隐掉了。要改成"真收进"得先
            改 layout_breakpoints._NARROW_TOOLS 与它的门禁(那是 spec 口径变更)。
          · 主窗口 setMinimumSize(900, 600) → 真实窗口拖不到 800 以下, 故窄档在
            **交付形态下不可达**(只有测试造得出)。要么降下界、要么把断点抬到 900,
            属 spec 口径, 本轮只登记。

        另: ◇(图片) 与字数统计**不**在这一组里(不在 §4.1 的工具组定义内), 窄档照旧
        显示 —— 口径与理由见 tests 的 test_narrow_keeps_the_ungoverned_input_...。

        **"只动必要的控件"是硬要求, 不是优化**: setVisible 会触发 ensurePolished,
        而 Qt 的 QSS 样式数据是**首次 polish 那一刻**烘下来的 —— 谁在窗口 show() 之前
        被拨过, 谁就把那一刻的令牌带进 show 之后(实测: ChatView 构造期令牌层还停在
        light —— settings_panel 的构造会把模式翻成 light, 之后 apply_theme 才归位;
        于是四只新键在深色档下画成**浅色**的底与墨, 而同一行里没被拨过的 ◇ 正常)。
        跳过"已经是目标状态"的键, 宽/中档下这一发就变成纯空转, 谁都不会被提前
        polish —— 这也正是启动路径(1200px → wide)不受该坑影响的原因。
        由此定下的**不变量**: 首次调用**不得需要把某只键显示出来** —— 今天恒成立
        (六键初始都是可见态, 首调最多只会隐藏), 而"跳过已是目标状态的键"正好保证了
        它。提前**隐藏**无害: 被隐藏的键之后重新显示时取到的是**当时**的令牌(窄档
        启动 → 放宽的场景实跑过, 四只键都正确) —— 所以"窄档启动"不是残余, 不需要
        为它做任何事; 真正要守的只有上面这条不变量。

        反面教材留档: 曾在 setVisible 之后加 unpolish/polish 想"事后补救" —— 在
        **本函数**里它无效(构造期跑在 apply_theme() 之前, 那一刻令牌层还停在 light,
        烘出来的还是浅色; 加与不加像素完全一致); 同样的三行放到 refresh_theme() 那种
        "切换之后"的位置才会生效 ⇒ 说明那是**治标**: 这里要的是"别提前显示"(去因),
        不是"显示之后再烘一次"(补果)。
        """
        if mode == self._tools_mode:
            return False
        self._tools_mode = mode
        visible = set(visible_input_tools(mode))
        for key, btn in self._tool_buttons.items():
            want = key in visible
            if (not btn.isHidden()) == want:
                continue
            btn.setVisible(want)
        return True

    # ── 折叠菜单 ──────────────────────────────────────

    def _show_tool_menu(self):
        """⋯ 溢出菜单 —— 只装**没搬进行内**的两项(微信连接 / 搜索消息)

        语音/通话/游戏已搬成行内键(P3C-4), 菜单里再留一份就是同一功能的两个入口,
        其中一个还看不到当前开关态。
        菜单对象被缓存(只建一次) → 每次弹出都走 popup(), 由它按**当前令牌**重出
        各项样式(P3C-3c 修的真缺陷)。搬运时**不许**绕开 popup: 一旦换成直接 show,
        项的内联样式表就永远停在首次构造那一刻的角色色。
        """
        if not hasattr(self, '_radial_menu'):
            self._radial_menu = RadialMenu(self)
            self._radial_menu.add_item("🔍", "搜索消息", self._show_search)
            self._radial_menu.add_item("💬", "微信连接", lambda: self.wechat_btn.toggle())
        center = self.tool_menu_btn.mapToGlobal(self.tool_menu_btn.rect().center())
        self._radial_menu.popup(center)

    # ── 工具按钮代理 ──────────────────────────────────

    def _on_voice_toggled(self, checked):
        self.voice_toggled.emit(checked)

    def _on_call_toggled(self, checked):
        self.call_toggled.emit()

    def _on_game_chat_toggled(self, checked):
        self._game_chat_mode = checked

    def _on_game_mode_toggled(self, checked):
        self.chat_manager.set_game_mode(checked)
        if checked:
            self.chat_manager.start_screen_monitoring()
        else:
            self.chat_manager.stop_screen_monitoring()

    def _on_pet_toggled(self, checked):
        """宠物开关: 本视图只**转达**(桌宠浮层是 main_window 的 pet_overlay)

        桌宠自己的右键菜单里只有"隐藏", 没有回来的入口 —— 这只键是第一个双向开关。
        """
        self.pet_toggled.emit(checked)

    def _on_wechat_toggled(self, checked):
        self.wechat_toggled.emit()

    def _on_wechat_revoke(self):
        self.wechat_revoke_requested.emit()

    # ── Chibi 情绪切换 ────────────────────────────────

    def set_chibi_emotion(self, emotion: str = "default"):
        mapping = {
            "default": "默认", "happy": "开心", "smug": "得意",
            "thinking": "思考", "surprised": "惊讶", "angry": "生气",
            "sad": "伤心", "love": "爱",
        }
        self.chibi_label.set_emotion(mapping.get(emotion, "默认"))

    # ── 事件处理 ──────────────────────────────────────

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def eventFilter(self, obj, event):
        """本控件**唯一**的事件过滤器 —— 这里的重定义曾经吃掉"回车发送"

        历史上此处与文件后半段各定义了一份 `eventFilter`(回车发送 / 朗读中点击中止),
        Python 后定义者覆盖前者 → 回车那条**从未生效**(实测: 回车只插换行, 发件数 0,
        输入框剩 '\n测试一'), 而输入框 placeholder 一直写着"Enter 发送"。
        两份合并为一份; 另加全仓门禁 tests/test_no_shadowed_methods.py: 同一个类里
        不得重定义同名方法(全仓扫过, 这一处是唯一的)。
        """
        # ① 朗读中点击状态标签 → 请求中止朗读
        if (obj is self.call_status_label
                and event.type() == QEvent.Type.MouseButtonPress
                and self.call_state == CallState.SPEAKING):
            self.speak_stop_requested.emit()
            return True
        # ② 输入框回车发送: Shift+回车换行, Ctrl+回车同 spec §快捷键(发送)
        # getattr 不是防御性写法, 是**必需**: 本过滤器在构造期就装到了
        # call_status_label 上(它比 input_field 早建), 那期间
        # 到达该标签的 polish/paint 事件会走到这一行, 直接写 `obj is
        # self.input_field` 会抛 AttributeError(实测构造一次连撞数条, 被日志
        # 记成"未捕获的异常"; test_chat_glass 里那条 construction_window 用例钉住)。
        field = getattr(self, "input_field", None)
        if field is not None and obj is field and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    return False  # 放行 → QTextEdit 自己插换行
                self._send()
                return True
        return super().eventFilter(obj, event)

    def _pick_image(self):
        """选择图片文件"""
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "选择图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.gif *.webp *.bmp)"
        )
        if not path:
            return
        import base64
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("utf-8")
        self._pending_image = data
        # 显示预览
        fname = os.path.basename(path)
        self.image_btn.setText("📎")
        self.image_btn.setToolTip(f"已附加: {fname}")
        print(f"[ChatView] 已附加图片: {fname} ({len(data)} bytes base64)")

    def _send(self):
        text = self.input_field.toPlainText().strip()
        if not text and not self._pending_image:
            return
        # 输入长度限制
        MAX_INPUT = 2000
        if len(text) > MAX_INPUT:
            text = text[:MAX_INPUT]
            print(f"[ChatView] 输入已截断到 {MAX_INPUT} 字符")
        self.input_field.clear()
        # 发送带图片的消息
        if self._pending_image:
            self._add_message("user", text or "[图片]")
            self.image_sent.emit(text, self._pending_image)
            self._pending_image = None
            self.image_btn.setText("🖼")
            self.image_btn.setToolTip("发送图片")
        else:
            self._add_message("user", text)
            self.message_sent.emit(text)
        self._show_thinking(self._current_persona)

    def _on_stop(self):
        self.stop_requested.emit()
        self._hide_thinking()

    def _update_char_count(self):
        """更新字数统计显示

        P3C-3: 两态的**文字色都来自 #GlassInputHint 契约**, 超限态走 QSS 的动态
        属性选择器(`[over="true"]` → error 色)。旧代码是往控件上写内联样式表,
        且把超限色硬编码成旧主题的霓虹粉 —— 内联落在更近的一层(写上就压过契约),
        而它与 refresh_theme() 写的常规色还互为**两个写入者**: 切主题时超限色会被
        按回常规色(P4 登记 10)。

        动态属性改了必须 unpolish/polish 一次, 否则 QSS 不会重算规则; 只在**真的
        翻转**时做, 免得每次按键都重走一遍 polish。
        """
        MAX_INPUT = 2000
        count = len(self.input_field.toPlainText())
        over = count > MAX_INPUT * 0.8
        if over:
            self.char_count.setText(f"{count}/{MAX_INPUT}")
        else:
            self.char_count.setText(str(count) if count else "")
        if bool(self.char_count.property("over")) != over:
            self.char_count.setProperty("over", over)
            self.char_count.style().unpolish(self.char_count)
            self.char_count.style().polish(self.char_count)

    def _toggle_call(self):
        self.call_toggled.emit()

    # ── 思考动画 ──────────────────────────────────────

    def _show_thinking(self, persona_name: str = ""):
        self.thinking_row.show()
        self.stop_btn.show()
        self._loading_ring.show()
        self._thinking_frame = 0
        # 根据人设定制输入提示
        typing_texts = {
            "银狼": "正在hack",
            "普瑞赛斯": "正在思考",
            "凯尔希": "正在分析",
            "流萤": "正在组织语言",
        }
        base = typing_texts.get(persona_name, "正在输入")
        self._thinking_base = base
        self.thinking_label.setText(base)
        self.think_timer.start(400)
        # 安全超时：60秒后自动隐藏（防止卡死）
        QTimer.singleShot(60000, self._hide_thinking)

    def _hide_thinking(self):
        self.think_timer.stop()
        self.thinking_row.hide()
        self.stop_btn.hide()
        self._loading_ring.hide()

    def _animate_thinking(self):
        dots = ["   ", ".", "..", "..."]
        base = getattr(self, '_thinking_base', '正在输入')
        self.thinking_label.setText(base + dots[self._thinking_frame % 4])
        self._thinking_frame += 1

    # ── 里程碑通知 ──────────────────────────────────────

    def _add_milestone_notification(self, milestone: dict):
        """在聊天区显示里程碑解锁通知"""
        tok = resolved_tokens()
        row = QWidget()
        row.setObjectName("milestoneRow")
        row.setStyleSheet("#milestoneRow { background: transparent; }")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(20, 8, 20, 8)

        # 居中的通知卡片
        card = QWidget()
        card.setObjectName("milestoneCard")
        # 旧 Theme 里 neon_cyan 与 primary 同值(#00e5ff), 原来三段其实同色;
        # 迁令牌后统一取角色色, 保持"同色渐变"这个结构等价(P3B-4)
        card.setStyleSheet(f"""
            #milestoneCard {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {color_alpha(tok["primary"], 15)},
                    stop:0.5 {color_alpha(tok["primary"], 15)},
                    stop:1 {color_alpha(tok["primary"], 15)});
                border: 1px solid {color_alpha(tok["primary"], 30)};
                border-radius: 16px;
                padding: 6px 16px;
            }}
        """)
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(12, 6, 12, 6)
        card_layout.setSpacing(8)

        icon_label = QLabel(milestone.get("icon", "🏆"))
        # 图标取 body 档(令牌三档里没有图标档, 取最大档以保住"图标大于卡片文字"
        # 的主次关系 —— 原设计值 16 对文案 10); 单位改 px(P3C-2b)。
        icon_label.setFont(px_mono_font(FONT_SIZES["body"]))
        icon_label.setObjectName("milestoneIcon")
        icon_label.setStyleSheet("#milestoneIcon { background: transparent; border: none; }")
        card_layout.addWidget(icon_label)

        text = f"{milestone.get('name', '里程碑')} — {milestone.get('desc', '')}"
        text_label = QLabel(text)
        # 通知副文本取 hint 档: 它是流里的说明文字, 不得压过消息正文(sub 档;
        # 改前 mono_font(10) 在本机 base=12 下算得 9pt≈15px, 比 12px 的正文还大
        # —— 与"时间戳太大"同源)。P3C-2b
        text_label.setFont(px_mono_font(FONT_SIZES["hint"]))
        text_label.setObjectName("milestoneText")
        text_label.setStyleSheet(f"#milestoneText {{ color: {tok['primary']}; background: transparent; border: none; font-weight: bold; }}")
        card_layout.addWidget(text_label)

        row_layout.addStretch()
        row_layout.addWidget(card)
        row_layout.addStretch()

        self.msg_layout.insertWidget(self.msg_layout.count() - 1, row)
        QTimer.singleShot(80, self._scroll_bottom_cached)

    # ── 消息气泡 ──────────────────────────────────────

    def _add_time_separator(self, msg_time):
        """插入时间分隔线（今天 14:30 / 昨天 / 3天前 / 2024-01-15）

        **本函数是"最后一条时间标记"的唯一写入者(回写 `_last_sep_time`)**:
        分隔线有两个调用方 —— load_messages 的**日期线**(每条新日期的首条消息)与
        _render_message 的**5 分钟线** —— 而两条可以指着**同一条消息**(跨零点时
        日期变 + 与上一条标记相隔 >5 分钟, 两个条件同时成立)。回写之后
        _render_message 那一侧量到的间距是 0, 第二条就不会再画: 一条消息最多出
        一条分隔线。实测(离屏, 全新 ChatView): 昨晚 22:30 → 今天 01:30 两条消息
        单次 load 会画出 **3 条**('昨天 22:30' / '今天 01:30' / '今天 01:30') ——
        用户报的"两条一模一样的「今天 00:30」"就是这个形态。
        """
        from datetime import datetime
        tok = resolved_tokens()
        now = datetime.now()
        delta = now - msg_time

        if delta.days == 0:
            time_text = f"今天 {msg_time.strftime('%H:%M')}"
        elif delta.days == 1:
            time_text = f"昨天 {msg_time.strftime('%H:%M')}"
        elif delta.days < 7:
            time_text = f"{delta.days}天前 {msg_time.strftime('%H:%M')}"
        else:
            time_text = msg_time.strftime("%Y-%m-%d %H:%M")

        sep_widget = QWidget()
        sep_widget.setObjectName("timeSepHost")
        sep_widget.setStyleSheet("#timeSepHost { background: transparent; }")
        sep_layout = QHBoxLayout(sep_widget)
        sep_layout.setContentsMargins(20, 8, 20, 8)

        line1 = QWidget()
        line1.setFixedHeight(1)
        line1.setObjectName("timeSepLineL")
        line1.setStyleSheet(f"#timeSepLineL {{ background: {tok['border']}; }}")
        sep_layout.addWidget(line1)

        label = QLabel(time_text)
        # 取 hint 档: 它与气泡下方的时间戳是同一族信息(一天里的时刻), 该同档同族;
        # 改前 mono_font(9) 在本机 base=12 下算得 8pt≈13.3px > 12px 正文 ——
        # 用户截图里"今天 00:30 比正文大一圈"就是这个。P3C-2b
        label.setFont(px_mono_font(FONT_SIZES["hint"]))
        label.setObjectName("timeSepLabel")
        label.setStyleSheet(f"#timeSepLabel {{ color: {tok['text_hint']}; background: transparent; border: none; padding: 0 8px; }}")
        sep_layout.addWidget(label)

        line2 = QWidget()
        line2.setFixedHeight(1)
        line2.setObjectName("timeSepLineR")
        line2.setStyleSheet(f"#timeSepLineR {{ background: {tok['border']}; }}")
        sep_layout.addWidget(line2)

        self.msg_layout.insertWidget(self.msg_layout.count() - 1, sep_widget)
        # 画完就登记 —— 5 分钟线的基准(见 docstring)
        self._last_sep_time = msg_time

    def _add_message(self, role, content, persona_name=None, timestamp=None,
                     force_scroll=True):
        """追加一条消息到底部(发送/收到/同步都用它)

        force_scroll: 新消息(user 发送/AI 回复)强滚到底部(无视「在看历史」防抖
        —— 用户在等这条内容); 历史批量加载传 False 保持防抖。"""
        self._render_message(role, content, persona_name, timestamp, at_top=False,
                             force_scroll=force_scroll)

    def _add_message_at_top(self, role, content, persona_name=None, timestamp=None):
        """在顶部插入一条消息(向上滚动加载更早的历史)"""
        self._render_message(role, content, persona_name, timestamp, at_top=True)

    def _render_message(self, role, content, persona_name=None, timestamp=None, *,
                        at_top=False, force_scroll=True):
        """渲染一条消息行 —— 追加与顶部插入的**唯一**实现

        at_top 只影响两件事: 插在哪一端(末尾/开头)与滚不滚(追加后滚到底,
        顶部插入保持当前位置)。其余外观(边距/头像/圆角/宽度/阴影)两条路径
        完全一致 —— 原先是两份拷贝, 差异全是意外分叉。

        ⚠️ 一处**有意取消**的 at_top 专属元素: 原来顶部插入的行气泡上方还有
        一行"用户名 + 时间"(uname_label/mono_font(10)/t.text_secondary)。收敛
        时按 `_add_message` 的口径取消了 —— 只在 at_top 显示头部行与"两条路径
        控件树同构"不相容, 而两条路径都显示会让日常追加路径每条消息多出一行
        用户名(观感变更)。时间戳两条路径都仍在下发(气泡下方的 ts_row), 没丢。
        """
        from ..services.sticker_service import parse_stickers
        from datetime import datetime as _dt

        tok = resolved_tokens()
        msg_time = timestamp if timestamp else _dt.now()
        now = _dt.now()

        # ── 消息分组：同角色 + 2分钟内 → 连续消息（隐藏头像、合并时间戳）──
        # at_top 时不做这套判断: _last_msg_role/_last_msg_time/_last_sep_time 是
        # "顺着往下追加"的语义, 往顶部插历史会把它搅乱(时间线不是连续的)。
        is_continuation = False
        if not at_top:
            if hasattr(self, '_last_msg_role') and self._last_msg_time:
                if self._last_msg_role == role:
                    gap = (msg_time - self._last_msg_time).total_seconds()
                    if abs(gap) < 120:
                        is_continuation = True
            self._last_msg_role = role

            # 超过5分钟 → 时间分隔线
            if hasattr(self, '_last_sep_time') and self._last_sep_time:
                if (msg_time - self._last_sep_time).total_seconds() > 300:
                    self._add_time_separator(msg_time)
                    is_continuation = False  # 时间线打断连续分组
            if not is_continuation:
                self._last_sep_time = msg_time
            self._last_msg_time = msg_time

        # 消息行及其内层容器一律**不设内联样式表** —— 见 init_ui 末尾 apply_glass
        # 的说明: 中间层声明的属性会以更近的 depth 压过契约里同名的那条
        # (就近级联覆盖; 裸声明会被解析成 `*`, 匹配整棵子树)。
        row = QWidget()
        row_layout = QHBoxLayout(row)
        # 连续消息用更小边距
        vm = 1 if is_continuation else 5
        row_layout.setContentsMargins(16, vm, 20, vm)
        row_layout.setSpacing(8)

        # ── 头像（连续消息时隐藏，用透明占位保持布局）──
        # 填充色一律令牌驱动(P3B-4): "我"的气泡暗端 / 角色主色 —— 头像与自己的
        # 气泡同色系且随角色联动。原用户头像硬编码微信绿 #95EC69, 与整体配色无关。
        avatar_text = "你" if role == "user" else (persona_name or "AI")[0]
        avatar_path = None if role == "user" else AvatarLabel.get_avatar_path(persona_name or "")
        avatar_fill = tok["bubble_me_stops"][0] if role == "user" else tok["primary"]
        avatar = AvatarLabel(avatar_text, avatar_fill, 34, avatar_path)
        if is_continuation:
            avatar.setVisible(False)

        # ── 气泡阴影（统一为所有气泡添加微妙层次）──
        def _add_shadow(widget):
            shadow = QGraphicsDropShadowEffect()
            shadow.setBlurRadius(8)
            shadow.setOffset(0, 1)
            shadow.setColor(QColor(0, 0, 0, 20))
            widget.setGraphicsEffect(shadow)

        # 解析表情包标签
        sticker_paths = []
        display_content = content
        if role == "assistant":
            display_content, sticker_paths = parse_stickers(content, persona_name or self._current_persona)

        # 消息内容区
        content_widget = QWidget()
        content_col = QVBoxLayout(content_widget)
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(2)

        MAX_BUBBLE = 640
        PAD_LR = 24      # 气泡契约的水平内边距 padding: 10px 12px → 12+12
        PAD_V = 20       # 垂直内边距 10+10(下面用户气泡自算高度要用)
        AI_BORDER = 2    # AI 气泡另有一条 border: 1px solid → 左右各 1
        # 字**墨迹**比 advance 宽(字形外溢 + 非整数 DPR 下的物理像素取整), 而
        # QLabel 在**内容区右界**处是直接裁字(不是省略号); 用户气泡的宽又恰好是
        # advance + padding ⇒ 内容区刚好等于 advance ⇒ 末字右边被削掉一条 ——
        # 用户报的"右边还是残缺了一点"。
        # 实测(QT_SCALE_FACTOR=1.25 + Microsoft YaHei, "你好"): 按 advance 给宽,
        # 墨迹画到第 47 列就断(自然墨迹要到第 50 列); 宽度放到 advance+4 才画满。
        # ⚠️ 这个差**量不出来**: QFontMetricsF.boundingRect 给 25.83 ≤ 26, 它会告诉
        # 你"够用" —— 所以只能按实测的物理像素留余量, 不能靠度量自证。
        # (AI 气泡不需要: 它的 documentMargin(4×2)就落在 textWidth 内部, 同款实测
        #  墨迹离视口右缘还有 10~21 物理像素的余量。)
        INK_SLACK = 4

        # ── 气泡 ── 样式一律由 glass_qss 的契约出(底/圆角/字号/内边距),
        # 这里只认领 objectName; 内联 setStyleSheet 会就近压过契约里同名的属性。
        if role == "user":
            bubble = QLabel(display_content)
            # 像素字号(不是 pt): 下面的 fontMetrics 就是用它量宽度的 —— 用 pt 量
            # 到的是 13pt(本机 120 DPI 按 120/72 ≈21.7px)的字, 而真正渲染的是契约
            # 里的 px, 于是气泡宽出一大截(用户实测: "你好"26px 的字装在 101px 的
            # 气泡里)。P3C-2
            bubble.setFont(px_font(FONT_SIZES["sub"]))
            bubble.setTextFormat(Qt.TextFormat.PlainText)
            bubble.setObjectName("GlassUserBubble")     # 角色色渐变 + bubble_me_text

            # 宽**和**高都在这儿自算 —— 两个方向都不能赌布局给的 sizeHint:
            # 布局的高度来自 polish 时的 sizeHint, 而**首次 show 之前(或契约还没下发
            # 时)拿到的是不含 QSS padding 的那一份**(实测 20px, 而文本要 39px),
            # 文字被塞进一个内容区≈0 的矩形里, 只剩顶端几个像素 —— 就是用户报的
            # "我的气泡框里最后一个字只能显示一半"(现场: 2026-09-12 12:01 的报障
            # 截图, 那颗气泡正好 20px 高、字被切在中间)。P3D-2
            fm = bubble.fontMetrics()
            text_w = fm.horizontalAdvance(display_content) + INK_SLACK
            # stylesheet padding: 10px上下 12px左右 → 左右共24px (无描边, 故不加 AI_BORDER)
            if text_w > MAX_BUBBLE - PAD_LR:
                bubble.setWordWrap(True)
                bubble.setFixedWidth(MAX_BUBBLE)
                # 换行档按**同样的字距**自己排一遍取高度(boundingRect 给的是紧框,
                # 与 QLabel 实际用的行距可能差 1px, 故留 2px 余量)
                need_h = fm.boundingRect(0, 0, MAX_BUBBLE - PAD_LR, 10000,
                                         Qt.TextFlag.TextWordWrap, display_content).height()
                bubble.setFixedHeight(need_h + PAD_V + 2)
            else:
                bubble.setWordWrap(False)
                bubble.setFixedWidth(text_w + PAD_LR)
                bubble.setFixedHeight(fm.height() + PAD_V)

            _add_shadow(bubble)
            content_col.addWidget(bubble)

        else:
            from ..utils.markdown_renderer import render_markdown
            # 高度**不再手算**(P3D-1): AiBubble 会在排版后按 document 的真实高度
            # 自己定高 —— 手算的那次用的是 setTextWidth 传进去的宽, 而 QTextBrowser
            # 随后把它改成视口宽(比它窄 1px 描边 ×2), 末字因此换行并被固定高度裁掉。
            # 现场与机制见 chat_widgets.AiBubble 的类注释。
            bubble = AiBubble()
            bubble.setOpenExternalLinks(True)
            bubble.setReadOnly(True)
            bubble.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            bubble.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            # 像素字号: 下面量自然宽度用的 nowrap span 没有自带 font-size, 它继承的
            # 就是这个控件字体 —— 用 pt 会按 21.7px 量出比实际渲染(契约 13px)宽
            # 约 1.5 倍的气泡(P3C-2, 与用户气泡同一个口径)
            bubble.setFont(px_font(FONT_SIZES["sub"]))
            # 契约规则挂在 QTextBrowser 自己身上, 靠 QStyleSheetStyle 传导给视口
            # (P3A-5 实测口径; 写给视口的后代选择器在那种情形下**无效**, 别加)
            bubble.setObjectName("GlassAiBubble")       # bg_card + 角色色 22% 描边

            # 先用无换行模式让Qt计算自然宽度
            bubble.setFixedWidth(MAX_BUBBLE)  # 临时宽，让document能layout
            bubble.setHtml("<span style='white-space:nowrap;'>" + display_content.replace('\n', '<br>') + "</span>")
            doc = bubble.document()
            doc.setTextWidth(2000)  # 足够宽，不触发换行
            # idealWidth() **自带**文档边距(documentMargin 4×2), 它在 textWidth 内部;
            # 控件要额外多给的是 padding(24) + 描边(2) —— 少算这 2px, "刚好放得下"
            # 的那一档就会被挤去换行(实测: （盯着屏幕发呆）= 8 字 104px, 视口只剩
            # 102px → "呆）"换行 → 被裁)。
            natural_w = int(doc.idealWidth()) + PAD_LR + AI_BORDER
            if natural_w > MAX_BUBBLE:
                bubble.setFixedWidth(MAX_BUBBLE)
            else:
                bubble.setFixedWidth(max(natural_w, 40))

            # 重新渲染为正式markdown
            from ..utils.markdown_renderer import get_theme_markdown_colors
            colors = get_theme_markdown_colors()
            html = render_markdown(display_content, colors)
            html = html.replace('<body>', '<body style="line-height:1.6;">') if '<body>' in html else f'<body style="line-height:1.6;">{html}</body>'
            bubble.setHtml(html)
            # 高度**不在这儿算** —— AiBubble 按 document 排完的真实高度定高(类注释
            # 里有现场)。原先那句 `setFixedHeight(doc2.size().height() + PAD_V)` 就是
            # "吞字"的来源: 它量的是 setTextWidth 传进去的宽, 而这个宽随后会被基类
            # 改成视口宽。
            _add_shadow(bubble)
            content_col.addWidget(bubble)

        # 右键菜单
        bubble.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        bubble._msg_role = role
        bubble._msg_content = content
        # 原实现里 QTextBrowser 与 QLabel 两个分支代码逐字相同, 合并
        bubble.customContextMenuRequested.connect(
            lambda pos, b=bubble: self._show_msg_context_menu(pos, b)
        )

        # ── 时间戳（连续消息不显示，降低透明度）──
        if not is_continuation:
            ts_label = QLabel(msg_time.strftime("%H:%M"))
            ts_label.setObjectName("GlassBubbleTime")   # 色由契约出(取 text_hint)
            # spec §5: 11px —— 走 px 口径(mono_font 的第二个参数是 pt,
            # 本机 120 DPI 下 11pt 按 120/72 换算 ≈18.3px, 比设计值大 60%)。
            # 家族仍取等宽(P3C-2b 裁定): 用户报的是"太大", 不是想换字体。
            ts_label.setFont(px_mono_font(FONT_SIZES["hint"]))

            ts_row = QHBoxLayout()
            ts_row.setContentsMargins(4, 3, 4, 0)
            if role == "user":
                ts_row.addStretch()
                ts_row.addWidget(ts_label)
            else:
                ts_row.addWidget(ts_label)
                ts_row.addStretch()
            content_col.addLayout(ts_row)

        # 贴纸图片
        for spath in sticker_paths:
            sticker_label = QLabel()
            sticker_label.setObjectName("chatStickerLabel")
            sticker_label.setStyleSheet("#chatStickerLabel { background: transparent; border: none; }")
            sticker_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
            px = QPixmap(spath)
            if not px.isNull():
                sticker_size = 120
                # 按 dpr 铺物理像素(Qt6 起高 DPI 默认开: 125% 下 120 逻辑像素要 150
                # 物理像素, 交 120 的位图让 Qt 放大就是发虚)。setFixedSize 必须用
                # **逻辑**尺寸 —— scaled.size() 现在是物理像素, 直接拿去定布局会把
                # 贴纸放大 1.25 倍。
                scaled = scale_pixmap(px, sticker_size, sticker_size)
                sticker_label.setPixmap(scaled)
                sticker_label.setFixedSize(scaled.deviceIndependentSize().toSize())
                content_col.addWidget(sticker_label)

        # ── 组装 ──
        avatar_col = QWidget()
        avatar_col.setFixedWidth(42)
        avatar_layout = QVBoxLayout(avatar_col)
        avatar_layout.setContentsMargins(0, 2, 6, 0)
        avatar_layout.addWidget(avatar)
        avatar_layout.addStretch()

        inner = QWidget()
        inner.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        inner_layout = QHBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 0)
        inner_layout.setSpacing(4)

        if role == "user":
            inner_layout.addWidget(content_widget)
            inner_layout.addWidget(avatar_col)
        else:
            inner_layout.addWidget(avatar_col)
            inner_layout.addWidget(content_widget)

        row_layout.addWidget(inner)
        if role == "user":
            row_layout.setAlignment(Qt.AlignmentFlag.AlignRight)
        else:
            row_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)

        if at_top:
            self.msg_layout.insertWidget(0, row)
        else:
            self.msg_layout.insertWidget(self.msg_layout.count() - 1, row)
            # 80ms 首滚 + 300ms 二次校正(气泡文本 wrap 布局稳定后高度还会涨,
            # 单次滚动常停在中途 —— 「发完消息要手动拉」的主因之一)
            QTimer.singleShot(80, lambda: self._scroll_bottom_cached(force=force_scroll))
            QTimer.singleShot(300, lambda: self._scroll_bottom_cached(force=force_scroll))

    def _show_msg_context_menu(self, pos, bubble):
        """消息右键菜单"""
        menu = QMenu(self)
        menu.setStyleSheet(get_menu_style())

        copy_action = menu.addAction("📋 复制")
        copy_action.triggered.connect(lambda: QApplication.clipboard().setText(bubble._msg_content))

        if bubble._msg_role == "user":
            resend_action = menu.addAction("🔄 重新发送")
            resend_action.triggered.connect(lambda: self._resend_message(bubble._msg_content))

        # 2026-10-24 删除「🔄 重新生成」菜单项及其槽 _regenerate_last()。
        # 它从来没有真正实现过重新生成：槽里只 emit 一句字面量
        # "[重新生成上一条回复]"，下游把它当成**用户消息**落库并塞进 prompt，
        # 于是点一次等于对 AI 说了一句"[重新生成上一条回复]"。
        # 用户拍板：功能不要了，入口一并摘掉（此前曾要求"留着但不实现"，已推翻）。

        menu.addSeparator()
        quote_action = menu.addAction("💬 引用回复")
        quote_action.triggered.connect(lambda: self._quote_message(bubble._msg_content))

        branch_action = menu.addAction("🌿 从此处分支")
        branch_action.triggered.connect(lambda: self._branch_from_message(bubble))

        # 书签
        bm_id = f"{bubble._msg_role}_{hash(bubble._msg_content[:50])}"
        is_bm = self._is_bookmarked(bm_id)
        bm_text = "🔖 取消收藏" if is_bm else "🔖 收藏消息"
        bm_action = menu.addAction(bm_text)
        bm_action.triggered.connect(lambda: self._toggle_bookmark(bm_id, bubble._msg_content, bubble._msg_role))

        menu.exec(bubble.mapToGlobal(pos))

    def _resend_message(self, content):
        """重新发送用户消息"""
        self.input_field.setPlainText(content)
        self._send()

    def _get_bookmark_service(self):
        persona = self._current_persona or ""
        if not hasattr(self, '_bookmark_svc') or self._bookmark_persona != persona:
            from ..services.bookmark_service import BookmarkService
            self._bookmark_svc = BookmarkService(persona)
            self._bookmark_persona = persona
        return self._bookmark_svc

    def _is_bookmarked(self, msg_id: str) -> bool:
        try:
            return self._get_bookmark_service().is_bookmarked(msg_id)
        except Exception:
            return False

    def _toggle_bookmark(self, msg_id: str, content: str, role: str):
        try:
            svc = self._get_bookmark_service()
            if svc.is_bookmarked(msg_id):
                svc.remove_by_message(msg_id)
            else:
                svc.add(msg_id, content, role)
        except Exception:
            pass

    def _quote_message(self, content):
        """引用消息到输入框"""
        quote = content[:50] + ("..." if len(content) > 50 else "")
        current = self.input_field.toPlainText()
        self.input_field.setPlainText(f'> {quote}\n{current}')
        self.input_field.setFocus()

    def _branch_from_message(self, bubble):
        """从指定消息处创建新会话分支"""
        # 找到该消息在会话中的索引
        session = self.chat_manager.current_session
        if not session:
            return
        content = bubble._msg_content
        idx = -1
        for i, msg in enumerate(session.messages):
            if msg.content == content and msg.role == bubble._msg_role:
                idx = i
                break
        if idx < 0:
            return
        # 创建新会话，复制到该消息为止的历史
        from ..models.chat_message import ChatSession
        import uuid
        new_session = ChatSession(
            id=str(uuid.uuid4()),
            title=f"分支: {content[:20]}...",
            persona_id=session.persona_id,
        )
        for msg in session.messages[:idx + 1]:
            new_session.add_message(msg)
        self.chat_manager.storage.save_session(new_session)
        self.chat_manager.current_session = new_session
        # 刷新显示
        self._messages_loaded = False
        self.clear_messages()
        self.load_messages()
        print(f"[ChatView] 已创建分支会话，保留 {idx + 1} 条消息")

    def clear_messages(self):
        """清空消息显示

        **三个"上一条"游标必须一起清零**(重复分隔线那条缺陷的另一半成因):
        `_last_sep_time` / `_last_msg_time` / `_last_msg_role` 描述的都是"**已经画在
        屏上的**最后一条消息", 而本函数把屏清空了 —— 不清零, 下一次 load_messages()
        就会拿着**上一个会话/上一屏**的游标去量新会话的第一条消息: 只要那条比旧游标
        晚 5 分钟以上(换角色到更新的会话、历史抽屉换会话、跨零点重排都会), 它的
        5 分钟线就与 load_messages 自己的日期线**指着同一条消息叠成两条**; 角色相同
        时还会把新会话的第一条误判成"连续消息"(吞掉头像、压小间距)。

        与 `_add_time_separator` 的回写是**两处独立成因, 都要修**(实测各自的变异读数
        见 tests/test_chat_glass.py 的两条用例): 回写管"同一条消息被两个调用方各画
        一次", 清零管"拿着上一个会话的游标去量新会话"。空的流没有"上一条"。
        """
        # 切主题/切角色都走 clear_messages()+load_messages() —— 重建出来的气泡
        # 自然吃到新样式, 但**样式表字符串本身**也要按新令牌重新生成, 所以在
        # 重建前重下发一次。(下发点见 init_ui 末尾的说明: 必须是 msg_container)
        self._last_sep_time = None
        self._last_msg_time = None
        self._last_msg_role = None
        apply_glass(self.msg_container)
        self._oldest_rendered_idx = 0
        while self.msg_layout.count() > 1:
            item = self.msg_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _show_search(self):
        """消息搜索 — 高亮匹配的消息"""
        from PyQt6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, "搜索消息", "关键词：")
        if not ok or not text.strip():
            return
        keyword = text.strip().lower()
        # 遍历消息气泡，高亮匹配的
        found = 0
        for i in range(self.msg_layout.count()):
            item = self.msg_layout.itemAt(i)
            if not item or not item.widget():
                continue
            row = item.widget()
            # 找到气泡 QLabel
            for child in row.findChildren(QLabel):
                if hasattr(child, '_msg_content') and keyword in child._msg_content.lower():
                    # ⚠️ 缺陷登记(非死代码): P3B-4 之后气泡身上已无内联样式表, 这里的
                    # replace 是对**空串**做替换 → 搜索高亮自那时起就静默失效(实测:
                    # 气泡 styleSheet() 为 '', ''.replace(...) 仍是 '')。修法要重造高亮
                    # 口径(契约/动态属性), 不在换皮范围内。
                    child.setStyleSheet(child.styleSheet().replace(
                        "border: 1px solid",
                        "border: 2px solid #00e5ff; border-color: #00e5ff;",  # neon-ok: 搜索高亮失效(P3B-4 起) → 已登记
                    ))
                    found += 1
                    break
        if found == 0:
            print(f"[Search] 未找到包含「{text}」的消息")

    # ── 公开方法 ──────────────────────────────────────

    def load_messages(self):
        if self._messages_loaded:
            return
        session = self.chat_manager.current_session
        if not session:
            return
        self._current_persona = session.persona_id

        # 懒加载：只渲染最近 30 条消息
        BATCH_SIZE = 30
        all_msgs = [m for m in session.messages if m.role in ("user", "assistant")]
        total = len(all_msgs)

        if total > BATCH_SIZE:
            # 还有更早的消息，添加"加载更多"按钮
            self._oldest_rendered_idx = total - BATCH_SIZE
            self._add_load_more_button(total - BATCH_SIZE)
        else:
            self._oldest_rendered_idx = 0

        # 渲染最后 BATCH_SIZE 条
        last_date = None
        for msg in all_msgs[total - BATCH_SIZE:]:
            # 插入时间分隔线
            msg_date = msg.timestamp.strftime("%Y-%m-%d")
            if msg_date != last_date:
                self._add_time_separator(msg.timestamp)
                last_date = msg_date
            self._add_message(msg.role, msg.content, session.persona_id, getattr(msg, 'timestamp', None), force_scroll=False)

        self._messages_loaded = True

    def _add_load_more_button(self, remaining: int):
        """在消息列表顶部添加「加载更多历史」按钮"""
        tok = resolved_tokens()
        btn_widget = QWidget()
        btn_widget.setObjectName("loadMoreHost")
        btn_widget.setStyleSheet("#loadMoreHost { background: transparent; }")
        btn_layout = QHBoxLayout(btn_widget)
        btn_layout.setContentsMargins(0, 8, 0, 8)

        btn = QPushButton(f"↑ 加载更早的 {remaining} 条消息")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # 取 sub 档: 它是**可点击控件**(要可读性与点击目标), 与消息正文同档;
        # hint 档是"不抢正文"的说明文字专用档, 给按钮用会偏小。P3C-2b
        btn.setFont(px_mono_font(FONT_SIZES["sub"]))
        btn.setObjectName("loadMoreBtn")
        btn.setStyleSheet(f"""
            QPushButton#loadMoreBtn {{
                background: {color_alpha(tok["primary"], 8)};
                color: {tok["text_hint"]};
                border: 1px solid {tok["border"]};
                border-radius: 14px;
                padding: 6px 20px;
            }}
            QPushButton#loadMoreBtn:hover {{
                color: {tok["primary"]};
                border-color: {color_alpha(tok["primary"], 30)};
                background: {color_alpha(tok["primary"], 15)};
            }}
        """)
        btn.clicked.connect(lambda: self._load_more_messages(btn_widget))
        btn_layout.addWidget(btn)

        # 插入到消息列表最顶部（stretch 之前）
        self.msg_layout.insertWidget(0, btn_widget)

    def _load_more_messages(self, button_widget):
        """加载更多历史消息"""
        session = self.chat_manager.current_session
        if not session:
            return

        BATCH_SIZE = 30
        all_msgs = [m for m in session.messages if m.role in ("user", "assistant")]
        total = len(all_msgs)
        end_idx = self._oldest_rendered_idx

        if end_idx <= 0:
            button_widget.deleteLater()
            return

        start_idx = max(0, end_idx - BATCH_SIZE)
        load_count = end_idx - start_idx

        # 记录当前滚动位置
        sb = self.scroll.verticalScrollBar()
        old_max = sb.maximum()
        old_val = sb.value()

        # 移除旧按钮
        button_widget.deleteLater()

        # 如果还有更早的消息，重新添加按钮
        if start_idx > 0:
            self._add_load_more_button(start_idx)
            self._oldest_rendered_idx = start_idx
        else:
            self._oldest_rendered_idx = 0

        # 在顶部插入旧消息（倒序插入，保持正序）
        for msg in all_msgs[start_idx:end_idx]:
            self._add_message_at_top(msg.role, msg.content, session.persona_id, getattr(msg, 'timestamp', None))

        # 保持滚动位置不跳
        new_max = sb.maximum()
        sb.setValue(old_val + (new_max - old_max))

    def display_ai_response(self, content):
        self._hide_thinking()
        persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        self._add_message("assistant", content, persona)

    # 注: 朗读中止的那支 eventFilter 已并到本文件靠上的**唯一**那份 eventFilter
    # (原先这里还有一份同名定义, 把"回车发送"整段覆盖成了死代码)。

    def set_call_state(self, state: CallState):
        self.call_state = state
        if state == CallState.IDLE:
            self.waveform_widget.hide()
            self.call_status_label.hide()
            self.call_status_label.setText("")
        elif state == CallState.LISTENING:
            self.waveform_widget.show()
            self.call_status_label.show()
            self.call_status_label.setText("聆听中...")
        elif state == CallState.PROCESSING:
            self.call_status_label.show()
            self.call_status_label.setText("正在回复...")
        elif state == CallState.SPEAKING:
            self.waveform_widget.show()
            self.call_status_label.show()
            self.call_status_label.setText("朗读中 · 点击停止")
            self.call_status_label.setCursor(Qt.CursorShape.PointingHandCursor)

    def sync_if_needed(self):
        """检查数据库是否有新消息（微信端写入的），有则刷新显示

        使用消息 (timestamp, role, content) 三元组去重，避免重复追加。
        """
        if not self._messages_loaded:
            return
        session = self.chat_manager.current_session
        if not session:
            return
        db_session = self.chat_manager.storage.load_session(session.id)
        if not db_session or not db_session.messages:
            return

        # 构建本地消息的去重集合
        local_keys = set()
        for m in session.messages:
            ts = m.timestamp.isoformat() if hasattr(m.timestamp, 'isoformat') else str(m.timestamp)
            local_keys.add((ts, m.role, m.content))

        # 只追加本地没有的消息
        new_appended = False
        for db_msg in db_session.messages:
            if db_msg.role not in ("user", "assistant"):
                continue
            ts = db_msg.timestamp.isoformat() if hasattr(db_msg.timestamp, 'isoformat') else str(db_msg.timestamp)
            key = (ts, db_msg.role, db_msg.content)
            if key not in local_keys:
                self._add_message(db_msg.role, db_msg.content,
                                  db_session.persona_id,
                                  getattr(db_msg, 'timestamp', None))
                session.messages.append(db_msg)
                local_keys.add(key)
                new_appended = True

        if new_appended:
            session.updated_at = db_session.updated_at

    def _scroll_bottom(self):
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _scroll_bottom_cached(self, force: bool = False):
        """防抖滚动到底部

        force=True: 无视「在看历史」防抖（用户发消息 / AI 新回复到达 —— 用户
        在等这条内容）。批次 9: 用户消息与 AI 回复改走 force, 历史/批量加载
        保持防抖 —— 修复「发完消息要手动拉到最下面」。
        """
        sb = self.scroll.verticalScrollBar()
        target = sb.maximum()
        current = sb.value()
        if not force and current < target - 50:  # 用户在看历史，不滚动
            return
        sb.setValue(target)


# ── 声波纹 ─────────────────────────────────────────

