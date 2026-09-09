"""Toast 通知系统 — 临时消息弹窗

在窗口右上角堆叠显示，自动消失，支持 info/success/warning/error 四种类型。

用法:
    from .toast import Toast
    Toast.info(parent, "设置已保存")
    Toast.error(parent, "API 连接失败")
"""

from PyQt5.QtWidgets import QWidget, QLabel, QHBoxLayout, QGraphicsOpacityEffect
from PyQt5.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve, QPoint, pyqtProperty
from PyQt5.QtGui import QPainter, QColor, QPen, QBrush

from .styles import theme, mono_font, color_alpha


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

    COLORS = {
        "info": "neon_cyan",
        "success": "success",
        "warning": "warning",
        "error": "error",
    }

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
        t = theme()
        color_attr = self.COLORS.get(self._toast_type, "neon_cyan")
        accent = getattr(t, color_attr, t.neon_cyan)
        icon = self.ICONS.get(self._toast_type, "ℹ")

        self.setFixedHeight(44)
        # 计算宽度基于文字长度
        font_metrics = self.fontMetrics()
        text_width = font_metrics.horizontalAdvance(f"{icon}  {self._message}")
        self.setFixedWidth(min(max(text_width + 60, 200), 400))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)

        # 图标
        icon_label = QLabel(icon)
        icon_label.setFont(mono_font(13))
        icon_label.setStyleSheet(f"color: {accent}; background: transparent; border: none; font-weight: 700;")
        icon_label.setFixedWidth(20)
        icon_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(icon_label)

        # 消息文字
        msg_label = QLabel(self._message)
        msg_label.setFont(mono_font(11))
        msg_label.setStyleSheet(f"color: {t.text_primary}; background: transparent; border: none;")
        msg_label.setWordWrap(False)
        layout.addWidget(msg_label, 1)

        # 整体样式
        self.setStyleSheet(f"""
            ToastWidget {{
                background: {t.bg_card};
                border: 1px solid {color_alpha(accent, 40)};
                border-radius: 10px;
            }}
        """)
        self._accent = accent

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
        """自定义绘制：左侧彩色条 + 背景"""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = theme()

        # 背景
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t.bg_card))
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
