"""聊天视图 V5 — N.E.K.O. 风格参考

视觉语言：柔和紫黑底 + 霓虹青渐变气泡 + 圆角毛玻璃输入区 + 紧凑布局
参考：Project N.E.K.O. 的 Steam UI 设计
"""

import os
from datetime import datetime
from enum import Enum
from time import perf_counter

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton, QScrollArea, QFrame,
    QLabel, QSizePolicy, QGraphicsDropShadowEffect, QMenu, QApplication,
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer, QEvent, QSize, QObject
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
from .chat_history import ChatHistoryMixin
from .chat_composer import ChatComposerMixin
from ..models.chat_message import is_silent_reply
from ..utils import perf_log


class CallState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"


class _PaintCounter(QObject):
    """只采集滚动动作引起的绘制，以及切换成功后的首个视口 Paint。"""
    def __init__(self, viewport, persona_getter):
        super().__init__(viewport)
        self._vp = viewport
        self._persona = persona_getter
        self.pending_switch = None
        self._await_paint = False
        self._scroll_persona = ""
        self._last = 0.0
        self._first = 0.0
        self._gaps = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._flush)

    def scroll_action(self):
        # actionTriggered 时 sliderPosition 已更新，value 仍是旧值。
        # 到达边界不动、程序调用 setValue 跟随消息均不应启动采样。
        bar = self.sender()
        if bar.sliderPosition() == bar.value():
            return
        if not self._timer.isActive():
            self._scroll_persona = self._persona()
        self._await_paint = True
        self._timer.start()

    def eventFilter(self, obj, event):
        if obj is self._vp and event.type() == QEvent.Type.Paint:
            if self.pending_switch is not None:
                rec, self.pending_switch = self.pending_switch, None
                rec["t_first_paint"] = perf_counter()
                perf_log.write_row("turn.jsonl", rec)
            if not self._await_paint:
                return False
            self._await_paint = False
            now = perf_counter()
            if self._last:
                self._gaps.append((now - self._last) * 1000.0)
            else:
                self._first = now
            self._last = now
            if now - self._first >= 2.0:
                # 长时间连续滚动每 2s 结算一次。
                self._flush()
        return False

    def _flush(self):
        self._timer.stop()
        self._await_paint = False
        if not self._last:
            return
        gaps = sorted(self._gaps)
        n = len(gaps)
        # 单帧没有间隔，保留实际帧数，避免用空闲重绘凑出 fps。
        p95 = gaps[min(n - 1, int(n * 0.95))] if n else 0
        perf_log.write_row("perf_gui.jsonl", {
            "kind": "scroll", "persona": self._scroll_persona, "paints": n + 1,
            "avg_interval_ms": round(sum(gaps) / n, 2) if n else 0,
            "p95_interval_ms": round(p95, 2),
            "fps": round(1000.0 / (sum(gaps) / n), 1) if sum(gaps) else 0.0,
        })
        self._gaps, self._last = [], 0.0


