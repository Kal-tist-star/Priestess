"""现代线性图标 — QPainter 手绘，替代 emoji 图标

每个图标 24x24 viewBox，2px 描边，圆角端点。
风格：Material Design / Phosphor Icons 混合线形风格。
"""

import math

from PyQt5.QtWidgets import QWidget
from PyQt5.QtCore import Qt, QRectF, QPointF
from PyQt5.QtGui import (
    QPainter, QPen, QColor, QPainterPath, QBrush, QFont, QPixmap, QIcon
)
from .styles import resolved_tokens


def _make_icon(paint_fn, size=24) -> QIcon:
    """将绘制函数转为 QIcon（多分辨率）"""
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    paint_fn(p, QRectF(0, 0, size, size))
    p.end()
    return QIcon(pix)


# ═══════════════════════════════════════════
#  单个图标绘制函数
# ═══════════════════════════════════════════

def _paint_chat(p: QPainter, r: QRectF):
    """聊天气泡 — 圆角矩形 + 左下小三角"""
    t = resolved_tokens()
    pen = QPen(QColor(t["text_hint"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    m = 3.0
    body = QRectF(r.x() + m, r.y() + m, r.width() - 2 * m, r.height() - 2 * m - 3)
    p.drawRoundedRect(body, 5, 5)

    # 左下小三角
    tri = QPainterPath()
    bx = body.x() + 6
    by = body.bottom()
    tri.moveTo(bx, by)
    tri.lineTo(bx + 4, by + 4)
    tri.lineTo(bx + 8, by)
    tri.closeSubpath()
    p.setBrush(Qt.NoBrush)
    p.drawPath(tri)


def _paint_chat_active(p: QPainter, r: QRectF):
    """聊天气泡 — 实心"""
    t = resolved_tokens()
    pen = QPen(QColor(t["primary"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QColor(t["primary"]).darker(300))

    m = 3.0
    body = QRectF(r.x() + m, r.y() + m, r.width() - 2 * m, r.height() - 2 * m - 3)
    p.drawRoundedRect(body, 5, 5)

    tri = QPainterPath()
    bx = body.x() + 6
    by = body.bottom()
    tri.moveTo(bx, by)
    tri.lineTo(bx + 4, by + 4)
    tri.lineTo(bx + 8, by)
    tri.closeSubpath()
    p.setBrush(Qt.NoBrush)
    p.drawPath(tri)


def _paint_history(p: QPainter, r: QRectF):
    """时钟 — 圆形 + 时针分针"""
    t = resolved_tokens()
    pen = QPen(QColor(t["text_hint"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    cx, cy = r.center().x(), r.center().y()
    radius = min(r.width(), r.height()) / 2 - 3
    p.drawEllipse(QPointF(cx, cy), radius, radius)

    # 时针
    p.drawLine(QPointF(cx, cy), QPointF(cx, cy - radius * 0.45))
    # 分针
    p.drawLine(QPointF(cx, cy), QPointF(cx + radius * 0.35, cy))


def _paint_history_active(p: QPainter, r: QRectF):
    """时钟 — 实心"""
    t = resolved_tokens()
    pen = QPen(QColor(t["primary"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)

    cx, cy = r.center().x(), r.center().y()
    radius = min(r.width(), r.height()) / 2 - 3
    p.setBrush(QColor(t["primary"]).darker(300))
    p.drawEllipse(QPointF(cx, cy), radius, radius)
    p.setBrush(Qt.NoBrush)

    p.drawLine(QPointF(cx, cy), QPointF(cx, cy - radius * 0.45))
    p.drawLine(QPointF(cx, cy), QPointF(cx + radius * 0.35, cy))


def _paint_persona(p: QPainter, r: QRectF):
    """用户 — 圆形头 + 弧形身体"""
    t = resolved_tokens()
    pen = QPen(QColor(t["text_hint"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    cx = r.center().x()
    head_r = min(r.width(), r.height()) / 5
    head_y = r.y() + head_r + 3
    p.drawEllipse(QPointF(cx, head_y), head_r, head_r)

    # 身体弧线
    body_top = head_y + head_r + 2
    body_bottom = r.bottom() - 2
    path = QPainterPath()
    path.moveTo(r.x() + 4, body_bottom)
    path.quadTo(QPointF(cx, body_top - 2), QPointF(r.right() - 4, body_bottom))
    p.drawPath(path)


def _paint_persona_active(p: QPainter, r: QRectF):
    """用户 — 实心"""
    t = resolved_tokens()
    pen = QPen(QColor(t["primary"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    cx = r.center().x()
    head_r = min(r.width(), r.height()) / 5
    head_y = r.y() + head_r + 3
    p.setBrush(QColor(t["primary"]).darker(300))
    p.drawEllipse(QPointF(cx, head_y), head_r, head_r)
    p.setBrush(Qt.NoBrush)

    body_top = head_y + head_r + 2
    body_bottom = r.bottom() - 2
    path = QPainterPath()
    path.moveTo(r.x() + 4, body_bottom)
    path.quadTo(QPointF(cx, body_top - 2), QPointF(r.right() - 4, body_bottom))
    p.drawPath(path)


def _paint_data(p: QPainter, r: QRectF):
    """柱状图 — 三根不同高度的柱"""
    t = resolved_tokens()
    pen = QPen(QColor(t["text_hint"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    bw = (r.width() - 10) / 3
    bottom = r.bottom() - 2
    heights = [0.4, 0.75, 0.55]
    for i, h_ratio in enumerate(heights):
        bx = r.x() + 4 + i * (bw + 1)
        bh = (r.height() - 6) * h_ratio
        p.drawRoundedRect(QRectF(bx, bottom - bh, bw - 1, bh), 2, 2)


def _paint_data_active(p: QPainter, r: QRectF):
    """柱状图 — 实心"""
    t = resolved_tokens()
    pen = QPen(QColor(t["primary"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)

    bw = (r.width() - 10) / 3
    bottom = r.bottom() - 2
    heights = [0.4, 0.75, 0.55]
    for i, h_ratio in enumerate(heights):
        bx = r.x() + 4 + i * (bw + 1)
        bh = (r.height() - 6) * h_ratio
        p.setBrush(QColor(t["primary"]).darker(300))
        p.drawRoundedRect(QRectF(bx, bottom - bh, bw - 1, bh), 2, 2)
        p.setBrush(Qt.NoBrush)


def _paint_memory(p: QPainter, r: QRectF):
    """层叠卡片 — 两张错位的卡片(记忆条目), 前层带一条内容线

    取色走令牌层(新代码不许再从旧 Theme 取色): 默认态 = text_hint。
    尺寸按 r 的比例算, 20px(图标栏)与 24px 下都留得住 2px 描边的余量。
    """
    t = resolved_tokens()
    pen = QPen(QColor(t["text_hint"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = min(r.width(), r.height())
    m = s * 0.16          # 外边距
    off = s * 0.16        # 后层卡片朝右上错开的量
    card_w = r.width() - 2 * m - off
    card_h = r.height() - 2 * m - off
    radius = s * 0.12

    # 后层卡片(被前层压住左下角)
    p.drawRoundedRect(QRectF(r.x() + m + off, r.y() + m, card_w, card_h), radius, radius)
    # 前层卡片
    p.drawRoundedRect(QRectF(r.x() + m, r.y() + m + off, card_w, card_h), radius, radius)
    # 前层内容线 —— 落在后层下缘之下, 不与后层轮廓交叉
    ly = r.y() + m + off + card_h * 0.82
    p.drawLine(QPointF(r.x() + m + card_w * 0.18, ly),
               QPointF(r.x() + m + card_w * 0.82, ly))


def _paint_memory_active(p: QPainter, r: QRectF):
    """层叠卡片 — 主色描边(active 口径: 主色, 与其它 active 图标一致)"""
    t = resolved_tokens()
    pen = QPen(QColor(t["primary"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = min(r.width(), r.height())
    m = s * 0.16
    off = s * 0.16
    card_w = r.width() - 2 * m - off
    card_h = r.height() - 2 * m - off
    radius = s * 0.12

    p.drawRoundedRect(QRectF(r.x() + m + off, r.y() + m, card_w, card_h), radius, radius)
    p.drawRoundedRect(QRectF(r.x() + m, r.y() + m + off, card_w, card_h), radius, radius)
    ly = r.y() + m + off + card_h * 0.82
    p.drawLine(QPointF(r.x() + m + card_w * 0.18, ly),
               QPointF(r.x() + m + card_w * 0.82, ly))


def _paint_settings(p: QPainter, r: QRectF):
    """齿轮 — 圆形 + 四根辐条"""
    t = resolved_tokens()
    pen = QPen(QColor(t["text_hint"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    cx, cy = r.center().x(), r.center().y()
    inner_r = min(r.width(), r.height()) / 4 - 1
    outer_r = inner_r + 3

    p.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

    # 四根辐条
    for angle in [0, 90, 180, 270]:
        rad = math.radians(angle)
        x1 = cx + (inner_r - 1) * math.cos(rad)
        y1 = cy + (inner_r - 1) * math.sin(rad)
        x2 = cx + outer_r * math.cos(rad)
        y2 = cy + outer_r * math.sin(rad)
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _paint_settings_active(p: QPainter, r: QRectF):
    """齿轮 — 实心"""
    t = resolved_tokens()
    pen = QPen(QColor(t["primary"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)

    cx, cy = r.center().x(), r.center().y()
    inner_r = min(r.width(), r.height()) / 4 - 1
    outer_r = inner_r + 3

    p.setBrush(QColor(t["primary"]).darker(300))
    p.drawEllipse(QPointF(cx, cy), inner_r, inner_r)
    p.setBrush(Qt.NoBrush)

    for angle in [0, 90, 180, 270]:
        rad = math.radians(angle)
        x1 = cx + (inner_r - 1) * math.cos(rad)
        y1 = cy + (inner_r - 1) * math.sin(rad)
        x2 = cx + outer_r * math.cos(rad)
        y2 = cy + outer_r * math.sin(rad)
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _paint_plus(p: QPainter, r: QRectF):
    """加号 — 十字在圆内"""
    t = resolved_tokens()
    pen = QPen(QColor(t["text_hint"]), 2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    cx, cy = r.center().x(), r.center().y()
    radius = min(r.width(), r.height()) / 2 - 3
    p.drawEllipse(QPointF(cx, cy), radius, radius)

    arm = radius * 0.5
    p.drawLine(QPointF(cx - arm, cy), QPointF(cx + arm, cy))
    p.drawLine(QPointF(cx, cy - arm), QPointF(cx, cy + arm))


# ═══════════════════════════════════════════
#  IconProvider — 对外接口
# ═══════════════════════════════════════════

class IconProvider:
    """现代线性图标提供器

    用法:
        icons = IconProvider()
        btn.setIcon(icons.chat())          # 默认态
        btn.setIcon(icons.chat(active=True))  # 选中态
    """

    _instance = None

    def __init__(self, size=24):
        self._size = size
        self._cache = {}

    @classmethod
    def instance(cls, size=24):
        if cls._instance is None or cls._instance._size != size:
            cls._instance = cls(size)
        return cls._instance

    def _get(self, key, active=False):
        cache_key = f"{key}_{active}_{self._size}"
        if cache_key not in self._cache:
            paint_map = {
                "chat": (_paint_chat, _paint_chat_active),
                "history": (_paint_history, _paint_history_active),
                "persona": (_paint_persona, _paint_persona_active),
                "data": (_paint_data, _paint_data_active),
                "memory": (_paint_memory, _paint_memory_active),
                "settings": (_paint_settings, _paint_settings_active),
            }
            if key == "plus":
                fn = _paint_plus
            else:
                fn = paint_map[key][1] if active else paint_map[key][0]
            self._cache[cache_key] = _make_icon(fn, self._size)
        return self._cache[cache_key]

    def chat(self, active=False):       return self._get("chat", active)
    def history(self, active=False):    return self._get("history", active)
    def persona(self, active=False):    return self._get("persona", active)
    def data(self, active=False):       return self._get("data", active)
    def memory(self, active=False):     return self._get("memory", active)
    def settings(self, active=False):   return self._get("settings", active)
    def plus(self):                     return self._get("plus")


# ═══════════════════════════════════════════
#  IconWidget — 可直接放入布局的图标组件
# ═══════════════════════════════════════════

class IconWidget(QWidget):
    """单个图标控件，支持 hover/active 状态切换"""

    def __init__(self, icon_key, size=24, parent=None):
        super().__init__(parent)
        self._key = icon_key
        self._active = False
        self._hover = False
        self.setFixedSize(size + 8, size + 8)
        self.setMouseTracking(True)

    def set_active(self, active: bool):
        self._active = active
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(4, 4, self.width() - 8, self.height() - 8)

        paint_map = {
            "chat": (_paint_chat, _paint_chat_active),
            "history": (_paint_history, _paint_history_active),
            "persona": (_paint_persona, _paint_persona_active),
            "data": (_paint_data, _paint_data_active),
            "memory": (_paint_memory, _paint_memory_active),
            "settings": (_paint_settings, _paint_settings_active),
            "plus": (_paint_plus, _paint_plus),
        }
        fn = paint_map[self._key][1] if self._active else paint_map[self._key][0]

        if self._hover and not self._active:
            t = resolved_tokens()
            pen = QPen(QColor(t["text_secondary"]), 2)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
        else:
            pen = None  # 用各自函数内部的 pen

        if pen:
            # 临时覆盖颜色——简单做法：先画透明，再画颜色
            # 这里直接传参让绘制函数处理
            pass

        fn(p, r)
        p.end()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()
