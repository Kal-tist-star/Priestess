"""桌宠头顶的气泡 —— 让她"自己冒一句话"

这不是通知，是**碎碎念**：dsh-pet 里它是头顶那个小气泡，十秒就散。所以本组件的
全部职责只有三件：算准字宽、贴到宠物头顶、到点淡出。**不抢焦点、不接鼠标**
（`WA_TransparentForMouseEvents`）—— 一闪而过的气泡挡住了拖拽手感，比不说话还烦。

为什么是独立窗口而不是画在 overlay 里
--------------------------------------
overlay 的尺寸**就是宠物本身**（UpdateLayeredWindow 逐像素绘制，见 desktop_overlay
`__init__` 末尾那段），气泡要长到它头顶外面去。往 overlay 里塞就得在宠物上方永久
留一块空白，等于把宠物往下压一截 —— 不冒话的时候那块空白还在。

Windows 上透明置顶窗的黑屏坑（dsh-pet README:89 记过）针对的是**视频合成**，
纯 QPainter 绘制不受影响；且这里窗口比气泡只大一圈，不满足"完整盖住视频窗"。
"""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from .styles import px_font
from .design_tokens import FONT_SIZES


class PetBubble(QWidget):
    """宠物头顶的对话气泡（无边框、透明、点击穿透、不抢焦点）"""

    MAX_WIDTH = 260
    PAD_X, PAD_Y = 12, 8
    TAIL_H = 7
    RADIUS = 12
    FADE_MS = 220

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)

        self._text = ""
        self._font = px_font(FONT_SIZES['body'])
        self._bg = QColor(22, 24, 34, 236)
        self._border = QColor(120, 160, 255, 110)
        self._fg = QColor(234, 240, 255)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(self.FADE_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        # 宠物挪动时要跟着走：调用方每帧/每次移动调 follow()，这里不做定时轮询
        self._anchor_rect: QRect | None = None

    # ── 外观 ──
    def set_colors(self, bg: QColor, border: QColor, fg: QColor) -> None:
        """换配色（主题切换时调；不调就是深色默认档）"""
        self._bg, self._border, self._fg = bg, border, fg
        if self.isVisible():
            self.update()

    def set_font(self, font: QFont) -> None:
        self._font = font
        if self.isVisible():
            self._relayout()

    # ── 说话 ──
    def say(self, text: str, msec: int = 10_000, pet_rect: QRect | None = None) -> None:
        """冒一句话。`msec` 到点淡出；传 pet_rect 就贴在它头顶

        重复说话**不叠加**：覆盖文字、重置计时、直接继续显示（淡入只在从隐藏
        变可见时做一次，否则连冒两句会闪两下）。
        """
        text = (text or "").strip()
        if not text:
            return
        self._text = text
        if pet_rect is not None:
            self._anchor_rect = QRect(pet_rect)
        self._relayout()
        self._hide_timer.start(max(800, int(msec)))
        if self.isVisible():
            self.update()
            return
        self.setWindowOpacity(0.0)
        self.show()
        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def follow(self, pet_rect: QRect) -> None:
        """宠物动了：气泡跟着挪（没显示时什么都不做）"""
        self._anchor_rect = QRect(pet_rect)
        if self.isVisible():
            self._relayout()

    def dismiss(self) -> None:
        """立刻收起（切角色 / 桌宠关掉时用）"""
        self._hide_timer.stop()
        self._anim.stop()
        self.hide()

    @property
    def is_speaking(self) -> bool:
        return self.isVisible()

    # ── 内部 ──
    # Qt6 把换行放在 TextFlag、对齐放在 AlignmentFlag —— 两个枚举不能直接或，
    # 得先各自转 int 再拼（drawText/boundingRect 收的就是 int flags）
    _TEXT_FLAGS = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)

    def _text_size(self) -> tuple[int, int]:
        fm = QFontMetrics(self._font)
        max_w = self.MAX_WIDTH - 2 * self.PAD_X
        rect = fm.boundingRect(
            QRect(0, 0, max_w, 2000),
            self._TEXT_FLAGS,
            self._text,
        )
        return max(24, rect.width()), max(16, rect.height())

    def _relayout(self) -> None:
        tw, th = self._text_size()
        self.resize(tw + 2 * self.PAD_X, th + 2 * self.PAD_Y + self.TAIL_H)
        anchor = self._anchor_rect
        if anchor is None:
            return
        screen = self.screen()
        geo = screen.availableGeometry() if screen is not None else None
        x = anchor.center().x() - self.width() // 2
        y = anchor.top() - self.height() - 2
        if geo is not None:
            x = max(geo.left() + 2, min(x, geo.right() - self.width() - 2))
            if y < geo.top() + 2:          # 贴到屏幕顶了：翻到宠物下边
                y = anchor.bottom() + 2
        self.move(QPoint(int(x), int(y)))

    def _fade_out(self) -> None:
        self._anim.stop()
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.finished.connect(self._after_fade)
        self._anim.start()

    def _after_fade(self) -> None:
        self.hide()

    # ── 绘制 ──
    def paintEvent(self, event):  # noqa: N802 —— Qt 命名
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        body = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - self.TAIL_H - 1.0)
        path = QPainterPath()
        path.addRoundedRect(body, self.RADIUS, self.RADIUS)
        # 尾巴：底部中间一个小三角，尖朝下
        cx = self.width() / 2.0
        tail = QPainterPath()
        tail.moveTo(cx - 6, body.bottom() - 0.5)
        tail.lineTo(cx, self.height() - 0.5)
        tail.lineTo(cx + 6, body.bottom() - 0.5)
        tail.closeSubpath()
        path = path.united(tail)

        p.setPen(QPen(self._border, 1.0))
        p.setBrush(self._bg)
        p.drawPath(path)

        p.setPen(self._fg)
        p.setFont(self._font)
        text_rect = QRect(
            self.PAD_X, self.PAD_Y,
            self.width() - 2 * self.PAD_X,
            self.height() - 2 * self.PAD_Y - self.TAIL_H,
        )
        p.drawText(text_rect, self._TEXT_FLAGS | int(Qt.AlignmentFlag.AlignVCenter), self._text)
        p.end()


__all__ = ["PetBubble"]
