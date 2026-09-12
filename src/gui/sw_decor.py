"""银狼赛博朋克装饰组件 V4

增强视觉效果：粒子效果、玻璃卡片、霓虹按钮、呼吸灯、像素风装饰

组件清单:
- ParticleSystem:  漂浮粒子背景
- NeonDivider:     霓虹渐变分隔线（青→品红）
- StatusDot:       状态圆点（呼吸灯/六边形/脉冲）
- PixelLabel:      等宽代码标签
- PixelButton:     霓虹发光按钮
- GlowCard:        毛玻璃发光卡片
- NeonBadge:       霓虹标签
- ScanlineOverlay: 扫描线覆盖层
- GlowBorderWidget: 呼吸发光边框容器
- NeonRing:        霓虹进度环
"""

import math
import random
from PyQt5.QtWidgets import QWidget, QLabel, QPushButton, QFrame
from PyQt5.QtCore import Qt, QTimer, QPointF, QRectF
from PyQt5.QtGui import (
    QPainter, QColor, QPen, QFont, QPolygonF,
    QRadialGradient, QLinearGradient, QBrush, QPainterPath,
)

from .splash_screen import _try_mono_font
from .styles import theme, color_alpha, px_mono_font, resolved_tokens


# ============================================================
#  粒子系统 — 背景漂浮粒子
# ============================================================

class ParticleSystem(QWidget):
    """漂浮粒子背景 — 微弱发光粒子缓慢上升"""

    def __init__(self, parent=None, count=50):
        super().__init__(parent)
        self._particles = []
        self._count = count
        self._paused = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self._init_particles()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)  # 20fps

    def set_paused(self, paused: bool):
        """拖拽时暂停粒子动画以节省CPU"""
        self._paused = paused

    def _init_particles(self):
        self._particles = []
        for _ in range(self._count):
            self._particles.append(self._new_particle(2000, 2000))

    def _new_particle(self, w, h):
        t = theme()
        colors = [t.neon_cyan, t.neon_pink, t.neon_purple]
        return {
            "x": random.random() * max(w, 100),
            "y": random.random() * max(h, 100),
            "vx": (random.random() - 0.5) * 0.3,
            "vy": -random.random() * 0.5 - 0.1,
            "size": random.random() * 2.5 + 0.5,
            "alpha": random.random() * 0.4 + 0.1,
            "color": random.choice(colors),
            "life": random.random() * 0.8 + 0.2,
            "decay": random.random() * 0.001 + 0.0005,
        }

    def _tick(self):
        if self._paused:
            return
        w = max(self.width(), 100)
        h = max(self.height(), 100)
        for p in self._particles:
            p["x"] += p["vx"]
            p["y"] += p["vy"]
            p["life"] -= p["decay"]

            if p["y"] < -10 or p["life"] <= 0 or p["x"] < -10 or p["x"] > w + 10:
                new_p = self._new_particle(w, h)
                new_p["y"] = h + random.random() * 20
                p.update(new_p)

        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        for particle in self._particles:
            c = QColor(particle["color"])
            alpha = int(particle["alpha"] * 255 * particle["life"])
            if alpha <= 0:
                continue
            c.setAlpha(alpha)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(c))
            size = particle["size"]
            painter.drawEllipse(QRectF(
                particle["x"] - size,
                particle["y"] - size,
                size * 2, size * 2,
            ))

        painter.end()

    def resizeEvent(self, event):
        super().resizeEvent(event)


# ============================================================
#  像素分隔线（旧版保留兼容）
# ============================================================

