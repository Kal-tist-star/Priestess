"""Toast 通知系统 — 临时消息弹窗

在窗口右上角堆叠显示，自动消失，支持 info/success/warning/error 四种类型。

用法:
    from .toast import Toast
    Toast.info(parent, "设置已保存")
    Toast.error(parent, "API 连接失败")
"""

from PyQt5.QtWidgets import QWidget, QLabel, QHBoxLayout, QGraphicsOpacityEffect
from PyQt5.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve, QPoint, pyqtProperty
from PyQt5.QtGui import QPainter, QColor, QPen, QBrush, QFontMetrics

from .design_tokens import FONT_SIZES
from .styles import px_mono_font, resolved_tokens


class ToastWidget(QWidget):
    """单条 Toast 通知"""

    # 类变量：管理所有活跃 toast 的堆叠位置
    _active_toasts = []  # [(parent, toast), ...]

    ICONS = {
        "info": "ℹ",
        "success": "✓",
        "warning": "⚠",
        "error": "✕",
    }

    # 类型 → 令牌键。info 原来指向旧 Theme 的固定霓虹青（与角色无关），现在指向令牌
    # primary = **当前角色专属色**，切角色/切主题都跟着走。
    ACCENTS = {
        "info": "primary",
        "success": "success",
        "warning": "warning",
        "error": "error",
    }

    # 尺寸：宽高都以"真正渲染这段文字的那个字体"量为准，这里只放下限/上限与内边距
    MIN_W, MAX_W, BASE_H = 200, 480, 44
    ICON_W, PAD_X, PAD_Y, GAP = 20, 14, 8, 8

    def __init__(self, parent, message: str, toast_type: str = "info", duration: int = 3000):
        super().__init__(parent)
        self._message = message
        self._toast_type = toast_type
        self._duration = duration
        self._opacity = 1.0
        self._closing = False

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        self._build_ui()
        self._position_self()

        # 淡出定时器
        self._fade_timer = QTimer(self)
        self._fade_timer.setSingleShot(True)
        self._fade_timer.timeout.connect(self._start_fade_out)

    def _build_ui(self):
        tok = resolved_tokens()
        self._accent = tok[self.ACCENTS.get(self._toast_type, "primary")]
        icon = self.ICONS.get(self._toast_type, "ℹ")
        self.setObjectName("ToastWidget")

        # ── 宽度：必须用**真正渲染这段文字的那个字体**来量 ────────────────────
        # 旧代码用 self.fontMetrics() —— 那是控件**默认字体**，而消息实际由 msg_label
        # 以 mono_font(11) 绘制（本机 120 DPI 下 pt 被 ×1.667，行高 37~43）：量出来的
        # 宽度比需要的少 38%~48%，再叠一层 400px 硬顶 ⇒ 用户看到的"已切换到 凯…"。
        # 现在按消息自己的字体量，且**不再硬截断**（装不下就换行）。
        msg_font = px_mono_font(FONT_SIZES["sub"])
        icon_font = px_mono_font(FONT_SIZES["body"])
        msg_fm = QFontMetrics(msg_font)
        icon_w = max(self.ICON_W, QFontMetrics(icon_font).horizontalAdvance(icon))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(self.PAD_X, self.PAD_Y, self.PAD_X, self.PAD_Y)
        layout.setSpacing(self.GAP)

        # 图标 —— 内联样式表一律 #objectName 限定（CLAUDE.md「UI 口径」）：裸声明在本
        # 控件子树里等价于 *{...}，会连子孙一起匹配，本件是**自建弹窗**（嵌真实子控件），
        # 不在 NeonBadge 那类叶子像素件的豁免清单里。
        icon_label = QLabel(icon)
        icon_label.setObjectName("ToastIcon")
        icon_label.setFont(icon_font)
        icon_label.setStyleSheet(
            f"#ToastIcon {{ color: {self._accent}; background: transparent; "
            f"border: none; font-weight: 700; }}")
        icon_label.setFixedWidth(icon_w)
        icon_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(icon_label)

        # 消息文字
        msg_label = QLabel(self._message)
        msg_label.setObjectName("ToastMsg")
        msg_label.setFont(msg_font)
        msg_label.setStyleSheet(
            f"#ToastMsg {{ color: {tok['text_primary']}; background: transparent; "
            f"border: none; }}")
        layout.addWidget(msg_label, 1)

        # ── 宽高：装得下就一行，装不下就换行（换行后高度跟着涨） ─────────────
        natural = (msg_fm.horizontalAdvance(self._message)
                   + icon_w + self.GAP + self.PAD_X * 2)
        max_w = self._max_width()
        # MIN_W 是"短消息的起步宽"，但**不能**压过 max_w：写成 max(MIN_W, natural)
        # 时窄父窗上会给出比父窗还宽的宽度 —— 与本件"不超出父窗口"的承诺相反。
        self.setFixedWidth(min(max_w, max(self.MIN_W, natural)))
        avail = max(1, self.width() - icon_w - self.GAP - self.PAD_X * 2)

        # ⚠️ 高度**只能**由标签自己在**真实可用宽**上量（heightForWidth），别拿
        # msg_fm.height() 冒充"整段文字的高"：QLabel 不管 wordWrap 与否都按 "\n"
        # 断行，用一行的高当总高 ⇒ 第 2 行起被窗口裁掉（实测 base=13 时三行消息
        # 内区只有 28px 而标签要 43px）。这是"截断"的另一种形态。
        msg_label.setWordWrap(True)      # 先开换行，QLabel 的 hFW 才可用
        text_h = msg_label.heightForWidth(avail)
        if text_h <= msg_fm.height() \
                and msg_fm.horizontalAdvance(self._message) > avail:
            # 不可断的长串（无空格的 ASCII：路径 / hash / 长文件名）Qt **不折行**，
            # 上面那句只回一行高，标签把超出部分**静默裁掉**（实测 "A"*200 有 84%
            # 不可见）。退到省略号：至少让人看见"被截了"，而不是无声地少一截。
            msg_label.setText(msg_fm.elidedText(self._message, Qt.ElideRight, avail))
        self.setFixedHeight(max(self.BASE_H, text_h + self.PAD_Y * 2))

    def _max_width(self) -> int:
        """宽度上限 = min(硬顶 MAX_W, 父窗口宽 - 左右各留 20)

        ⚠️ 下限 MIN_W **不能**包在钳位外面：写成 `max(MIN_W, min(MAX_W, 父宽-40))`
        时，父窗窄于 240 会返回一个比父窗还宽的宽度（实测父窗 200 → 宽 200 = 父宽，
        `_position_self` 算出的 x = -20），与本件"不超出父窗口"的承诺相反。
        下限只该在**没有父窗约束**时当作上限用。
        """
        parent = self.parent()
        if parent is None:
            return self.MAX_W
        return max(1, min(self.MAX_W, parent.width() - 40))

    def _position_self(self):
        """定位到父窗口右上角"""
        if not self.parent():
            return
        parent_rect = self.parent().rect()
        # 计算堆叠偏移
        offset_y = 0
        for p, toast in ToastWidget._active_toasts:
            if p is self.parent():
                offset_y += toast.height() + 6

        x = parent_rect.width() - self.width() - 20
        y = 50 + offset_y  # 标题栏下方
        self.move(x, y)

    def show_toast(self):
        """显示 toast 并开始计时"""
        ToastWidget._active_toasts.append((self.parent(), self))
        self.show()
        self.raise_()

        # 滑入动画
        start_pos = QPoint(self.x() + 40, self.y())
        self._slide_anim = QPropertyAnimation(self, b"pos")
        self._slide_anim.setDuration(200)
        self._slide_anim.setStartValue(start_pos)
        self._slide_anim.setEndValue(QPoint(self.x(), self.y()))
        self._slide_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._slide_anim.start()

        # 开始消失计时
        self._fade_timer.start(self._duration)

    def _start_fade_out(self):
        """开始淡出动画"""
        self._closing = True
        self._fade_step = 0
        self._fade_timer_anim = QTimer(self)
        self._fade_timer_anim.timeout.connect(self._fade_tick)
        self._fade_timer_anim.start(30)

    def _fade_tick(self):
        self._fade_step += 1
        self._opacity = max(0.0, 1.0 - self._fade_step / 15)
        self.setWindowOpacity(self._opacity)
        if self._opacity <= 0:
            self._fade_timer_anim.stop()
            self._remove_from_stack()
            self.deleteLater()

    def _remove_from_stack(self):
        """从活跃列表中移除并重新排列剩余 toast"""
        ToastWidget._active_toasts = [
            (p, t) for p, t in ToastWidget._active_toasts if t is not self
        ]

    def paintEvent(self, event):
        """自定义绘制：左侧彩色条 + 背景

        背景取 `overlay_bg` 而**不是** `bg_card`：本件是顶层窗口
        （FramelessWindowHint|Tool + WA_TranslucentBackground），底下没有可叠的层，
        而令牌层的 bg_card 是 rgba(255,255,255,0.06) 的半透明纱 —— 用在这里会直接
        透出桌面/别的程序（与微信二维码弹窗同一个坑）。
        """
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # 背景
        # ⚠️ 这里取到的必须是**不透明**色：QColor 解析不了令牌层那种 "rgba(r,g,b,a)"
        # 串（实测 QColor("rgba(255,255,255,0.06)").isValid() == False、getRgb() 给
        # (0,0,0,255)），画出来是**不透明黑**而不是"半透明的白纱"。令牌里其它面全是
        # rgba 写法，哪天 overlay_bg 改成 rgba，这里会静默变成黑块（门禁的 RGB 子句
        # 能红，但只断 alpha 的那种断法会漏掉）。
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(resolved_tokens()["overlay_bg"]))
        p.drawRoundedRect(self.rect(), 10, 10)

        # 左侧彩色条
        accent = QColor(self._accent)
        accent.setAlpha(180)
        p.setBrush(accent)
        p.drawRoundedRect(0, 6, 3, self.height() - 12, 1, 1)

        # 边框
        border_color = QColor(self._accent)
        border_color.setAlpha(40)
        pen = QPen(border_color, 1)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(0, 0, self.width() - 1, self.height() - 1, 10, 10)

        p.end()


class Toast:
    """Toast 入口 — 静态方法快速调用"""

    @staticmethod
    def show(parent, message: str, toast_type: str = "info", duration: int = 3000):
        toast = ToastWidget(parent, message, toast_type, duration)
        toast.show_toast()
        return toast

    @staticmethod
    def info(parent, message: str, duration: int = 3000):
        return Toast.show(parent, message, "info", duration)

    @staticmethod
    def success(parent, message: str, duration: int = 2500):
        return Toast.show(parent, message, "success", duration)

    @staticmethod
    def warning(parent, message: str, duration: int = 3500):
        return Toast.show(parent, message, "warning", duration)

    @staticmethod
    def error(parent, message: str, duration: int = 4000):
        return Toast.show(parent, message, "error", duration)
