"""现代线性图标 —— QPainter 手绘，替代 emoji 图标

设计口径（2026-11-01 重做，用户：「图标 logo 看起来太老旧」）：
  · 统一 1.5px 描边、圆头圆角 —— 20px 原生尺寸下才不会糊成一团黑边
    (旧版 2.0px 描边在 20px 图标上占 10%，观感笨重)。
  · active 态 = 角色主色描边 + 14% 主色填充。旧版填 `darker(300)`，
    在深底上和描边几乎同色，"选中"根本看不出来。
  · 每个图标只留一个视觉重心，允许留白；形状取"功能本身"，不取通用符号
    （星图 = 三点连线，不是星星；设置 = 滑杆，不是齿轮）。

viewBox 24×24（`_make_icon` 按 size 缩放），所有坐标按 r 的比例算，
20px（图标栏）与 18px（历史抽屉）下都成立。
"""

import math

from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import (QPainter, QPen, QColor, QBrush, QPainterPath, QPixmap,
                         QIcon)
from PyQt6.QtWidgets import QWidget
from .styles import resolved_tokens
from .dpi import current_dpr as _current_dpr      # 单一出口, 见 dpi.py 的说明


STROKE = 1.8


def _make_icon(paint_fn, size=24, dpr=None) -> QIcon:
    """将绘制函数转为 QIcon（按当前 DPR 渲染, 高 DPI 下不发虚）

    dpr 可以显式传: 图标一旦生成就绑定了像素密度, 窗口拖到另一块缩放不同
    的屏幕上时应当重画(IconProvider 的缓存键含 dpr, 见 `_get`)。
    """
    if dpr is None:
        dpr = _current_dpr()
    px_size = max(1, int(round(size * dpr)))
    pix = QPixmap(px_size, px_size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if dpr != 1.0:
        p.scale(dpr, dpr)          # 逻辑坐标仍是 0..size, 物理像素按 dpr 铺开
    paint_fn(p, QRectF(0, 0, size, size))
    p.end()
    pix.setDevicePixelRatio(dpr)
    return QIcon(pix)


def _pen(color: str, width: float = STROKE) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


IDLE_TINT = 0.28
"""非激活图标墨色里掺多少角色主色。0 = 纯灰(像系统控件), 1 = 满色(抢注意力)。"""


def _colors(active: bool):
    """(描边色, 填充色)。

    默认态不是纯灰 —— 往 text_hint 里掺 28% 角色主色。整条图标栏纯灰会看着
    像系统自带的控件；掺一点主色，切角色时整条 rail 的"气质"会跟着换
    （银狼是蓝紫、流萤是青、凯尔希是灰白）。
    active 态的填充是主色的 20% —— 足够看出选中，又不会糊住 1.8px 的线。
    """
    t = resolved_tokens()
    prim = QColor(t["primary"])
    if not active:
        base = QColor(t["text_hint"])
        k = IDLE_TINT
        return QColor(int(base.red() * (1 - k) + prim.red() * k),
                      int(base.green() * (1 - k) + prim.green() * k),
                      int(base.blue() * (1 - k) + prim.blue() * k)), None
    fill = QColor(prim)
    fill.setAlphaF(0.20)
    return prim, fill


def _scale(r: QRectF):
    """以 24 为设计基准，返回把设计坐标映射到实际矩形的换算函数。"""
    s = min(r.width(), r.height()) / 23.0
    ox, oy = r.x() + (r.width() - 24 * s) / 2, r.y() + (r.height() - 24 * s) / 2
    return lambda x, y: QPointF(ox + x * s, oy + y * s), s


def _circle(p: QPainter, pt: QPointF, rad: float, fill=None):
    if fill is not None:
        p.setBrush(QBrush(fill))
    else:
        p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(pt, rad, rad)
    p.setBrush(Qt.BrushStyle.NoBrush)


# ═══════════════════════════════════════════
#  单个图标绘制函数（默认态 / active 态同一份几何，只换色）
# ═══════════════════════════════════════════

def _draw_chat(p: QPainter, r: QRectF, active=False):
    """对话 —— 圆角气泡 + 左下尾巴，尾巴与气泡连续"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(QBrush(fill) if fill else Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    path.addRoundedRect(_box(P, 4, 5, 20, 16), 3.2 * s, 3.2 * s)
    tail = QPainterPath()
    tail.moveTo(P(8.6, 15.7))
    tail.lineTo(P(8.0, 19.6))
    tail.lineTo(P(12.8, 16.0))
    tail.closeSubpath()
    path = path.united(tail)
    p.drawPath(path)

    # 三条消息线（只在足够大时画，20px 下退化为两条）
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(P(8, 9.5), P(16, 9.5))
    p.drawLine(P(8, 12), P(13, 12))


def p2f(pt: QPointF):
    return (pt.x(), pt.y())


def _box(P, x1: float, y1: float, x2: float, y2: float) -> QRectF:
    """按设计坐标的两个对角点建 QRectF（QRectF 的后两个参数是宽高，不是 x2/y2）。"""
    a, b = P(x1, y1), P(x2, y2)
    return QRectF(a.x(), a.y(), b.x() - a.x(), b.y() - a.y())


def _draw_starmap(p: QPainter, r: QRectF, active=False):
    """星图 —— 三个节点 + 连线（图的样子，不是星星）

    旧版画的是三颗八角星：它表达"收藏"，和记忆图谱无关。
    """
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    hub = P(9.5, 9.5)
    a, b = P(18, 6.5), P(16.5, 18)
    p.drawLine(hub, a)
    p.drawLine(hub, b)

    p.setBrush(QBrush(fill) if fill else Qt.BrushStyle.NoBrush)
    p.drawEllipse(hub, 3.1 * s, 3.1 * s)
    p.setBrush(Qt.BrushStyle.NoBrush)
    _circle(p, a, 1.7 * s, fill)
    _circle(p, b, 1.5 * s, fill)


def _draw_history(p: QPainter, r: QRectF, active=False):
    """历史 —— 缺口圆 + 指针（缺口让 20px 下也能读出"钟"）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    cx = P(12, 12)
    rad = 7.6 * s
    box = QRectF(cx.x() - rad, cx.y() - rad, rad * 2, rad * 2)
    # 从 -50° 画到 300°，右上留一道缺口
    p.drawArc(box, int(-50 * 16), int(310 * 16))

    pen = _pen(c)
    pen.setWidthF(STROKE)
    p.setPen(pen)
    p.drawLine(P(12, 12), P(12, 7.4))
    p.drawLine(P(12, 12), P(15.4, 13.4))
    if fill:
        p.setBrush(QBrush(fill))
        p.drawEllipse(P(12, 12), 1.4 * s, 1.4 * s)


def _draw_memory(p: QPainter, r: QRectF, active=False):
    """记忆 —— 书签 + 内容线（一条被"夹住"的记录）

    旧版是两张错位卡片，和 QQ 待审的双气泡在 20px 下几乎分不清。
    """
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(QBrush(fill) if fill else Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    path.moveTo(P(7, 4))
    path.lineTo(P(17, 4))
    path.lineTo(P(17, 20))
    path.lineTo(P(12, 16.2))
    path.lineTo(P(7, 20))
    path.closeSubpath()
    p.drawPath(path)


def _draw_qq(p: QPainter, r: QRectF, active=False):
    """QQ 待审 —— 气泡 + 右上提醒点（"有东西等着你处理"）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(QBrush(fill) if fill else Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    path.addRoundedRect(_box(P, 3.5, 6, 18.5, 16.5), 3.0 * s, 3.0 * s)
    tail = QPainterPath()
    tail.moveTo(P(7.5, 16.2))
    tail.lineTo(P(7, 19.2))
    tail.lineTo(P(10.8, 16.4))
    p.drawPath(path.united(tail))

    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(P(7, 9.6), P(15, 9.6))
    p.drawLine(P(7, 12.2), P(12.5, 12.2))

    # 提醒点：实心，压在气泡右上角外侧
    t = resolved_tokens()
    dot = QColor(t["primary"])
    if not active:
        dot.setAlphaF(0.85)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(dot))
    p.drawEllipse(P(18.8, 5.4), 2.6 * s, 2.6 * s)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)


def _draw_settings(p: QPainter, r: QRectF, active=False):
    """设置 —— 三条滑杆（比齿轮在 20px 下清晰得多，也更现代）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    rows = [(6.5, 14.5), (12.0, 8.5), (17.5, 16.0)]   # (y, 把手 x)
    knob_fill = fill if fill else QColor(c)
    for y, hx in rows:
        p.drawLine(P(4.5, y), P(19.5, y))
        knob = P(hx, y)
        p.setPen(_pen(c))
        p.setBrush(QBrush(knob_fill) if active else QBrush(QColor(c).darker(160)))
        p.drawEllipse(knob, 2.3 * s, 2.3 * s)
        p.setBrush(Qt.BrushStyle.NoBrush)


def _draw_persona(p: QPainter, r: QRectF, active=False):
    """角色 —— 头肩（Rail 一般用头像位，这个留给别处需要"人"的场合）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    _circle(p, P(12, 8.6), 3.5 * s, fill)
    path = QPainterPath()
    path.moveTo(P(5.2, 19.5))
    path.quadTo(P(12, 13.0), P(18.8, 19.5))
    p.drawPath(path)


def _draw_data(p: QPainter, r: QRectF, active=False):
    """数据 —— 折线 + 顶点（旧版三根柱子，像"统计"；折线更像"走势"）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    pts = [P(4.5, 17), P(9, 11.5), P(13.5, 14), P(19.5, 6.5)]
    path = QPainterPath()
    path.moveTo(pts[0])
    for q in pts[1:]:
        path.lineTo(q)
    p.drawPath(path)
    for q in pts:
        _circle(p, q, 1.5 * s, fill)


def _draw_attach(p: QPainter, r: QRectF, active=False):
    """附件 —— 回形针（斜置，勾在左上）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    path.moveTo(P(14.4, 6.2))
    path.lineTo(P(8.2, 12.4))
    path.quadTo(P(6.0, 14.6), P(7.9, 16.5))
    path.quadTo(P(9.8, 18.4), P(11.9, 16.3))
    path.lineTo(P(17.6, 10.6))
    p.drawPath(path)
    path2 = QPainterPath()
    path2.moveTo(P(11.6, 9.0))
    path2.lineTo(P(8.6, 12.0))
    p.drawPath(path2)


def _draw_image(p: QPainter, r: QRectF, active=False):
    """图片 —— 圆角框 + 远山 + 一轮小太阳"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    p.drawRoundedRect(_box(P, 4.2, 5.2, 19.8, 18.8), 2.6 * s, 2.6 * s)
    ridge = QPainterPath()
    ridge.moveTo(P(5.4, 16.6))
    ridge.lineTo(P(10.0, 11.2))
    ridge.lineTo(P(13.4, 15.0))
    ridge.lineTo(P(15.9, 12.4))
    ridge.lineTo(P(18.6, 16.6))
    p.drawPath(ridge)
    _circle(p, P(15.5, 9.0), 1.5 * s, fill)


def _draw_mic(p: QPainter, r: QRectF, active=False):
    """麦克风 —— 话筒头 + 托架弧 + 支脚"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    p.drawRoundedRect(_box(P, 9.0, 3.4, 15.0, 12.4), 3.0 * s, 3.0 * s)
    arc = QPainterPath()
    arc.moveTo(P(6.4, 11.2))
    arc.quadTo(P(6.4, 17.0), P(12.0, 17.0))
    arc.quadTo(P(17.6, 17.0), P(17.6, 11.2))
    p.drawPath(arc)
    p.drawLine(P(12.0, 17.0), P(12.0, 20.0))


def _draw_phone(p: QPainter, r: QRectF, active=False):
    """通话 —— 听筒轮廓（经典斜置造型，比"电话机身"在 20px 下更清楚）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    path.moveTo(P(6.6, 4.6))
    path.lineTo(P(9.4, 7.8))
    path.lineTo(P(7.6, 10.2))
    path.quadTo(P(9.8, 14.6), P(13.8, 16.6))
    path.lineTo(P(16.2, 14.8))
    path.lineTo(P(19.4, 17.6))
    path.quadTo(P(16.6, 20.4), P(11.2, 17.6))
    path.quadTo(P(5.4, 14.2), P(3.6, 8.6))
    path.quadTo(P(3.2, 5.8), P(6.6, 4.6))
    path.closeSubpath()
    p.drawPath(path)


def _draw_paw(p: QPainter, r: QRectF, active=False):
    """桌宠 —— 一个掌垫 + 四枚趾垫"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(c))
    _circle(p, P(12.0, 15.4), 3.6 * s, QColor(c))
    for cx, cy, rad in ((6.9, 9.6, 1.9), (10.4, 7.2, 2.0),
                        (14.2, 7.2, 2.0), (17.3, 9.8, 1.9)):
        _circle(p, P(cx, cy), rad * s, QColor(c))


def _draw_dots(p: QPainter, r: QRectF, active=False):
    """更多 —— 三颗点"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(Qt.PenStyle.NoPen)
    for x in (6.6, 12.0, 17.4):
        _circle(p, P(x, 12.0), 1.7 * s, QColor(c))


def _draw_send(p: QPainter, r: QRectF, active=False):
    """发送 —— 一支向上的箭头（与输入框的"回车发出"同一语义）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    p.drawLine(P(12.0, 19.4), P(12.0, 5.4))
    head = QPainterPath()
    head.moveTo(P(6.4, 11.0))
    head.lineTo(P(12.0, 5.4))
    head.lineTo(P(17.6, 11.0))
    p.drawPath(head)


def _draw_game(p: QPainter, r: QRectF, active=False):
    """游戏模式 —— 手柄（圆角机身 + 左十字 + 右两颗键）"""
    c, fill = _colors(active)
    P, s = _scale(r)
    p.setPen(_pen(c))
    p.setBrush(Qt.BrushStyle.NoBrush)

    p.drawRoundedRect(_box(P, 3.2, 7.6, 20.8, 17.4), 4.4 * s, 4.4 * s)
    p.drawLine(P(7.4, 10.6), P(7.4, 14.4))
    p.drawLine(P(5.5, 12.5), P(9.3, 12.5))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(c))
    _circle(p, P(16.0, 11.2), 1.3 * s, QColor(c))
    _circle(p, P(18.3, 13.4), 1.3 * s, QColor(c))


def _draw_plus(p: QPainter, r: QRectF):
    """加号 —— 圆 + 十字"""
    t = resolved_tokens()
    P, s = _scale(r)
    p.setPen(_pen(t["text_hint"]))
    p.setBrush(Qt.BrushStyle.NoBrush)
    _circle(p, P(12, 12), 8.4 * s)
    p.drawLine(P(12, 7.6), P(12, 16.4))
    p.drawLine(P(7.6, 12), P(16.4, 12))


# ═══════════════════════════════════════════
#  IconProvider — 对外接口
# ═══════════════════════════════════════════

_DRAWERS = {
    "chat": _draw_chat,
    "starmap": _draw_starmap,
    "history": _draw_history,
    "persona": _draw_persona,
    "data": _draw_data,
    "memory": _draw_memory,
    "qq": _draw_qq,
    "settings": _draw_settings,
    "attach": _draw_attach,
    "image": _draw_image,
    "mic": _draw_mic,
    "phone": _draw_phone,
    "paw": _draw_paw,
    "dots": _draw_dots,
    "send": _draw_send,
    "game": _draw_game,
    "plus": _draw_plus,
}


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
        # 缓存键含 dpr: 窗口挪到缩放不同的屏幕上时, 旧密度的位图会发虚,
        # 靠 dpr 变化触发重画(main_window 的 refresh_theme 只清缓存不重算键)。
        dpr = _current_dpr()
        cache_key = f"{key}_{active}_{self._size}_{dpr:g}"
        if cache_key not in self._cache:
            if key == "plus":
                fn = _draw_plus
                self._cache[cache_key] = _make_icon(fn, self._size, dpr)
            else:
                drawer = _DRAWERS[key]
                self._cache[cache_key] = _make_icon(
                    lambda p, r, d=drawer, a=active: d(p, r, active=a),
                    self._size, dpr)
        return self._cache[cache_key]

    def chat(self, active=False):       return self._get("chat", active)
    def starmap(self, active=False):    return self._get("starmap", active)
    def history(self, active=False):    return self._get("history", active)
    def persona(self, active=False):    return self._get("persona", active)
    def data(self, active=False):       return self._get("data", active)
    def memory(self, active=False):     return self._get("memory", active)
    def qq(self, active=False):         return self._get("qq", active)
    def settings(self, active=False):   return self._get("settings", active)
    def plus(self):                     return self._get("plus")
    def attach(self, active=False):     return self._get("attach", active)
    def image(self, active=False):      return self._get("image", active)
    def mic(self, active=False):        return self._get("mic", active)
    def phone(self, active=False):      return self._get("phone", active)
    def paw(self, active=False):        return self._get("paw", active)
    def dots(self, active=False):       return self._get("dots", active)
    def send(self, active=False):       return self._get("send", active)
    def game(self, active=False):       return self._get("game", active)

    def clear(self):
        """主题/角色切了要整批重画（色值写在绘制时，不在缓存键里）。"""
        self._cache.clear()


# ═══════════════════════════════════════════
#  品牌标记 —— 标题栏左上角那颗
# ═══════════════════════════════════════════

class BrandMark(QWidget):
    """标题栏品牌标记：一个开环 + 中心节点 + 环上一颗亮子。

    替掉原来的 `QLabel("◆")` —— 用字符当 logo 的问题是：任何字体下都是同一个
    菱形，既不表达"记忆星图"这个产品，观感也随系统字体变（换台机器就变样）。
    这里自绘，形状取自家产品：核心、轨道、一颗正在亮的记忆。

    颜色现取令牌（不烘进样式表），所以切角色/切主题后只需 `update()`。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, _event):                      # noqa: N802 (Qt 命名)
        from .styles import resolved_tokens
        t = resolved_tokens()
        base = QColor(t["primary"])
        dim = QColor(t["primary"])
        dim.setAlphaF(0.45)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        rad = min(w, h) * 0.40

        # 主环：右上留一道缺口 —— 让它是"轨道"而不是"圈"
        pen = QPen(dim, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2),
                  int(52 * 16), int(296 * 16))

        # 环上那颗亮子：正好落在缺口里，环缺的那一段被它补上
        ang = math.radians(76)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(base)
        p.drawEllipse(QPointF(cx + math.cos(ang) * rad,
                              cy - math.sin(ang) * rad), rad * 0.26, rad * 0.26)

        # 中心节点
        p.drawEllipse(QPointF(cx, cy), rad * 0.28, rad * 0.28)
        p.end()
