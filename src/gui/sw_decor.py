"""银狼赛博朋克装饰组件 V4

增强视觉效果：粒子效果、玻璃卡片、霓虹按钮、呼吸灯、像素风装饰

组件清单:
- ParticleSystem:  漂浮粒子背景
- NeonDivider:     霓虹渐变分隔线（青→品红）
- StatusDot:       状态圆点（呼吸灯/六边形/脉冲）
- PixelLabel:      等宽代码标签        ← **需认领契约**(见下)
- PixelButton:     霓虹发光按钮        ← **需认领契约**(见下)
- GlowCard:        毛玻璃发光卡片
- NeonBadge:       霓虹标签            ← color 形参(见下)
- GlowBorderWidget: 呼吸发光边框容器
- NeonRing:        霓虹进度环

⚠️ **取色约定在本文件里有两套, 且互斥(下一个作者必读)**:
  ① **需认领契约**(PixelLabel / PixelButton): 它们**不写内联样式表**, 色(墨/描边/
     底)由祖先的玻璃契约下发 —— 认领 objectName 后见 glass_qss 的 #GlassCallStatus
     / #GlassThinkingLabel / #GlassStopBtn。**没有契约祖先时它们没有样式**(标签回落
     调色板默认墨色、按钮连边框与底都没有), 所以这两件只该用在玻璃契约子树里。
     纪律的理由: 控件自己挂一份样式表会落在**更近的一层**, 就近压过契约(判别表见
     tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_cascade_not_truncation)。
     将来 logo/徽记/闪屏徽记之类**没有契约子树**的场景要用像素件, 请走 ②(或在那个
     场景里自建契约), 别把"给这两件传色"的能力加回来 —— 那会同时复活"两个来源"。
  ② **color 形参**(NeonBadge / PixelDivider / NeonCorner): 构造时给色, 内联样式表
     自成一体的老约定, 适用于任何位置(NeonBadge 是 main_window 的角色徽记)。
"""

import math
import random
from PyQt6.QtWidgets import QWidget, QLabel, QPushButton, QFrame
from PyQt6.QtCore import Qt, QTimer, QPointF, QRectF
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QPolygonF, QPalette, QRadialGradient, QLinearGradient,
    QBrush, QPainterPath,
)

from .styles import theme, color_alpha, resolved_tokens, apply_px_font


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
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        for particle in self._particles:
            c = QColor(particle["color"])
            alpha = int(particle["alpha"] * 255 * particle["life"])
            if alpha <= 0:
                continue
            c.setAlpha(alpha)
            painter.setPen(Qt.PenStyle.NoPen)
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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        pen = QPen(self._color, 1)
        painter.setPen(pen)
        w = self.width()
        for x in range(0, w, 6):
            painter.drawLine(x, 0, min(x + 3, w), 0)
        painter.end()


# ============================================================
#  角色色分隔线(条的下沿)
# ============================================================

# 两行线的 (y, 端点 alpha, 中段 alpha, 渐变起点, 渐变终点) —— alpha 沿用换皮前的量级
# (旧皮: 青 80/150 在上、品红 40/80 在下), 只把**两个色相收成一个角色色**, 于是
# 原来的"青→品红"变成"同一角色色的两档浓度"。3px 的线要看得见, 又不能变成荧光棒。
DIVIDER_LINES = ((0, 80, 150, 0.2, 0.8), (2, 40, 80, 0.3, 0.7))


def _tint(c: QColor, alpha: int) -> QColor:
    """QColor 副本改 alpha —— 自绘件要的是色对象, 不是 styles.color_alpha 的 rgba 串"""
    out = QColor(c)
    out.setAlpha(alpha)
    return out