class ChatView(ChatComposerMixin, ChatHistoryMixin, QWidget):
    """聊天视图 — 主聊天区"""
    message_sent = pyqtSignal(str)
    image_sent = pyqtSignal(str, str)  # (text, base64_image)
    stop_requested = pyqtSignal()
    call_toggled = pyqtSignal()
    voice_toggled = pyqtSignal(bool)
    pet_toggled = pyqtSignal(bool)     # 桌宠浮层的开合(真正 setVisible 在 main_window)
    settings_requested = pyqtSignal()
    persona_switch_requested = pyqtSignal(str)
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
        self._view_generation = 0
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.timeout.connect(lambda: self._reflow_bubbles())
        self._scroll_revision = 0
        self._setting_scroll = False

        self.init_ui()
        self._init_composer()
        self.scroll.viewport().installEventFilter(self)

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
        self._paint_counter = None
        if perf_log.ENABLED:
            self._paint_counter = _PaintCounter(
                self.scroll.viewport(),
                lambda: (self.chat_manager.current_session.persona_id
                         if self.chat_manager.current_session else ""))
            self.scroll.verticalScrollBar().actionTriggered.connect(self._paint_counter.scroll_action)
            self.scroll.viewport().installEventFilter(self._paint_counter)

        self.msg_container = QWidget()
        # 不给消息容器写内联样式表(P3B-4): 它自己声明的属性(如 background)会压过
        # 契约里同名的那条, 于是气泡底全透 —— 就近级联覆盖的现场之一(机制见上面
        # 那条用例)。裸 QWidget 不设样式表时不画任何底, 与原先的
        # "background: transparent" 等价。
        self.msg_layout = QVBoxLayout(self.msg_container)
        self.msg_layout.setContentsMargins(20, 16, 20, 16)
        self.msg_layout.setSpacing(8)
        # v3：消息从底部往上长（跟聊天软件一致），富余空间留在**顶部**。
        # 原来 stretch 在末尾，三句话的会话被顶到屏幕上沿，下半屏整块空着。
        # 对应地，所有插入点都改成"在末尾追加"（stretch 现在住在 index 0）。
        self.msg_layout.insertStretch(0, 1)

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
        self.new_reply_btn = QPushButton("有新消息 · 回到底部")
        self.new_reply_btn.setObjectName("GlassSecondaryBtn")
        self.new_reply_btn.clicked.connect(self._scroll_bottom)
        layout.addWidget(self.new_reply_btn)
        self.new_reply_btn.hide()
        self.scroll.verticalScrollBar().valueChanged.connect(self._scroll_changed)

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
        self.call_status_label = PixelLabel()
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

        self.thinking_label = PixelLabel()
        self.thinking_label.setObjectName("GlassThinkingLabel")
        thinking_layout.addWidget(self.thinking_label)
        thinking_layout.addStretch()

        self.stop_btn = PixelButton("■ STOP")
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
        # v3：输入条压成一行，左右各 14px。原来 12/6 的上下边距让按钮贴着
        # 容器上下缘，挤在一起像一排挤地铁的图标。
        ia.setContentsMargins(14, 10, 14, 10)
        ia.setSpacing(6)

        # ── 角色 Chibi 头像（桌宠组件）──
        # v3：它挤在输入框左边，把"写东西"这件事和"看小人"混在同一行。
        # 桌宠本身是独立浮层（pet_overlay），这里这个只是缩略装饰 —— 收起。
        self.chibi_label = ChibiPet(size=48)
        self.chibi_label.hide()

        # ── 输入框 ──
        self.input_field = QTextEdit()
        self.input_field.setObjectName("GlassInput")
        self.input_field.setPlaceholderText("输入消息... (Enter 发送, Shift+Enter 换行)")
        # v5: 输入框的高度**跟着字体与内容走**，不写死像素 —— 见
        # `_fit_input_height()` 的说明（写死的 34 会在高 DPI 屏上把字切掉）。
        # 这里只给一个可被覆盖的初值，真正的夹取由 _fit_input_height 负责。
        self.input_field.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.input_field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.input_field.textChanged.connect(self._fit_input_height)
        self.input_field.document().documentLayout().documentSizeChanged.connect(
            lambda *_: self._fit_input_height())
        # 最小宽: 对话柱在「星图主」档只有 352，六个工具键 + 固定间距要 404，
        # 不给下界的 QTextEdit 会被布局一路压到 0（输入框整个消失、发送键被
        # 柱缘裁掉）。120 ≈ 6 个图标宽，够放提示与两行中文。
        self.input_field.setMinimumWidth(120)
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
        self.image_btn = QPushButton()
        self.image_btn.setObjectName("GlassIconBtn")
        from PyQt6.QtGui import QIcon as _QIcon2
        from .icons import IconProvider as _IP2
        self.image_btn.setIcon(_QIcon2(_IP2.instance(20)._get("attach", False)))
        self.image_btn.setIconSize(QSize(16, 16))
        self.image_btn.setFont(px_family_font("mono"))
        self.image_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.image_btn.setFixedSize(30, 30)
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
        self.voice_btn = self._make_tool_key("🎙", "语音输入", checkable=True, icon_key="mic")
        self.voice_btn.toggled.connect(self._on_voice_toggled)
        self.call_btn = self._make_tool_key("☎", "通话模式", checkable=True, icon_key="phone")
        self.call_btn.toggled.connect(self._on_call_toggled)
        self.game_mode_button = self._make_tool_key("🎮", "游戏模式", checkable=True, icon_key="game")
        self.game_mode_button.toggled.connect(self._on_game_mode_toggled)
        self.pet_btn = self._make_tool_key("🐾", "显示/隐藏桌宠", checkable=True, icon_key="paw")
        self.pet_btn.toggled.connect(self._on_pet_toggled)
        for _btn in (self.voice_btn, self.call_btn, self.game_mode_button, self.pet_btn):
            ia.addWidget(_btn)

        # ⋯ = 溢出菜单(只装搬不进行内的那两项: 搜索消息)
        # 注: 上面的 ◇ 与下面的 ↑ **没走 _make_tool_key** —— 它们尺寸不同(40/48 宽)
        # 且 ↑ 认领的是另一个契约(#GlassSendBtn), 只共用"同一形状"而已; 这是有意
        # 不一致, 不是漏迁移(工厂只覆盖六个 36×36 的 #GlassIconBtn 工具键)。
        self.tool_menu_btn = self._make_tool_key("⋯", "更多功能", icon_key="dots")
        self.tool_menu_btn.clicked.connect(self._show_tool_menu)
        ia.addWidget(self.tool_menu_btn)

        # ── 发送按钮 ── 底 = 角色专属色实心 + 墨色(spec §4.1): 换皮前是
        # get_neon_button_style("primary") 的霓虹青渐变, 与角色无关(P3C-3)
        self.send_btn = QPushButton()
        self.send_btn.setObjectName("GlassSendBtn")
        from PyQt6.QtGui import QIcon as _QIcon
        from .icons import IconProvider as _IP
        self.send_btn.setIcon(_QIcon(_IP.instance(20)._get("send", False)))
        self.send_btn.setIconSize(QSize(16, 16))
        self.send_btn.setFont(px_family_font("mono"))
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setFixedSize(38, 30)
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
        # 对话柱给这一行的真实可用宽（0 = 还没量过）。与窗口宽是两个真相:
        # 窗口 1200 → wide 档六键全开，而「星图主」柱只有 352。
        self._avail_w = 0

        layout.addWidget(self.input_container)

        # ── 隐藏代理键(不进行内布局, 只作开关状态的载体) ──
        # game_chat_btn: 只记 _game_chat_mode 这个内部标志 —— 与"游戏模式"(屏幕监控
        # + Ctrl+G 那一只)不是一回事, 两者名字相近, 别再合并。
        self.game_chat_btn = QPushButton()
        self.game_chat_btn.setCheckable(True)
        self.game_chat_btn.toggled.connect(self._on_game_chat_toggled)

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
        - `apply_glass(self.msg_container)`: 消息区由 refresh_message_theme()
          原位刷新；切会话清空时由 clear_messages() 下发。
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
        # 字号跟着 DPI/设置变 ⇒ 输入框高度必须跟着重算一遍，否则换主题或改字号
        # 之后那一行字又被切（高度是按旧字体算的）。
        self._fit_input_height()

    def _make_tool_key(self, glyph, tip, checkable=False, icon_key=None):
        """建一只行内工具键 —— 认领 #GlassIconBtn, 尺寸/家族留在这里

        样式(色/边框/圆角/hover/:checked 光斑)全部由契约出; 尺寸与家族 QSS 管不到。
        checkable 由调用方给: 四个工具键是开关(语音/通话/游戏/宠物), 而 ⋯ 与 ◇ 是
        按钮 —— 全勾选的话, 点一下 ⋯ 就陷进一个再也弹不出来的 checked 态。

        icon_key 给了就用 icons.py 的矢量图标（emoji 在不同机器上是彩色系统字体,
        既不跟角色色走、也和老版图标不是一个语汇 —— 用户当场就看出"图标没换"）。
        """
        btn = QPushButton() if icon_key else QPushButton(glyph)
        if icon_key:
            from PyQt6.QtGui import QIcon
            from .icons import IconProvider
            btn.setIcon(QIcon(IconProvider.instance(16)._get(icon_key, False)))
            btn.setIconSize(QSize(16, 16))
        btn.setObjectName("GlassIconBtn")
        btn.setFont(px_family_font("mono"))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedSize(30, 30)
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
          · 窄档隐藏菜单时，仍可用 Ctrl+F 搜索。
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
        self._sync_tool_visibility()
        return True

    def set_available_width(self, px):
        """对话柱把"这一行真正有多宽"告诉本视图（graph_cabin 每次重排都调）。

        为什么需要第二把尺子: 工具组显隐一直只认**窗口**宽
        （layout_breakpoints.layout_mode），而「星图主」档的对话柱只有 352 ——
        窗口 1196 判成 wide/mid、六个键全开，一行要 316 + 边距与间距 ≈88 = 404，
        输入框被压成 0、发送键顶出柱缘。这里按柱宽再收紧一档。
        """
        try:
            px = int(px)
        except (TypeError, ValueError):
            return
        if px == self._avail_w:
            return
        self._avail_w = px
        self._sync_tool_visibility()

    # 紧凑档保留的键: 语音、溢出菜单、发送。通话/游戏/宠物是模式开关,
    # 柱宽不够时先让位（入口仍在 ⋯ 菜单与快捷键里）。
    _COMPACT_TOOLS = ("mic", "more", "send")
    _COMPACT_BELOW = 420     # 柱宽低于此值 → 紧凑档

    def _sync_tool_visibility(self):
        """可见性的**唯一**写者（_relayout_tools / set_available_width 都走这里）。

        两把尺子取交集: 窗口宽档位先砍到 mic+send, 柱宽再不够就砍到
        mic+more+send。chibi 是 48px 装饰件, 只在紧凑档让位 —— 它是输入行里
        唯一能整块消失而不丢功能的控件。
        """
        want = set(visible_input_tools(self._tools_mode))
        compact = 0 < self._avail_w < self._COMPACT_BELOW
        if compact:
            want &= set(self._COMPACT_TOOLS)
        for key, btn in self._tool_buttons.items():
            vis = key in want
            if (not btn.isHidden()) == vis:
                continue
            btn.setVisible(vis)
        # ⚠️ v3: chibi 已从输入行撤出（桌宠本体是独立浮层 pet_overlay）。
        # 这里**必须**保持它永远隐藏 —— 它没有 parent，一旦 setVisible(True)
        # 就变成一个 48×48 的无边框游离顶层窗，浮在桌面中央（2026-11-02 实测）。
        chibi = getattr(self, "chibi_label", None)
        if chibi is not None and not chibi.isHidden():
            chibi.hide()

    # ── 折叠菜单 ──────────────────────────────────────

    def _show_tool_menu(self):
        """⋯ 溢出菜单 —— 只装**没搬进行内**的两项(搜索消息)

        语音/通话/游戏已搬成行内键(P3C-4), 菜单里再留一份就是同一功能的两个入口,
        其中一个还看不到当前开关态。
        菜单对象被缓存(只建一次) → 每次弹出都走 popup(), 由它按**当前令牌**重出
        各项样式(P3C-3c 修的真缺陷)。搬运时**不许**绕开 popup: 一旦换成直接 show,
        项的内联样式表就永远停在首次构造那一刻的角色色。
        """
        if not hasattr(self, '_radial_menu'):
            self._radial_menu = RadialMenu(self)
            self._radial_menu.add_item("🔍", "搜索消息", self._show_search)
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
        # 对话柱切档 / 窗口改尺寸之后，气泡要跟着重排宽度（防抖：一帧后再排，
        # 那会儿子控件的几何才落定）
        self._reflow_timer.start(60)

    def eventFilter(self, obj, event):
        """本控件**唯一**的事件过滤器 —— 这里的重定义曾经吃掉"回车发送"

        历史上此处与文件后半段各定义了一份 `eventFilter`(回车发送 / 朗读中点击中止),
        Python 后定义者覆盖前者 → 回车那条**从未生效**(实测: 回车只插换行, 发件数 0,
        输入框剩 '\n测试一'), 而输入框 placeholder 一直写着"Enter 发送"。
        两份合并为一份; 另加全仓门禁 tests/test_no_shadowed_methods.py: 同一个类里
        不得重定义同名方法(全仓扫过, 这一处是唯一的)。
        """
        # 历史较长时，滚动条在布局后出现，只有视口宽度改变，外层尺寸不变。
        if (event.type() == QEvent.Type.Resize and obj is self.scroll.viewport()
                and event.size().width() != event.oldSize().width()):
            self._reflow_timer.start(16)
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
        self._draft_edited()
        # 显示预览
        fname = os.path.basename(path)
        from PyQt6.QtGui import QIcon as _QIcon3
        from .icons import IconProvider as _IP3
        self.image_btn.setIcon(_QIcon3(_IP3.instance(20)._get("image", True)))
        self.image_btn.setToolTip(f"已附加: {fname}")
        print(f"[ChatView] 已附加图片: {fname} ({len(data)} bytes base64)")

    def _send(self):
        self._send_input()

    def _on_stop(self):
        self.stop_requested.emit()

    def _fit_input_height(self):
        """按内容行数把输入框钉在「一行」到「三行」之间。

        ⚠️ 高度**必须从 fontMetrics 算**，不能写死 34/68：像素字号是按 DPI
        换算出来的（同一台机器 100% 是 15px、150% 就是 22px），而写死的高度
        不跟着缩放。写 34 的后果是 150% 屏上字高 26 + 契约 padding 14 = 40 > 34
        —— 上下各切掉一截，输入框里只剩字的中间一段（实拍过）。
        """
        try:
            fm = self.input_field.fontMetrics()
            line_h = int(fm.height())
            doc = self.input_field.document()
            lines = max(1, int(doc.blockCount()))
        except Exception:
            return
        if line_h <= 0:
            return
        # 18 = 契约 #GlassInput 的上下 padding(7+7) + 4px 呼吸。留给字的净高
        # 必须 ≥ line_h，否则 QTextEdit 会把行裁在框里。
        v_pad = 18
        min_h = line_h + v_pad
        max_h = line_h * 3 + v_pad
        wanted = max(min_h, min(max_h, lines * line_h + v_pad))
        if self.input_field.minimumHeight() != min_h:
            self.input_field.setMinimumHeight(min_h)
        if self.input_field.maximumHeight() != max_h:
            self.input_field.setMaximumHeight(max_h)
        if (self.input_field.minimumHeight() != wanted or
                self.input_field.maximumHeight() != wanted):
            self.input_field.setFixedHeight(wanted)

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

    def set_reply_state(self, state):
        self._reply_pending = state in ("saving", "running", "cancelling")
        self.send_btn.setEnabled(not self._reply_pending)
        if self._reply_pending:
            self._show_thinking(self._current_persona)
            if state == "saving":
                self.think_timer.stop()
                self.thinking_label.setText("正在保存…")
            elif state == "cancelling":
                self.think_timer.stop()
                self.thinking_label.setText("正在停止…")
        else:
            self._hide_thinking()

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

    # ── 系统回执 ────────────────────────────────────────

    def add_system_note(self, text: str, *, icon: str = "·") -> None:
        """在消息流末尾插一条**居中、无气泡**的系统回执。

        用它说明"某件事在你没看着的时候发生了"，比如她自动发到 QQ 的
        话（`qq_bridge.mode=L2` 会绕过审批，见 `main_window._echo_auto_qq_sends`）。

        v3 口径：不画卡片、不描边、不用渐变 —— 它是一条**说明**，不是一条
        消息，所以只占一行小字，颜色取 hint 档，不参与气泡的对齐节奏。
        """
        follow = self._is_near_bottom()
        tok = resolved_tokens()
        row = QWidget()
        row.setObjectName("systemNoteRow")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(24, 4, 24, 4)
        row_layout.setSpacing(6)

        label = QLabel(f"{icon} {text}" if icon else text)
        label.setObjectName("systemNote")
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setStyleSheet(
            f"#systemNote {{ color:{tok['text_hint']};background:transparent; }}")
        label.setFont(px_font(FONT_SIZES["sub"]))

        # 占满整行、文字居中 —— 两侧夹 stretch 会让 label 只剩 sizeHint 宽，
        # wordWrap 于是把一句二十字的话折成三行（实拍过）。
        row_layout.addWidget(label, 1)
        # index 0 是顶部 stretch（v3 消息贴底），追加永远落在末尾。
        self.msg_layout.insertWidget(self.msg_layout.count(), row)
        self._follow_incoming_content(follow)

    # ── 里程碑通知 ──────────────────────────────────────

    def _add_milestone_notification(self, milestone: dict):
        """在聊天区显示里程碑解锁通知"""
        follow = self._is_near_bottom()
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

        self.msg_layout.insertWidget(self.msg_layout.count(), row)
        self._follow_incoming_content(follow)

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

        self.msg_layout.insertWidget(self.msg_layout.count(), sep_widget)
        # 画完就登记 —— 5 分钟线的基准(见 docstring)
        self._last_sep_time = msg_time
        return sep_widget

    def _add_message(self, role, content, persona_name=None, timestamp=None,
                     force_scroll=None):
        """追加一条消息到底部(发送/收到/同步都用它)

        用户主动发送跟到底部；收到回复只在原本靠近底部时跟随。
        历史批量加载传 False，不安排逐条滚动。"""
        return self._render_message(role, content, persona_name, timestamp, at_top=False,
                                    force_scroll=force_scroll)

    def _add_message_at_top(self, role, content, persona_name=None, timestamp=None):
        """在顶部插入一条消息(向上滚动加载更早的历史)"""
        self._render_message(role, content, persona_name, timestamp, at_top=True)

    def _reflow_bubbles(self) -> None:
        """按**当前**可用宽度把已有的用户气泡重新收一遍。

        气泡宽度在 _render_message 里是当场算的，而 load_messages 跑在
        _apply_ambient_geometry 之前 —— 那一刻视口还是整窗宽，算出来的上限对
        窄档偏大；切到「星图主」之后整条气泡溢出，右半截被对话柱裁掉
        （现场：「等上分太顺了，等会我要是继」只剩到"继"）。
        这里只认 objectName，不动 AI 气泡（它的宽度由 document 自己排）。
        """
        if not hasattr(self, "scroll"):
            return
        try:
            vp = self.scroll.viewport().width()
        except Exception:
            return
        if vp <= 0:
            return
        # 用滚动区视口宽（已经扣掉滚动条），再减行内边距(24×2)与头像列(40+10)
        # 以及一点余量 —— 比 ChatView.width() 准，后者在 load 期还没被塞进对话柱。
        # ⚠️ v3: 上限与内边距必须跟 _render_message 用**同一套**常量，否则重排
        # 后的宽度会比首次渲染窄一圈（两套真相 = 切一次主题气泡就缩水）。
        cap = max(220, min(560, vp - 140))
        pad_lr, slack = 26, 2            # PAD_LR / INK_SLACK（见 _render_message）
        for b in self.findChildren(QLabel, "GlassUserBubble"):
            txt = b.text()
            if not txt:
                continue
            bfm = b.fontMetrics()
            tw = max((bfm.horizontalAdvance(line) for line in txt.split("\n")),
                     default=0) + slack
            if tw > cap - pad_lr:
                b.setWordWrap(True)
                b.setFixedWidth(cap)
            else:
                b.setWordWrap(False)
                b.setFixedWidth(tw + pad_lr)
            # 高度不在这里写死：v3 交给 sizePolicy(Fixed, Minimum) + heightForWidth
            # （旧实现在这里 setFixedHeight，与 _render_message 的第二套算法打架，
            #  换字号后气泡会切字）

        # AI 气泡（AiBubble）也要跟着收 —— 它创建时按当时的视口宽定过 fixedWidth，
        # 切档/改窗口之后不重排就会伸到柱外。只缩不扩，高度由 AiBubble 自己重算。
        for ab in self.findChildren(AiBubble, "GlassAiBubble"):
            if ab.width() > cap:
                ab.setFixedWidth(cap)

    def _render_message(self, role, content, persona_name=None, timestamp=None, *,
                        at_top=False, force_scroll=None, source_content=None):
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
        follow = (force_scroll is True or
                  (force_scroll is None and self._is_near_bottom()))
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
        # 连续消息用更小边距（v3：组内 ≤ 组间的一半）
        vm = 2 if is_continuation else 6
        row_layout.setContentsMargins(24, vm, 24, vm)
        row_layout.setSpacing(10)

        # ── 头像（连续消息时隐藏，用透明占位保持布局）──
        # 填充色一律令牌驱动(P3B-4): "我"的气泡暗端 / 角色主色 —— 头像与自己的
        # 气泡同色系且随角色联动。原用户头像硬编码微信绿 #95EC69, 与整体配色无关。
        avatar_text = "你" if role == "user" else (persona_name or "AI")[0]
        avatar_path = None if role == "user" else AvatarLabel.get_avatar_path(persona_name or "")
        avatar_fill = tok["bubble_me_stops"][0] if role == "user" else tok["primary"]
        avatar = AvatarLabel(avatar_text, avatar_fill, 32, avatar_path)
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
        # 必须是 Maximum：默认 Expanding 时，内容区会吃掉行内所有剩余宽度，
        # 于是"气泡贴右、头像跑到行尾"，中间空出一大片（v3 首图就是这样）。
        content_widget.setSizePolicy(QSizePolicy.Policy.Maximum,
                                     QSizePolicy.Policy.Minimum)
        content_col = QVBoxLayout(content_widget)
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(2)

        # ⚠️ 气泡宽度上限不能是常量：布局 D 的对话柱三档 352/560/830，
        # 「均衡」档扣掉行内边距(16+20)与头像列(34+8)只剩约 480。按 640 定宽，
        # 气泡右半截直接被对话柱裁掉 —— 现场：「等会我要是继续…」只剩到"继"，
        # 底下那条也一样断在同一 x（2026-11-01 实机截图）。
        # 这里按视口宽收回；视口还没定下来（构造期 / load_session 期间还没
        # 布局完，会返回接近整窗的宽度）时退回一个对最窄档也安全的保守值 ——
        # 早期版本用 640 兜底，结果历史消息被按整窗宽排完就再没重算过，
        # 切到「均衡」档依旧是 640 宽的气泡，右半截照旧被裁。
        # 气泡宽度跟着**对话柱本身的宽度**走：柱宽扣掉行内边距(40)与头像列(42)
        # 再留点余量。不能用 scroll.viewport() —— load_messages 跑在对话柱定宽之前，
        # 那会儿拿到的是整窗宽，按它算出来的上限对窄档偏大，切档后整条溢出被裁。
        _cw = self.width() if hasattr(self, "width") else 0
        if _cw < 300:
            _cw = 460                    # 还没布局，给个中档兜底；resize 后会重排
        # v3：一列对话的最大宽度按"读起来舒服"定，而不是按可用宽度铺满。
        # 中文正文一行 30~34 字（15px × 32 ≈ 480 + 内边距 26）是上限，
        # 再宽眼睛就要在行间来回找起点。
        MAX_BUBBLE = max(220, min(560, _cw - 140))
        # 内边距与字号**必须**跟契约 theme_v3.build_qss 里那两条一致 ——
        # 测量的尺子和渲染的尺子不是同一把，算出来的宽必然偏小：
        # 旧值是 24/20 + 13px，而契约给的是 26/18 + body(15px)，
        # 于是"量着放得下"的句子在屏上换行（AI 气泡断在"模/块"就是这个）。
        PAD_LR = 26      # #GlassUserBubble padding: 9px 13px → 13+13
        AI_PAD_LR = 28   # #GlassAiBubble  padding: 10px 14px → 14+14
        AI_DOC_MARGIN = 8  # QTextDocument 默认 documentMargin 4 ×2
        PAD_V = 18       # 9+9
        AI_BORDER = 2    # #GlassAiBubble border: 1px solid → 左右各 1
        INK_SLACK = 2
        # 字**墨迹**比 advance 宽(字形外溢 + 非整数 DPR 下的物理像素取整), 而
        # QLabel 在**内容区右界**处是直接裁字(不是省略号); 用户气泡的宽又恰好是
        # advance + padding ⇒ 内容区刚好等于 advance ⇒ 末字右边被削掉一条。
        # 留 2px 够用（原注释按 4px 留，那是 13px 字号时的实测值；v3 用 body 15px，
        # 且气泡改为"只定宽、高度交给 heightForWidth"，不再手算高度）。

        # ── 气泡 ── 样式一律由 glass_qss 的契约出(底/圆角/字号/内边距),
        # 这里只认领 objectName; 内联 setStyleSheet 会就近压过契约里同名的属性。
        if role == "user":
            bubble = QLabel(display_content)
            # 字号必须与契约同源：契约 QSS 给 #GlassUserBubble 下的是 body(15px)，
            # 而这里量宽度用的 fontMetrics 取的是控件字体 —— 用 sub(13px) 量，
            # 屏上按 15px 排，每行少装三四个字，于是"量着放得下"的句子被换行。
            bubble.setFont(px_font(FONT_SIZES["body"]))
            bubble.setTextFormat(Qt.TextFormat.PlainText)
            bubble.setObjectName("GlassUserBubble")     # 实心角色色 + bubble_me_text

            # v3：只定宽，高度交给 QLabel 自己的 heightForWidth。
            # 手算高度这条路走过，坑在"布局的 sizeHint 与渲染用的内边距不是同一份"
            # （P3D-2：20px 高的气泡把字切在中间）。给了 wordWrap + 固定宽之后，
            # QLabel 的 sizeHint 就是按同一个 padding 算出来的正确高度。
            fm = bubble.fontMetrics()
            text_w = max((fm.horizontalAdvance(line)
                          for line in display_content.split("\n")), default=0)
            if text_w + INK_SLACK > MAX_BUBBLE - PAD_LR:
                bubble.setWordWrap(True)
                bubble.setFixedWidth(MAX_BUBBLE)
            else:
                bubble.setWordWrap(False)
                bubble.setFixedWidth(text_w + INK_SLACK + PAD_LR)
            bubble.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
            bubble.setMinimumHeight(fm.height() + PAD_V)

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
            # 字号与契约同源（契约给 #GlassAiBubble 的是 body 15px）。
            # 下面量自然宽用的探针文档直接吃这个字体，量到的宽才是屏上会占的宽。
            bubble.setFont(px_font(FONT_SIZES["body"]))
            # 契约规则挂在 QTextBrowser 自己身上, 靠 QStyleSheetStyle 传导给视口
            # (P3A-5 实测口径; 写给视口的后代选择器在那种情形下**无效**, 别加)
            bubble.setObjectName("GlassAiBubble")       # bg_card + 1px border

            _cap = MAX_BUBBLE

            # 自然宽用**独立**的 QTextDocument 量。不能用 bubble.document()：
            # QTextBrowser 会在 resize 时把 document 的 textWidth 改回视口宽，
            # 于是 setTextWidth(2000) 是无效的，idealWidth() 拿到的是"已经按当前
            # 宽度换行之后最长的那一行" —— 比单行自然宽小一截，气泡因此总是
            # 差 20~30px，句子断在词中间（"用在哪个模/块"）。
            from PyQt6.QtGui import QTextDocument
            from html import escape as _esc
            _probe = QTextDocument()
            _probe.setDocumentMargin(0)
            _probe.setDefaultFont(bubble.font())
            _probe.setHtml("<span style='white-space:nowrap'>"
                           + _esc(display_content).replace("\n", "<br>")
                           + "</span>")
            _probe.setTextWidth(4000)
            # 可用宽 = 气泡宽 − 契约 padding(14+14) − 描边(1+1) − QTextBrowser
            # 自己的 documentMargin(默认 4+4)。四处都要算进来，否则最后几个字
            # 会被挤到第二行（实测差 10.7px："用在哪个模/块。"）。
            natural_w = (int(round(_probe.idealWidth()))
                         + AI_PAD_LR + AI_BORDER + AI_DOC_MARGIN)
            bubble.setFixedWidth(min(max(natural_w, 60), _cap))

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
        session = self.chat_manager.current_session
        bubble._source_session = getattr(session, "id", None)
        bubble._source_time = timestamp
        bubble._source_content = source_content or content
        bubble._msg_role = role
        bubble._msg_content = content
        bubble._display_content = display_content
        # 原实现里 QTextBrowser 与 QLabel 两个分支代码逐字相同, 合并
        bubble.customContextMenuRequested.connect(
            lambda pos, b=bubble: self._show_msg_context_menu(pos, b)
        )

        # ── 时间戳（连续消息不显示，降低透明度）──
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

        ts_label.setVisible(not is_continuation)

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
        avatar_col.setFixedWidth(40)
        avatar_layout = QVBoxLayout(avatar_col)
        avatar_layout.setContentsMargins(0, 2, 4, 0)
        avatar_layout.addWidget(avatar)
        avatar_layout.addStretch()

        inner = QWidget()
        # Maximum 会让 inner 被压到 sizeHint 以下 —— 气泡宽是被压掉的第一样东西。
        inner.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        inner_layout = QHBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 0)
        inner_layout.setSpacing(4)

        if role == "user":
            inner_layout.addWidget(content_widget)
            inner_layout.addWidget(avatar_col)
        else:
            inner_layout.addWidget(avatar_col)
            inner_layout.addWidget(content_widget)

        # 用 stretch 顶开，而不是 setAlignment：对齐只影响 inner 在行内的落点，
        # 不影响 inner 自己的宽度分配（那样还是会拉出空白）。
        if role == "user":
            row_layout.addStretch(1)
            row_layout.addWidget(inner, 0)
        else:
            row_layout.addWidget(inner, 0)
            row_layout.addStretch(1)

        row._chat_time = msg_time
        row._chat_role = role
        row._chat_avatar = avatar
        row._chat_timestamp = ts_label
        if at_top:
            self.msg_layout.insertWidget(1, row)
        else:
            self.msg_layout.insertWidget(self.msg_layout.count(), row)
            if follow:
                self._schedule_scroll_to_bottom()
            elif force_scroll is None:
                self.new_reply_btn.show()
        return row

    def _show_msg_context_menu(self, pos, bubble):
        """消息右键菜单"""
        menu = QMenu(self)
        menu.setStyleSheet(get_menu_style())

        from .reply_evidence import bubble_action
        if bubble._msg_role == "assistant":
            menu.addAction("查看回复依据").triggered.connect(lambda: bubble_action(self, bubble))
        elif bubble._msg_role == "user":
            menu.addAction("以后别再用").triggered.connect(lambda: bubble_action(self, bubble, forget=True))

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
        content = getattr(bubble, "_source_content", bubble._msg_content)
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
        # 切会话重建前按当前令牌下发样式；主题切换走原位刷新。
        if self._paint_counter is not None:
            self._paint_counter.pending_switch = None
            self._paint_counter._flush()
        self._reflow_timer.stop()
        self._view_generation += 1
        self._messages_loaded = False
        self.new_reply_btn.hide()
        self._last_sep_time = None
        self._last_msg_time = None
        self._last_msg_role = None
        apply_glass(self.msg_container)
        self._oldest_rendered_idx = 0
        # ⚠️ v3: index 0 是**顶部 stretch**（消息从底部往上长），不是消息 ——
        # 删布局项时必须跳过它，否则清一次就把 stretch 吃掉，之后所有消息改成
        # 顶端对齐（上下各留一大块空白，2026-11-02 截图实测）。
        while self.msg_layout.count() > 1:
            item = self.msg_layout.takeAt(1)
            if item and item.widget():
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

    def load_messages(self, *, switch=None, history_limit=30):
        self.sync_draft_session()
        if self._messages_loaded:
            return
        session = self.chat_manager.current_session
        if not session:
            return
        self._current_persona = session.persona_id

        # 懒加载：只渲染最近 30 条消息
        BATCH_SIZE = history_limit
        all_msgs = self._visible_history_messages(session)
        total = len(all_msgs)

        # 只暂停滚动区。保留外层已禁用绘制的状态，失败后可以直接重试。
        painting = self.scroll.updatesEnabled()
        if painting:
            self.scroll.setUpdatesEnabled(False)
        try:
            if total > BATCH_SIZE:
                # 还有更早的消息，添加"加载更多"按钮
                self._oldest_rendered_idx = total - BATCH_SIZE
                self._add_load_more_button(total - BATCH_SIZE)
            else:
                self._oldest_rendered_idx = 0

            # 渲染最后 BATCH_SIZE 条
            last_date = None
            for msg in all_msgs[max(0, total - BATCH_SIZE):]:
                # 插入时间分隔线
                msg_date = msg.timestamp.strftime("%Y-%m-%d")
                if msg_date != last_date:
                    self._add_time_separator(msg.timestamp)
                    last_date = msg_date
                row = self._add_message(msg.role, msg.content, session.persona_id,
                                        msg.timestamp, force_scroll=False)
                row._submission_id = (msg.metadata or {}).get('submission_id')
        except Exception:
            self.clear_messages()
            raise
        finally:
            if painting:
                self.scroll.setUpdatesEnabled(True)

        self._messages_loaded = True
        # 合并同轮的尺寸变化和历史加载，后续实际尺寸变化由 resizeEvent 接管。
        self._reflow_timer.start(16)
        self._schedule_scroll_to_bottom()
        if switch is not None and self._paint_counter is not None:
            switch.update(t_loaded=perf_counter(), persona=session.persona_id, session_id=session.id)
            self._paint_counter.pending_switch = switch
            self.scroll.viewport().update()

    def _add_load_more_button(self, remaining: int):
        """在消息列表顶部添加「加载更多历史」按钮"""
        btn_widget = QWidget()
        btn_widget.setObjectName("loadMoreHost")
        btn_widget.setStyleSheet("#loadMoreHost { background: transparent; }")
        btn_layout = QHBoxLayout(btn_widget)
        btn_layout.setContentsMargins(0, 8, 0, 8)

        btn = QPushButton(f"↑ 加载更早的 {remaining} 条消息")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # 取 sub 档: 它是**可点击控件**(要可读性与点击目标), 与消息正文同档;
        # hint 档是"不抢正文"的说明文字专用档, 给按钮用会偏小。P3C-2b
        btn.setObjectName("loadMoreBtn")
        from .chat_message_theme import style_load_more_button
        style_load_more_button(btn)
        btn.clicked.connect(lambda: self._load_more_messages(btn_widget))
        btn_layout.addWidget(btn)

        # 插入到消息列表最顶部（stretch 之前）
        self.msg_layout.insertWidget(1, btn_widget)

    def _load_more_messages(self, button_widget):
        self._load_earlier_messages(button_widget)

    def display_ai_response(self, content, *, source=None):
        self._hide_thinking()
        persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        session = self.chat_manager.current_session
        last = session.messages[-1] if session and session.messages else None
        if source is not None:
            self._render_message("assistant", content, persona, source.timestamp,
                                 source_content=source.content)
            return
        stamp = last.timestamp if last and last.role == "assistant" and last.content == content else None
        self._add_message("assistant", content, persona, stamp)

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
        """按库中自增 ID 读取；编辑、删除、重连或补写旧时间时重新校准。"""
        session = self.chat_manager.current_session
        if not self._messages_loaded or not session:
            return
        request = getattr(self.window(), "_reply_request", None)
        if request and request.task and not request.task.done():
            return
        try:
            page = self.chat_manager.storage.read_message_changes(session)
        except Exception as error:
            from ..utils.logger import get_logger
            get_logger(__name__).warning("消息同步待重试 (%s)", type(error).__name__)
            return
        if page is None or session is not self.chat_manager.current_session:
            return
        reset, incoming, cursor = page
        if reset:
            if incoming != session.messages:
                visible_count = sum(m.role in ("user", "assistant") and not is_silent_reply(m)
                                    for m in incoming)
                limit = max(30, len(self._history_rows()), visible_count - self._oldest_rendered_idx)
                follow = self._is_near_bottom()
                position = self.scroll.verticalScrollBar().value()
                session.messages[:] = incoming
                self.clear_messages()
                self.load_messages(history_limit=limit)
                if not follow:
                    self._scroll_revision += 1
                    self._defer_scroll(lambda: self._set_scroll_value(position))
        else:
            pending = len(session.messages) - session._message_cursor.count
            follow = self._is_near_bottom()
            visible = False
            for message in incoming[pending:]:
                if message.role in ("user", "assistant") and not is_silent_reply(message):
                    row = self._add_message(message.role, message.content, session.persona_id,
                                            message.timestamp, force_scroll=False)
                    row._submission_id = (message.metadata or {}).get("submission_id")
                    visible = True
                session.messages.append(message)
            if visible:
                self._follow_incoming_content(follow)
        if incoming and incoming[-1].timestamp.isoformat() > session.updated_at.isoformat():
            session.updated_at = incoming[-1].timestamp
        session._message_cursor = cursor

    def _scroll_bottom(self):
        self._scroll_revision += 1
        self.new_reply_btn.hide()
        self._set_scroll_value(self.scroll.verticalScrollBar().maximum())

# ── 声波纹 ─────────────────────────────────────────

