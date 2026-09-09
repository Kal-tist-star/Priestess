"""启动画面 — 银狼像素 logo + 像素方块进度条 + 代码字体状态 + fadeOut"""

import os
from PyQt5.QtWidgets import QSplashScreen, QLabel, QVBoxLayout, QWidget
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QPropertyAnimation, QEasingCurve
from PyQt5.QtGui import (
    QPixmap, QPainter, QColor, QFont, QPen,
    QFontDatabase, QLinearGradient, QBrush,
)

# ── 字体工具 ───────────────────────────────────────

_FAMILIES = None


def _available_families():
    try:
        db = QFontDatabase()
        return set(db.families())
    except Exception:
        return set()


def _get_families():
    global _FAMILIES
    if _FAMILIES is None:
        _FAMILIES = _available_families()
    return _FAMILIES


def _try_mono_font(size: int = 14) -> QFont:
    families = _get_families()
    for name in ["JetBrains Mono", "Consolas", "Courier New"]:
        if name in families:
            font = QFont(name, size)
            font.setStyleHint(QFont.Monospace)
            return font
    font = QFont("Courier New", size)
    font.setStyleHint(QFont.Monospace)
    return font


def _try_pixel_font(size: int = 14) -> QFont:
    families = _get_families()
    for name in ["Press Start 2P", "Minecraft", "Courier New"]:
        if name in families:
            return QFont(name, size)
    return QFont("Courier New", size)


# ── 像素进度条（独立组件，供 download_dialog 等复用） ──

class PixelProgressBar:
    """像素方块进度条 — 用方块填充替代连续长条"""

    def __init__(self, blocks: int = 20):
        self._blocks = blocks
        self._bar_color = QColor("#00e5ff")
        self._bg_color = QColor("#1e2040")

    def paint(self, painter: QPainter, x: int, y: int, w: int, h: int, value: int, maximum: int):
        gap = 2
        block_w = max(6, (w - (self._blocks - 1) * gap) / self._blocks)
        filled = int(value / max(maximum, 1) * self._blocks) if maximum > 0 else 0

        for i in range(self._blocks):
            bx = x + int(i * (block_w + gap))
            color = self._bar_color if i < filled else self._bg_color
            painter.fillRect(bx, y, int(block_w), h, color)


# ── 启动画面 ───────────────────────────────────────

class SplashScreen(QSplashScreen):
    """启动画面 — 像素logo + 像素进度条 + fadeOut"""

    load_progress = pyqtSignal(int, str)
    load_finished = pyqtSignal()

    def __init__(self):
        pixmap = QPixmap(600, 360)
        pixmap.fill(QColor("#100d1e"))
        super().__init__(pixmap)

        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self._status = "INITIALIZING..."
        self._progress = 0
        self._progress_bar = PixelProgressBar(blocks=20)

        # 尝试加载银狼 logo
        from ..utils.path_utils import project_root
        logo_path = str(project_root() / "assets" / "silver_wolf.png")
        self._logo_pixmap = QPixmap(logo_path) if os.path.exists(logo_path) else None

        self.load_progress.connect(self._on_progress)
        self.load_finished.connect(self._on_finished)

    def set_status(self, text: str, progress: int):
        self.load_progress.emit(progress, text)

    def _on_progress(self, progress: int, text: str):
        self._progress = progress
        self._status = text
        self.repaint()

    def _on_finished(self):
        self._progress = 100
        self._status = "READY"
        self.repaint()
        # 延迟后 fadeOut
        QTimer.singleShot(500, self._fade_out)

    def _fade_out(self):
        self._anim = QPropertyAnimation(self, b"windowOpacity")
        self._anim.setDuration(400)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.InCubic)
        self._anim.finished.connect(self.close)
        self._anim.start()

    def drawContents(self, painter: QPainter):
        w = self.width()
        h = self.height()

        # 背景渐变
        gradient = QLinearGradient(0, 0, 0, h)
        gradient.setColorAt(0.0, QColor("#100d1e"))
        gradient.setColorAt(1.0, QColor("#141028"))
        painter.fillRect(0, 0, w, h, gradient)

        # 银狼 logo
        logo_y = 60
        if self._logo_pixmap and not self._logo_pixmap.isNull():
            # 居中绘制，最大 120x120
            lw = min(120, self._logo_pixmap.width())
            lh = min(120, self._logo_pixmap.height())
            scaled = self._logo_pixmap.scaled(lw, lh, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            lx = (w - scaled.width()) // 2
            painter.drawPixmap(lx, logo_y, scaled)
        else:
            # 文字 fallback
            pixel_font = _try_pixel_font(28)
            painter.setFont(pixel_font)
            painter.setPen(QColor("#00e5ff"))
            painter.drawText(0, logo_y, w, 40, Qt.AlignCenter, "> SILVER WOLF")

        # 副标题
        mono_font = _try_mono_font(16)
        painter.setFont(mono_font)
        painter.setPen(QColor("#6b7094"))
        painter.drawText(0, logo_y + 50, w, 24, Qt.AlignCenter, "PURESIS V2")

        # 像素进度条
        bar_y = 220
        bar_w = 300
        bar_x = (w - bar_w) // 2
        self._progress_bar.paint(painter, bar_x, bar_y, bar_w, 16, self._progress, 100)

        # 状态文字
        mono_font_12 = _try_mono_font(12)
        painter.setFont(mono_font_12)
        painter.setPen(QColor("#ff00ff"))
        painter.drawText(0, bar_y + 36, w, 20, Qt.AlignCenter, self._status)

        # 百分比
        painter.setPen(QColor("#3d4060"))
        painter.drawText(0, bar_y + 56, w, 16, Qt.AlignCenter, f"{self._progress}%")
