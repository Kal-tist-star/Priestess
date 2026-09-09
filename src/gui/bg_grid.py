"""背景效果 V4 — 六边形/网格/点阵底纹 + 漂移动画 + 多层叠加

模式:
- MODE_HEX:  六边形蜂窝底纹（默认）
- MODE_GRID: 方格底纹
- MODE_DOT:  点阵底纹
"""

import math
from PyQt5.QtWidgets import QWidget
from PyQt5.QtCore import Qt, QTimer, QPointF
from PyQt5.QtGui import QPainter, QColor, QPen, QPainterPath, QBrush

from .styles import theme


MODE_HEX = "hex"
MODE_GRID = "grid"
MODE_DOT = "dot"


class BackgroundGrid(QWidget):
    """背景底纹 — 六边形(默认) / 网格 / 点阵 + 可选漂移动画"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._mode = MODE_HEX
        self._color = QColor(0, 229, 255, 5)  # 霓虹青 ~2% alpha
        self._drift_offset = 0.0
        self._drift_x = 0.0
        self._drift_y = 0.0
        self._drift_phase = 0.0
        self._drift_enabled = False
        self._hex_size = 28

        self._drift_timer = QTimer(self)
        self._drift_timer.timeout.connect(self._tick_drift)

    def set_mode(self, mode: str):
        self._mode = mode
        self.update()

    def set_tint(self, r, g, b, a):
        self._color = QColor(r, g, b, a)
        self.update()

    def set_color(self, color: QColor):
        self._color = color
        self.update()

    def enable_drift(self, enabled: bool = True):
        self._drift_enabled = enabled
        if enabled:
            self._drift_timer.start(50)  # 20fps
        else:
            self._drift_timer.stop()
            self._drift_offset = 0.0
            self._drift_x = 0.0
            self._drift_y = 0.0
        self.update()

    def _tick_drift(self):
        self._drift_phase += 0.015
        self._drift_x = math.sin(self._drift_phase) * 10
        self._drift_y = math.cos(self._drift_phase * 0.7) * 7
        self._drift_offset += 0.2
        if self._drift_offset > 1000:
            self._drift_offset = 0
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        if self._drift_enabled:
            p.translate(self._drift_x, self._drift_y)

        # 只绘制可见区域
        self._visible_rect = event.rect()

        if self._mode == MODE_HEX:
            self._paint_hex(p)
        elif self._mode == MODE_DOT:
            self._paint_dot(p)
        else:
            self._paint_grid(p)

        p.end()

    def _paint_hex(self, p: QPainter):
        """六边形蜂窝底纹（只绘制可见区域）"""
        hex_size = self._hex_size
        pen = QPen(self._color, 0.6)
        p.setPen(pen)

        row_h = hex_size * 1.5
        col_w = hex_size * math.sqrt(3)
        offset_y = self._drift_offset % row_h if self._drift_enabled else 0

        # 使用可见区域限制绘制范围
        vr = getattr(self, '_visible_rect', None)
        if vr:
            y_min = vr.top() - row_h
            y_max = vr.bottom() + row_h
            x_min = vr.left() - col_w
            x_max = vr.right() + col_w
        else:
            y_min, y_max = -row_h, self.height() + row_h
            x_min, x_max = -col_w, self.width() + col_w

        row_start = max(-1, int(y_min / row_h))
        row_end = int(y_max / row_h) + 2
        col_start = max(-1, int(x_min / col_w))
        col_end = int(x_max / col_w) + 2

        for row in range(row_start, row_end):
            y = row * row_h - offset_y
            is_odd = row % 2
            x_offset = col_w * 0.5 if is_odd else 0
            for col in range(col_start, col_end):
                cx = col * col_w + x_offset
                self._draw_hex(p, cx, y, hex_size)

    def _draw_hex(self, painter, cx, cy, size):
        path = QPainterPath()
        for i in range(6):
            angle = math.pi / 3 * i - math.pi / 6
            x = cx + size * 0.55 * math.cos(angle)
            y = cy + size * 0.55 * math.sin(angle)
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        path.closeSubpath()
        painter.drawPath(path)

    def _paint_grid(self, p: QPainter):
        """方格底纹（只绘制可见区域）"""
        grid_size = 36
        pen = QPen(self._color, 0.4)
        p.setPen(pen)

        vr = getattr(self, '_visible_rect', None)
        if vr:
            x_start = vr.left() - vr.left() % grid_size
            x_end = vr.right()
            y_start = vr.top() - vr.top() % grid_size
            y_end = vr.bottom()
        else:
            x_start, x_end = 0, self.width()
            y_start, y_end = 0, self.height()

        for x in range(x_start, x_end + grid_size, grid_size):
            p.drawLine(x, y_start, x, y_end)
        for y in range(y_start, y_end + grid_size, grid_size):
            p.drawLine(x_start, y, x_end, y)

    def _paint_dot(self, p: QPainter):
        """点阵底纹（只绘制可见区域）"""
        spacing = 24
        dot_r = 1.2

        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(self._color))

        vr = getattr(self, '_visible_rect', None)
        if vr:
            x_start = vr.left() - vr.left() % spacing
            x_end = vr.right()
            y_start = vr.top() - vr.top() % spacing
            y_end = vr.bottom()
        else:
            x_start, x_end = 0, self.width()
            y_start, y_end = 0, self.height()

        for x in range(x_start, x_end + spacing, spacing):
            for y in range(y_start, y_end + spacing, spacing):
                p.drawEllipse(QPointF(x, y), dot_r, dot_r)