class NeonDivider(QWidget):
    """条的下沿那道 3px 分隔线(P5-A 起取**角色色**)

    ⚠️ **高度 3px 不能动**: `glass_drawer` 里"常量算不出标题栏与角色头部之间那道
    NeonDivider(3px)"那段注释与 `_drawer_anchor()` 的实测锚点 (48, 123) 都钉在它上面。

    取色: 换皮前读旧 Theme 的 `neon_cyan`/`neon_pink`(与角色无关, 切角色纹丝不动),
    现在读 `resolved_tokens()["primary"]` —— 它**已按模式折叠**(浅色档自动换成加深版
    `light_primary`), 所以浅色底上也够看; 两行只差 alpha。

    ⚠️ 与 NeonRing 的差别(别照它抄"不需要刷新钩子"): 环形有 30ms 定时器每帧重画;
    这条线**没有定时器**, 只在 resize/曝光时重画 ⇒ 切主题/切角色必须有人显式
    `update()`, 否则留着上一个角色/上一档主题的色。刷新点选在
    `MainWindow._refresh_titlebar()`: 主题(apply_theme → _refresh_theme_surfaces)与
    角色(_update_persona_ui)两条漏斗都过它, 不用在两处各写一行 —— 那正是本仓
    "只刷一半"的老病。且 main_window 必须**留住引用**, 匿名件想刷都刷不到。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(3)

    def accent_color(self) -> QColor:
        """本线基色 = 当前角色的令牌 primary —— 单出口: paintEvent 与门禁同一份口径"""
        return QColor(resolved_tokens()["primary"])

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        base = self.accent_color()
        for y, a_end, a_mid, s0, s1 in DIVIDER_LINES:
            g = QLinearGradient(0, 0, w, 0)
            g.setColorAt(0.0, QColor(0, 0, 0, 0))
            g.setColorAt(s0, _tint(base, a_end))
            g.setColorAt(0.5, _tint(base, a_mid))
            g.setColorAt(s1, _tint(base, a_end))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(QPen(QBrush(g), 1.0))
            p.drawLine(0, y, w, y)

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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        cx, cy = self.width() / 2, self.height() / 2
        r = 5.0 if self._status != "game" else 6.0

        color = QColor(self.COLORS.get(self._status, self.COLORS["ready"]))

        if self._status == "loading":
            opacity = 0.4 + 0.6 * self._pulse_value
            c = QColor(color)
            c.setAlphaF(opacity)
            painter.setPen(Qt.PenStyle.NoPen)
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
            painter.setPen(Qt.PenStyle.NoPen)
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
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(gradient))
                painter.drawEllipse(int(cx - r - 3), int(cy - r - 3), int((r + 3) * 2), int((r + 3) * 2))

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(int(cx - r), int(cy - r), int(r * 2), int(r * 2))

        if self._hover:
            painter.setPen(QPen(color.lighter(150), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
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
    """发光按钮 — 角色色描边/墨(由祖先契约给) + hover 光晕(自绘, 每帧读令牌)

    **不写任何内联样式表**: 认领 objectName 后, 底/描边/墨/圆角/内边距全部由
    glass_qss 的 #GlassStopBtn 给。这是硬要求 —— 控件自己挂一份样式表就是就近
    级联里更近的那一层: 它**声明了的**属性(如 color/border)会以更高优先级压过
    契约(Qt 5.15.2 实测: 近处的类型选择器都压得过远处的 ID 选择器), 契约那一支
    就成了摆设; 没声明的属性仍从契约来 ⇒ 危险判据是"声明了契约也声明的属性",
    而不是"挂了样式表就整棵子树断供"(那个说法不准, 见
    tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_cascade_not_truncation)。
    不外挂 color 能力: 全仓唯一消费者(聊天区 STOP 键)要的就是"跟着当前角色走",
    留一个零调用者的分支等于造不可观测代码(P3C-7d 删)。
    """
    def __init__(self, text="", parent=None, bold=False):
        super().__init__(text, parent)
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # 字号: 旧代码是 _try_mono_font(10) —— 第二个参数是 **pt**, 本机 120 DPI
        # 下按 120/72 换算 ≈16.7px; 设计意图是 10px。P3C-7 换到 px 出口,
        # **P6 补齐登记** —— 光换尺子不够: px_mono_font 在构造那一刻就把像素值
        # 烘死了, 本件又不是消息那种"重渲一次就归位"的东西(它是常驻控件),
        # 于是字号设置永远到不了它(实测 base 13/19/24 下都是 10px)。
        #
        # **bold 是形参不是常量**(2026-09-15): 契约 #GlassStopBtn 原先自己写
        # `font-weight: 600`, 而本件登记时没带 bold ⇒ 同一个 QFont 两个写入者。
        # **实测**(2026-09-15): 那条 QSS 是**赢家** —— refresh 重发登记字体之后
        # 读回仍是 75, 显式 setFont 也压不过它声明的属性 ⇒ 旧形态的坏处是
        # 结构性的(登记值形同虚设), 不是"拨一次字号就把 600 抹掉"(没复现)。
        # 字重现在统一从这里进登记(契约那行已删), 观感 **零变化** ——
        # Qt5 里 QSS 的 600 与 bold 都是 75, 700 才是 87。
        # 做成形参而不是写死 True: 契约当年是按**选择器**给的字重, 本类将来若多出
        # 一个不该加粗的实例, 写死的话它只能靠改类来脱身 —— 那是把"用途"烤进"类型"。
        apply_px_font(self, 10, "mono", bold=bold)
        self.setFixedHeight(30)
        self.setMinimumWidth(60)

    def glow_color(self) -> QColor:
        """hover 光晕的色 —— 直接读**契约送进来的**墨色(控件的 ButtonText)

        契约把 #GlassStopBtn 的 color 写进控件调色板, 所以光晕与描边同源、不可能
        漂移; 自己再推一遍令牌就是第二个来源(门禁里也正是读这个角色来断墨色的)。
        没有契约祖先时这里是调色板默认值 —— 与模块 docstring 的约定一致: 本件
        **需要认领契约**, 无契约时无样式。
        """
        return self.palette().color(QPalette.ColorRole.ButtonText)

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        """按钮本体由契约画, 这里只补 hover 光晕

        **try/finally 收尾(P3C-7d)**: 与 WaveformWidget/NeonRing/BackgroundGrid 同款
        —— 帧内异常若不收尾, 未结束的 QPainter 会被 traceback 帧链拴住、活过控件
        销毁, GC 时打到已销毁的 paint device → 访问违例(实测 exit=139 无 summary)。
        审查点名的三处之外, 这是本任务碰过的第四处(同一缺陷类), 一并收口。
        """
        super().paintEvent(event)
        if not self._hover:
            return
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            glow = self.glow_color()         # 与描边同源(契约 → 调色板)
            glow.setAlpha(20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawRoundedRect(QRectF(-2, -2, self.width() + 4, self.height() + 4), 8, 8)
        finally:
            p.end()


# ============================================================
#  等宽代码标签
# ============================================================

class PixelLabel(QLabel):
    """等宽代码标签 — 代码字体; 字号走 px 出口(Task 2), 色由祖先契约给

    **不写任何内联样式表**: 认领 objectName 后墨色从契约来(见 glass_qss 的
    #GlassCallStatus / #GlassThinkingLabel), 切角色/切主题跟着走。理由与
    PixelButton 同(就近级联覆盖 + 声明面不缩水), 且不外挂 color 能力 —— 全仓
    唯一两处消费者都是认领契约的, 留零调用者分支就是不可观测代码(P3C-7d 删)。
    """
    def __init__(self, text="", size=12, parent=None, bold=False):
        super().__init__(text, parent)
        # 字号: 旧代码是 _try_mono_font(size) —— 第二个参数是 **pt**, 本机 120 DPI
        # 下按 120/72 换算(11pt ≈ 18.3px), 与 QSS 的 px 同屏并排就是一大一小。
        # 设计值保持原样(10/11 不在令牌三档 body/sub/hint 里, 硬套会顺手改观感 ——
        # 同径向菜单 16 档的裁定), 只换单位 ⇒ Task 2 的 px 出口。
        # **P6 补齐登记**(理由同 PixelButton): 登记的 design 是**传进来的 size**,
        # 所以两处调用点(#GlassCallStatus=10 / #GlassThinkingLabel=11)各按各的走。
        #
        # **bold 同 PixelButton 是形参**(2026-09-15): 契约
        # `#GlassCallStatus, #GlassThinkingLabel` 原先自己写 `font-weight: 600`,
        # 本件登记时没带 bold ⇒ 同一个 QFont 两个写入者(实测: 那条 QSS 本来是
        # 赢家, 登记值形同虚设 —— 不是"拨一次字号就被抹掉", 那个后果没复现)。
        # 契约那行已删, 字重改从这里进登记, 观感零变化(600 = 75 = bold)。
        apply_px_font(self, size, "mono", bold=bold)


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
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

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
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedHeight(22)
        # "mono_legacy" 不是笔误 —— 本件原走 `_try_mono_font`, 候选表比 MONO_FAMILIES
        # 少一个 "Cascadia Code" 且**从不缩放**。那个 ⚠️ 明写着别合并两端; P6 保留
        # 候选表差异, 只把"从不缩放"(⇒ 任何字号设置都到不了它)这条病修掉。
        # 字重走登记(F3 2026-09-16): 自带表里那句 `QLabel { … font-weight: 600 }`
        # 是同一个 QFont 的**第二个**写入者, 且 QSS 赢 ⇒ 登记形同虚设(F3 之前
        # 本门禁看不见"自带表 + 裸类型选择器"这一形态)。600(=75)与 bold(=75)同值。
        apply_px_font(self, 9, "mono_legacy", bold=True)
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
            }}
        """)

    def set_color(self, color: str):
        self._color = color
        self._update_style()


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
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        glow_alpha = int(15 + 30 * (math.sin(self._phase) + 1) / 2)

        # 外发光层
        for i in range(4):
            c = QColor(t.neon_cyan)
            c.setAlpha(max(0, glow_alpha - i * 8))
            pen = QPen(c, 1)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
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
        """绘制跟踪环 + 旋转弧

        **try/finally 收尾(P3C-7d)**: 帧内任何异常都会让 `p.end()` 不被执行, 而
        未收尾的 QPainter 会被 traceback 的帧链拴住、活过控件销毁, 之后某次 GC
        打到已销毁的 paint device 上 → **访问违例**(实测 exit=139, 无 summary)。
        形态与注释照 radial_menu.py 的 paintEvent(P3C-3e 的现场)。
        """
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            tok = resolved_tokens()

            cx, cy = self.width() // 2, self.height() // 2
            r = min(cx, cy) - 4

            # 跟踪环
            bg_pen = QPen(self.track_color(), 2)
            p.setPen(bg_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(cx - r, cy - r, r * 2, r * 2)

            # 旋转弧: 角色专属色的强调渐变(令牌 emphasis_stops, 已按模式折叠)
            arc0, arc1 = tok["emphasis_stops"]
            grad = QLinearGradient(cx - r, cy, cx + r, cy)
            grad.setColorAt(0.0, QColor(arc0))
            grad.setColorAt(1.0, QColor(arc1))
            arc_pen = QPen(QBrush(grad), 3)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            p.drawArc(cx - r, cy - r, r * 2, r * 2, self._angle * 16, 120 * 16)
        finally:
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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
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
