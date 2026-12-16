"""背景效果 V4 — 六边形/网格/点阵底纹 + 漂移动画 + 多层叠加

模式:
- MODE_DOT:  点阵底纹（默认，2026-10-31 对齐 mockup-方向D；六边形退役为可选档）
- MODE_GRID: 方格底纹
- MODE_DOT:  点阵底纹
"""

import math
from PyQt6.QtWidgets import QWidget
from PyQt6.QtCore import Qt, QTimer, QPointF
from PyQt6.QtGui import QPainter, QColor, QPen, QPainterPath, QBrush, QPixmap

from .dpi import scale_pixmap
from .styles import resolved_tokens


MODE_HEX = "hex"
MODE_GRID = "grid"
MODE_DOT = "dot"

# 底纹的透明度 —— 换皮前那条硬编码霓虹青就是 ~2% alpha, 观感权重保持不动
# (P3C-7 只换色相, 不换浓淡)。
TINT_ALPHA = 5


class BackgroundGrid(QWidget):
    """背景底纹 — 六边形(默认) / 网格 / 点阵 + 可选漂移动画

    色调: 跟随令牌层(P3C-7)。旧代码是硬编码的霓虹青 `QColor(0,229,255,5)`
    —— 与角色无关, 而 P3C-5 之后聊天区视口是透明的, 这层**真的看得见了**
    (旧皮肤的不透明视口把它盖住), 于是它也成了露在外面的霓虹遗产。
    取令牌(当前 primary, alpha 保持 TINT_ALPHA)而不是中性灰: UI 其余部分一律
    "激活=角色色", 另立一套中性配色就是把唯一真相源掰成两份。
    **没有显式覆盖的入口**: 旧的 set_tint/set_color 全仓零调用者, 留着就是本次
    新造的不可达分支(P3C-7d 删) —— 要换色请改令牌。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._mode = MODE_DOT   # 2026-10-31: 布局 D 贴面 —— 预览图是点阵不是蜂窝
        self._drift_offset = 0.0
        self._drift_x = 0.0
        self._drift_y = 0.0
        self._drift_phase = 0.0
        self._drift_enabled = False
        self._hex_size = 28
        self._dot_tile_key = None
        self._dot_tile = None

        self._drift_timer = QTimer(self)
        self._drift_timer.timeout.connect(self._tick_drift)

    def set_mode(self, mode: str):
        self._mode = mode
        self.update()

    def tint_color(self) -> QColor:
        """底纹色 —— 令牌层的当前角色色(每帧读, 不烘死)"""
        c = QColor(resolved_tokens()["primary"])
        c.setAlpha(TINT_ALPHA)
        return c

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
        """绘制底纹

        **try/finally 收尾(P3C-7d)**: 帧内任何异常都会让 `p.end()` 不被执行, 而
        "未收尾的 QPainter + 它的 paint device"会被 traceback 的帧链**长期拴住**
        (测试侧保留 LogRecord 就是这条链: record.exc_info → traceback → 帧 →
        QPainter), 等控件销毁后 GC 再碰到它 → **访问违例**(实测 exit=139, 连
        summary 都打不出来)。收尾放进 finally 之后, 这类异常只剩"这一帧画到一半"。
        同款形态见 radial_menu.py 的 paintEvent(那里是 P3C-3e 的现场)。
        """
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)

            if self._drift_enabled:
                p.translate(self._drift_x, self._drift_y)

            # 只绘制可见区域
            self._visible_rect = event.rect()

            # 取色一次、传给三个分支: 每帧读令牌 ⇒ 切角色/切主题无刷新钩子也能跟随
            color = self.tint_color()
            if self._mode == MODE_HEX:
                self._paint_hex(p, color)
            elif self._mode == MODE_DOT:
                self._paint_dot(p, color)
            else:
                self._paint_grid(p, color)
        finally:
            p.end()

    def _paint_hex(self, p: QPainter, color: QColor):
        """六边形蜂窝底纹（只绘制可见区域）"""
        hex_size = self._hex_size
        pen = QPen(color, 0.6)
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

    def _paint_grid(self, p: QPainter, color: QColor):
        """方格底纹（只绘制可见区域）"""
        grid_size = 36
        pen = QPen(color, 0.4)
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

    def _paint_dot(self, p: QPainter, color: QColor):
        """点阵底纹（只绘制可见区域）"""
        spacing = 24
        dot_r = 1.2
        # 静态点阵只画一个周期。缩放后周期非整数时保留矢量路径，避免累积偏移。
        dpr = p.device().devicePixelRatioF()
        side = spacing * dpr
        if not self._drift_enabled and side.is_integer():
            key = (color.rgba(), dpr)
            if self._dot_tile_key != key:
                tile = QPixmap(int(side), int(side))
                tile.fill(Qt.GlobalColor.transparent)
                tile = scale_pixmap(tile, spacing, spacing, dpr=dpr)
                with QPainter(tile) as brush:
                    brush.setRenderHint(QPainter.RenderHint.Antialiasing)
                    brush.setPen(Qt.PenStyle.NoPen)
                    brush.setBrush(color)
                    for x in (0, spacing):
                        for y in (0, spacing):
                            brush.drawEllipse(QPointF(x, y), dot_r, dot_r)
                self._dot_tile = tile
                self._dot_tile_key = key
            # 由 Qt 按脏区剪裁，图案原点固定在控件左上角。
            p.drawTiledPixmap(self.rect(), self._dot_tile)
            return

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(color))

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