class PixelDivider(QWidget):
    """像素风分割线 — 虚线段"""
    def __init__(self, color="#00e5ff", parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedHeight(2)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        pen = QPen(self._color, 1)
        painter.setPen(pen)
        w = self.width()
        for x in range(0, w, 6):
            painter.drawLine(x, 0, min(x + 3, w), 0)
        painter.end()


# ============================================================
#  霓虹渐变分隔线
# ============================================================

class NeonDivider(QWidget):
    """霓虹渐变分隔线 — 青→品红双线"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(3)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        t = theme()

        # 上线：青色渐变
        c1 = QColor(t.neon_cyan)
        c1.setAlpha(80)
        c1m = QColor(t.neon_cyan)
        c1m.setAlpha(150)

        g1 = QLinearGradient(0, 0, w, 0)
        g1.setColorAt(0.0, QColor(0, 0, 0, 0))
        g1.setColorAt(0.2, c1)
        g1.setColorAt(0.5, c1m)
        g1.setColorAt(0.8, c1)
        g1.setColorAt(1.0, QColor(0, 0, 0, 0))

        p.setPen(QPen(QBrush(g1), 1.0))
        p.drawLine(0, 0, w, 0)

        # 下线：品红渐变（偏移2px）
        c2 = QColor(t.neon_pink)
        c2.setAlpha(40)
        c2m = QColor(t.neon_pink)
        c2m.setAlpha(80)

        g2 = QLinearGradient(0, 0, w, 0)
        g2.setColorAt(0.0, QColor(0, 0, 0, 0))
        g2.setColorAt(0.3, c2)
        g2.setColorAt(0.5, c2m)
        g2.setColorAt(0.7, c2)
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))

        p.setPen(QPen(QBrush(g2), 1.0))
        p.drawLine(0, 2, w, 2)

        p.end()


# ============================================================
#  状态圆点指示器
# ============================================================

class StatusDot(QWidget):
    """状态圆点指示器
    - ready:   绿色圆 + 外发光
    - loading: 黄色圆 + 脉冲动画
    - error:   红色圆 + 静态
    - game:    六边形 + 青色发光
    """

    COLORS = {
        "ready": "#00ff88",
        "loading": "#ffaa00",
        "error": "#ff4060",
        "game": "#00e5ff",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self._status = "ready"
        self._hover = False
        self._pulse_value = 0.0
        self._pulse_dir = 1
        self.setToolTip("就绪")
        self.setMouseTracking(True)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.timeout.connect(self._tick_pulse)

    def set_status(self, status: str):
        self._status = status
        tips = {
            "ready": "就绪",
            "loading": "推理中...",
            "error": "错误",
            "game": "GAME MODE ACTIVE",
        }
        self.setToolTip(tips.get(status, ""))

        if status == "loading":
            self._pulse_value = 0.0
            self._pulse_timer.start(50)
        else:
            self._pulse_timer.stop()
            self._pulse_value = 0.0

        self.update()

    def _tick_pulse(self):
        self._pulse_value += 0.06 * self._pulse_dir
        if self._pulse_value >= 1.0:
            self._pulse_value = 1.0
            self._pulse_dir = -1
        elif self._pulse_value <= 0.0:
            self._pulse_value = 0.0
            self._pulse_dir = 1
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        cx, cy = self.width() / 2, self.height() / 2
        r = 5.0 if self._status != "game" else 6.0

        color = QColor(self.COLORS.get(self._status, self.COLORS["ready"]))

        if self._status == "loading":
            opacity = 0.4 + 0.6 * self._pulse_value
            c = QColor(color)
            c.setAlphaF(opacity)
            painter.setPen(Qt.NoPen)
            painter.setBrush(c)
            scale = 0.8 + 0.4 * self._pulse_value
            draw_r = r * scale
            painter.drawEllipse(
                int(cx - draw_r), int(cy - draw_r),
                int(draw_r * 2), int(draw_r * 2),
            )
        elif self._status == "game":
            gradient = QRadialGradient(cx, cy, r + 4)
            gradient.setColorAt(0.0, QColor(0, 229, 255, 60))
            gradient.setColorAt(1.0, QColor(0, 229, 255, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(gradient))
            painter.drawEllipse(int(cx - r - 4), int(cy - r - 4), int((r + 4) * 2), int((r + 4) * 2))

            points = []
            for i in range(6):
                angle = math.pi / 3 * i - math.pi / 6
                px = cx + r * math.cos(angle)
                py = cy + r * math.sin(angle)
                points.append(QPointF(px, py))
            polygon = QPolygonF(points)
            painter.setBrush(color)
            painter.drawPolygon(polygon)
        else:
            if self._status == "ready":
                gradient = QRadialGradient(cx, cy, r + 3)
                gradient.setColorAt(0.0, QColor(0, 255, 136, 50))
                gradient.setColorAt(1.0, QColor(0, 255, 136, 0))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(gradient))
                painter.drawEllipse(int(cx - r - 3), int(cy - r - 3), int((r + 3) * 2), int((r + 3) * 2))

            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(int(cx - r), int(cy - r), int(r * 2), int(r * 2))

        if self._hover:
            painter.setPen(QPen(color.lighter(150), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(
                int(cx - r - 2), int(cy - r - 2),
                int((r + 2) * 2), int((r + 2) * 2),
            )

        painter.end()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()


# ============================================================
#  霓虹发光按钮
# ============================================================

class PixelButton(QPushButton):
    """发光按钮 — 角色色描边/墨 + hover 光晕

    color=None(默认) = **不写任何内联样式表**, 色由祖先的玻璃契约给(认领
    objectName, 见 glass_qss 的 #GlassStopBtn)。这是刻意的: 控件自己挂一份
    样式表就是"最近的、身上有样式表的祖先", 契约到不了它, 色又会停在构造那一刻
    (P3B-4/P3C-1 反复踩过的那条线)。显式给色时保留旧行为(自成一体的内联样式),
    供聊天区之外的装饰用途。hover 光晕本来就是自绘的 ⇒ 那一层每帧读当前令牌。
    """
    def __init__(self, text="", color=None, parent=None):
        super().__init__(text, parent)
        self._color = color                  # None = 跟随祖先契约/令牌
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        # 字号: 旧代码是 _try_mono_font(10) —— 第二个参数是 **pt**, 本机 120 DPI
        # 下按 120/72 换算 ≈16.7px; 设计意图是 10px。改走 Task 2 的 px 出口。
        self.setFont(px_mono_font(10))
        self.setFixedHeight(30)
        self.setMinimumWidth(60)
        if color is not None:
            self.setStyleSheet(f"""
                QPushButton {{
                    background: transparent;
                    color: {color};
                    border: 1px solid {color};
                    padding: 5px 14px;
                    border-radius: 6px;
                    font-weight: 600;
                    letter-spacing: 1px;
                }}
                QPushButton:hover {{
                    background: {color_alpha(color, 15)};
                    border-color: {color};
                }}
                QPushButton:pressed {{
                    background: {color_alpha(color, 30)};
                }}
            """)

    def ink(self) -> str:
        """描边/墨色 —— 显式色优先, 否则跟随令牌层的当前角色色(#RRGGBB)"""
        return self._color or resolved_tokens()["primary"]

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._hover:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            glow = QColor(self.ink())        # 每帧读令牌: 切角色/切主题即时跟随
            glow.setAlpha(20)
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawRoundedRect(QRectF(-2, -2, self.width() + 4, self.height() + 4), 8, 8)
            p.end()


# ============================================================
#  等宽代码标签
# ============================================================

class PixelLabel(QLabel):
    """等宽代码标签 — 代码字体; 字号走 px 出口(Task 2), 色可显式给也可留给契约

    color=None(默认) = **不写任何内联样式表**: 让祖先的玻璃契约供色(认领
    objectName, 见 glass_qss 的 #GlassCallStatus / #GlassThinkingLabel)。理由与
    PixelButton 同: 控件自己挂一份样式表, 契约就到不了它 —— 色会停在构造那一刻,
    切角色/切主题都不动(正是"构造期烘死"那一类)。显式给色时保留旧行为。
    """
    def __init__(self, text="", color=None, size=12, parent=None):
        super().__init__(text, parent)
        self._color = color                  # None = 跟随祖先契约/令牌
        # 字号: 旧代码是 _try_mono_font(size) —— 第二个参数是 **pt**, 本机 120 DPI
        # 下按 120/72 换算(11pt ≈ 18.3px), 与 QSS 的 px 同屏并排就是一大一小。
        # 设计值保持原样(10/11 不在令牌三档 body/sub/hint 里, 硬套会顺手改观感 ——
        # 同径向菜单 16 档的裁定), 只换单位 ⇒ Task 2 的 px 出口。
        self.setFont(px_mono_font(size))
        if color is not None:
            self.setStyleSheet(f"color: {color}; background: transparent; "
                               f"border: none; font-weight: 600;")


# ============================================================
#  毛玻璃发光卡片
# ============================================================

class GlowCard(QFrame):
    """毛玻璃发光卡片 — 半透明底 + 微弱霓虹边框 + 可选六边形底纹"""

    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self._title = title
        self._hex_pattern = False
        t = theme()
        self.setObjectName("glowCard")
        self.setStyleSheet(f"""
            QFrame#glowCard {{
                background: {t.bg_card};
                border: 1px solid {t.border};
                border-radius: 12px;
            }}
        """)

    def enable_hex_pattern(self, enabled: bool = True):
        self._hex_pattern = enabled
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._hex_pattern:
            return

        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        hex_size = 18
        border_color = QColor(t.primary)
        border_color.setAlpha(12)
        pen = QPen(border_color)
        pen.setWidth(1)
        p.setPen(pen)

        for y in range(0, self.height(), int(hex_size * 1.5)):
            offset = (y // int(hex_size * 1.5)) % 2 * hex_size * 0.75
            for x in range(-int(hex_size), self.width() + int(hex_size), int(hex_size * 1.5)):
                self._draw_hex(p, x + offset, y, hex_size)

        p.end()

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


# ============================================================
#  霓虹标签
# ============================================================

class NeonBadge(QLabel):
    """霓虹标签 — 圆角 + 发光底色"""

    def __init__(self, text="", color="#00e5ff", parent=None):
        super().__init__(text, parent)
        self._color = color
        self.setAlignment(Qt.AlignCenter)
        self.setFixedHeight(22)
        self.setFont(_try_mono_font(9))
        self._update_style()

    def _update_style(self):
        c = self._color
        self.setStyleSheet(f"""
            QLabel {{
                background: {color_alpha(c, 15)};
                color: {c};
                border: 1px solid {color_alpha(c, 30)};
                border-radius: 11px;
                padding: 2px 10px;
                font-weight: 600;
            }}
        """)

    def set_color(self, color: str):
        self._color = color
        self._update_style()


# ============================================================
#  扫描线覆盖层
# ============================================================

class ScanlineOverlay(QWidget):
    """扫描线覆盖层 — 极淡水平线纹理，营造CRT质感"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._opacity = 0.03

    def set_opacity(self, opacity: float):
        self._opacity = max(0.0, min(1.0, opacity))
        self.update()

    def paintEvent(self, event):
        t = theme()
        if not t.scanline_enabled:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        color = QColor(255, 255, 255)
        color.setAlphaF(self._opacity)
        p.setPen(QPen(color, 1))

        # 只绘制可见区域，避免4000x4000全量绘制
        rect = event.rect()
        y_start = max(0, rect.top() - rect.top() % 3)
        y_end = min(rect.bottom(), self.height())
        w = rect.right()
        for y in range(y_start, y_end, 3):
            p.drawLine(rect.left(), y, w, y)

        p.end()


# ============================================================
#  呼吸发光边框容器
# ============================================================

class GlowBorderWidget(QWidget):
    """带呼吸发光边框的容器组件"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    def _tick(self):
        self._phase += 0.05
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        t = theme()
        if not t.scanline_enabled:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        glow_alpha = int(15 + 30 * (math.sin(self._phase) + 1) / 2)

        # 外发光层
        for i in range(4):
            c = QColor(t.neon_cyan)
            c.setAlpha(max(0, glow_alpha - i * 8))
            pen = QPen(c, 1)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            margin = i + 1
            p.drawRoundedRect(
                self.rect().adjusted(margin, margin, -margin, -margin),
                8 + i, 8 + i,
            )

        p.end()


# ============================================================
#  霓虹进度环
# ============================================================

# 跟踪环(text_hint 的压低版)的 alpha —— 旧皮跟的是旧主题的 border 深紫, 在深色
# 底上大约就是这个量级。**不能用令牌 border**: 深色档的 border/border_soft/
# scrollbar_* 都是 `rgba(...)` 串, 那是只给 QSS 的格式 —— QColor("rgba(...)")
# 解析失败且**不报错**, 直接喂给 QPen 会静默画成纯黑(实测: 跟踪环变成一圈 #000000)。
# 自绘件要用带 alpha 的色, 按令牌格式契约从 **#hex** 令牌派生。
RING_TRACK_ALPHA = 50


class NeonRing(QWidget):
    """霓虹进度环 — 用于加载状态(思考中的那只)

    取色每帧从令牌层来(P3C-7): 跟踪环 = text_hint 压低到 RING_TRACK_ALPHA,
    旋转弧 = emphasis_stops 的两端 —— 换皮前取旧 Theme 的 neon_cyan→neon_pink,
    与角色无关, 切角色纹丝不动。环形是自绘件, 每帧重画 ⇒ 不需要任何刷新钩子。
    """

    def __init__(self, parent=None, size=40):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(30)
        self.hide()

    def track_color(self) -> QColor:
        """跟踪环的色 —— 每帧从令牌取(text_hint 压低到 RING_TRACK_ALPHA)

        单出口: paintEvent 与门禁读的是同一份口径。取 **#hex** 令牌派生而不是
        令牌 border —— 深色档的 border 是 rgba 串, 见 RING_TRACK_ALPHA 的说明。
        """
        c = QColor(resolved_tokens()["text_hint"])
        c.setAlpha(RING_TRACK_ALPHA)
        return c

    def _tick(self):
        self._angle = (self._angle + 8) % 360
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tok = resolved_tokens()

        cx, cy = self.width() // 2, self.height() // 2
        r = min(cx, cy) - 4

        # 跟踪环
        bg_pen = QPen(self.track_color(), 2)
        p.setPen(bg_pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(cx - r, cy - r, r * 2, r * 2)

        # 旋转弧: 角色专属色的强调渐变(令牌 emphasis_stops, 已按模式折叠)
        arc0, arc1 = tok["emphasis_stops"]
        grad = QLinearGradient(cx - r, cy, cx + r, cy)
        grad.setColorAt(0.0, QColor(arc0))
        grad.setColorAt(1.0, QColor(arc1))
        arc_pen = QPen(QBrush(grad), 3)
        arc_pen.setCapStyle(Qt.RoundCap)
        p.setPen(arc_pen)
        p.drawArc(cx - r, cy - r, r * 2, r * 2, self._angle * 16, 120 * 16)

        p.end()


# ============================================================
#  霓虹角标（旧版保留兼容）
# ============================================================

class NeonCorner(QWidget):
    """霓虹角标"""
    def __init__(self, corner="tl", color="#00e5ff", size=12, parent=None):
        super().__init__(parent)
        self._corner = corner
        self._color = QColor(color)
        self._size = size
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(self._color, 1.5)
        painter.setPen(pen)
        s = self._size
        if self._corner == "tl":
            painter.drawLine(0, 0, s - 2, 0)
            painter.drawLine(0, 0, 0, s - 2)
        elif self._corner == "tr":
            painter.drawLine(2, 0, s, 0)
            painter.drawLine(s, 0, s, s - 2)
        elif self._corner == "bl":
            painter.drawLine(0, s, s - 2, s)
            painter.drawLine(0, 2, 0, s)
        elif self._corner == "br":
            painter.drawLine(2, s, s, s)
            painter.drawLine(s, 2, s, s)
        painter.end()
