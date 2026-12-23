"""High-DPI sprite renderer for the original v2 desktop pet.

The source atlas contains finite art poses (4–8 per state). We do not invent
extra art frames: pose cadence is time-based and the lightweight idle motion
is subpixel-composited on a precise, approximately 60 Hz render clock.
"""
from __future__ import annotations

import math
import time
from collections import OrderedDict
from pathlib import Path

from PyQt6.QtCore import QPointF, QSize, Qt, QTimer
from PyQt6.QtGui import QCursor, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget


class PetWidget(QWidget):
    """Transparent, non-networked desktop overlay; expensive work only when shown."""

    # row, number of original drawings, poses per second
    ROWS = {
        "idle": (0, 6, 8),
        "right": (1, 8, 16),
        "left": (2, 8, 16),
        "wave": (3, 4, 10),
        "celebrate": (4, 5, 12),
        "failed": (5, 8, 10),
        "waiting": (6, 6, 8),
        "working": (7, 6, 12),
        "review": (8, 6, 10),
    }
    TIMER_MS = 16
    PIXMAPS_LIMIT = 20
    ATLAS_NAME = "pet-atlas-hd.png"
    NATIVE_CELL = QSize(192, 208)
    FALLBACK_CELL = QSize(96, 104)

    def __init__(self, asset_dir):
        super().__init__()
        self.assets = Path(asset_dir)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFixedSize(144, 156)
        self.state = "idle"
        self.frame = 0
        self.drag = None
        self._low_motion = False
        self._pose_epoch = time.monotonic()
        self._preferred_checked = False
        self._atlas = QPixmap()
        self.rows_cache = {}
        self._cache = OrderedDict()
        self._last_paint_signature = None
        self._current_pix = QPixmap()
        self._frame_id = (0, 0)
        self._offset_y = 0.0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(self.TIMER_MS)
        self.timer.timeout.connect(self.tick)
        self._wave_timer = QTimer(self)
        self._wave_timer.setSingleShot(True)
        self._wave_timer.timeout.connect(self._finish_wave)
        self.setToolTip("拖动桌宠；双击打招呼；右键隐藏。")

    @property
    def low_motion(self):
        return self._low_motion

    @low_motion.setter
    def low_motion(self, value):
        value = bool(value)
        if value == self._low_motion:
            return
        self._low_motion = value
        self._pose_epoch = time.monotonic()
        self._last_paint_signature = None
        if self.isVisible():
            if value:
                self.timer.stop()
                self.tick()
            else:
                self.tick()
                self.timer.start()

    @property
    def source_cell_size(self):
        """Actual original drawing size, not the onscreen upscaled pixmap."""
        return QSize(self.NATIVE_CELL if not self._atlas.isNull() else self.FALLBACK_CELL)

    def _load_preferred(self):
        if self._preferred_checked:
            return
        self._preferred_checked = True
        file = self.assets / self.ATLAS_NAME
        if not file.is_file():
            return
        candidate = QPixmap(str(file))
        if candidate.size() == QSize(8 * 192, 11 * 208):
            self._atlas = candidate

    def _source_frame(self, row, col):
        self._load_preferred()
        if not self._atlas.isNull():
            return self._atlas.copy(col * 192, row * 208, 192, 208)
        if row not in self.rows_cache:
            self.rows_cache[row] = QPixmap(str(self.assets / f"pet-row-{row}.png"))
        sheet = self.rows_cache[row]
        if sheet.width() >= (col + 1) * 96 and sheet.height() >= 104:
            return sheet.copy(col * 96, 0, 96, 104)
        # Failed or incomplete custom asset directories may still have a portrait.
        return QPixmap(str(self.assets / "pet.png"))

    def _scaled_frame(self, row, col, dpr):
        dpr = max(1.0, float(dpr))
        # DPR participates in the cache key; crossing Windows monitors scales
        # from the original atlas rather than resampling yesterday's pixmap.
        width = max(1, round(self.width() * dpr))
        height = max(1, round(self.height() * dpr))
        key = (row, col, width, height, dpr)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        source = self._source_frame(row, col)
        pix = source.scaled(
            QSize(width, height),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pix.setDevicePixelRatio(dpr)
        self._cache[key] = pix
        while len(self._cache) > self.PIXMAPS_LIMIT:
            self._cache.popitem(last=False)
        return pix

    def set_state(self, state):
        if state not in self.ROWS:
            state = "idle"
        if state == self.state:
            if state == "wave" and self.isVisible():self._wave_timer.start(1500)
            return
        if state != "wave":
            self._wave_timer.stop()
        self.state = state
        self.frame = 0
        self._pose_epoch = time.monotonic()
        self._last_paint_signature = None
        if self.isVisible():
            self.tick()
            if state == "wave":self._wave_timer.start(1500)

    @staticmethod
    def gaze_frame(dx, dy):
        distance = math.hypot(dx, dy)
        if not 25 < distance < 550:
            return None
        angle = (math.degrees(math.atan2(dx, -dy)) + 360) % 360
        idx = int((angle + 11.25) // 22.5) % 16
        return 9 + idx // 8, idx % 8

    def frame_at(self, elapsed, gaze=None):
        row, n, fps = self.ROWS[self.state]
        if self.low_motion:
            return row, 0, 0.0
        if gaze is not None and self.state == "idle" and self.drag is None:
            row, col = gaze
        else:
            col = int(max(0.0, elapsed) * fps) % n
        # Continuous tiny idle/waiting displacement, no crossfading faces
        # or moving the intentionally stationary working ("阿巴") head.
        dy = .85 * math.sin(elapsed * math.tau / 2.2) if self.state in ("idle", "waiting") else 0.0
        return row, col, dy

    def tick(self):
        if not self.isVisible():
            return
        elapsed = max(0.0, time.monotonic() - self._pose_epoch)
        gaze = None
        if self.state == "idle" and not self.low_motion and self.drag is None:
            p = QCursor.pos() - self.frameGeometry().center()
            gaze = self.gaze_frame(p.x(), p.y())
        row, col, dy = self.frame_at(elapsed, gaze)
        dpr = self.devicePixelRatioF()
        # Pose assets scale once per physical target/DPR; pure motion is cheap.
        identity = (row, col, self.width(), self.height(), dpr)
        if self._last_paint_signature is None or identity != self._last_paint_signature[:5]:
            self._current_pix = self._scaled_frame(row, col, dpr)
        self.frame = col
        self._frame_id = row, col
        self._offset_y = dy
        sig = identity + (round(dy, 3),)
        if sig != self._last_paint_signature:
            self._last_paint_signature = sig
            self.update()

    def paintEvent(self, e):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # Explicit clear: always remove the previous translucent pose.
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        pix = self._current_pix
        if not pix.isNull():
            if pix.devicePixelRatio() != self.devicePixelRatioF():
                row, col = self._frame_id
                pix = self._scaled_frame(row, col, self.devicePixelRatioF())
                self._current_pix = pix
            size = pix.deviceIndependentSize()
            painter.drawPixmap(
                QPointF((self.width() - size.width()) / 2.0,
                        (self.height() - size.height()) / 2.0 + self._offset_y),
                pix,
            )
        painter.end()

    def showEvent(self, e):
        super().showEvent(e)
        self._pose_epoch = time.monotonic()
        self._last_paint_signature = None
        self.tick()
        if not self.low_motion:
            self.timer.start()
        if self.state == "wave":self._wave_timer.start(1500)

    def hideEvent(self, e):
        self.timer.stop()
        self._wave_timer.stop()
        if self.state == "wave":
            self.state = "idle"
        self.drag = None
        self.rows_cache.clear()
        self._atlas = QPixmap()
        self._preferred_checked = False
        self._current_pix = QPixmap()
        self._cache.clear()
        self._last_paint_signature = None
        super().hideEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.hide()
            e.accept()
            return
        if e.button() == Qt.MouseButton.LeftButton:
            self.drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self.drag is not None:
            dest = e.globalPosition().toPoint() - self.drag
            if abs(dest.x() - self.x()) > 3:
                self.set_state("right" if dest.x() > self.x() else "left")
            self.move(dest)
            e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.drag = None
            # Native double-click sequence ends in a release; keep the wave
            # alive through that release instead of resetting immediately.
            if self.state != "wave":
                self.set_state("idle")
            e.accept()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.drag = None
            self.set_state("wave")
            self._wave_timer.start(1500)
            e.accept()

    def _finish_wave(self):
        if self.state == "wave":
            self.set_state("idle")
