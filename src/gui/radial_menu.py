"""径向工具菜单 — 参考 N.E.K.O. 的圆形弹出菜单

圆形排列的工具按钮，从中心展开/收起，带旋转动画。

用法:
    from .radial_menu import RadialMenu
    menu = RadialMenu(parent)
    menu.popup(QPoint(x, y))
"""

import math
from PyQt5.QtWidgets import QWidget, QPushButton, QGraphicsOpacityEffect
from PyQt5.QtCore import (
    Qt, QPoint, QTimer, QPropertyAnimation, QEasingCurve,
    QParallelAnimationGroup, pyqtProperty,
)
from PyQt5.QtGui import (
    QPainter, QColor, QPen, QBrush, QPainterPath, QRadialGradient,
)
from .styles import resolved_tokens, px_mono_font, color_alpha


def item_qss(tok: dict) -> str:
    """菜单项样式表 —— 从令牌出, 单出口(P3C-3c)

    取色一律走令牌: 旧代码取旧主题的 neon_cyan(与角色无关的霓虹青, 切角色纹丝
    不动 —— 正是本任务的靶子)与 bg_card(深色档是 rgba 白纱, color_alpha 里的
    QColor 解析不了 rgba(), 会静默画成黑色)。圆盘底用 overlay_bg: 它是令牌层
    指定的"浮层底"(抽屉/浮层同款口径), 且两种模式都是 #RRGGBB —— 半透明圆盘
    叠在聊天区之上, 得盖得住下层文字。

    **必须是函数、不能只写在 __init__ 里**: 菜单对象被 chat_view 缓存(只在首次
    点 ⋯ 时构造), 项的内联样式表一旦烘死就再也不会跟着切角色/切主题走 ——
    实测过"开过一次菜单(银狼)再切流萤, 盘底 paintEvent 已是青色、各个项还是
    银狼紫"。构造与重刷共用本函数, 才有单一真相。

    项数由调用方 add_item 决定, 本模块不假定个数(P3C-4 起 chat_view 的 ⋯ 溢出
    菜单只装 2 项: 搜索消息 / 微信连接 —— 语音/通话/游戏已搬成行内键)。
    """
    return f"""
        QPushButton {{
            background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
                fx:0.5, fy:0.5,
                stop:0 {color_alpha(tok["primary"], 20)},
                stop:1 {color_alpha(tok["overlay_bg"], 95)});
            color: {tok["primary"]};
            border: 1.5px solid {color_alpha(tok["primary"], 30)};
            border-radius: 24px;   /* 48px 按钮之半 = 正圆 */
            font-weight: bold;
        }}
        QPushButton:hover {{
            background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
                fx:0.5, fy:0.5,
                stop:0 {color_alpha(tok["primary"], 40)},
                stop:1 {color_alpha(tok["overlay_bg"], 90)});
            border-color: {tok["primary"]};
        }}
    """


class RadialMenuItem(QPushButton):
    """径向菜单项"""

    def __init__(self, icon: str, label: str, parent=None):
        super().__init__(icon, parent)
        self._label = label
        self.setFixedSize(48, 48)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(label)
        # 字号走 px 口径(P3C-3): 旧代码是 mono_font(16) —— 它的第二个参数是 **pt**,
        # 本机 120 DPI 下按 120/72 换算, 菜单项字形比正文还大。设计值 16 保持不动
        # (只换单位不换观感, 同 P3C-2b 裁定); 档位表 body/sub/hint 里没有 16 档,
        # 硬套会顺手改掉观感。
        self.setFont(px_mono_font(16))
        self.refresh_theme()

    def refresh_theme(self):
        """按**当前**令牌重出样式 —— 由 RadialMenu.popup() 每次打开时调用"""
        self.setStyleSheet(item_qss(resolved_tokens()))


class RadialMenu(QWidget):
    """径向工具菜单 — 圆形弹出菜单"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(300, 300)

        self._items = []
        self._anim_group = None
        self._expanded = False

    def add_item(self, icon: str, label: str, callback):
        """添加菜单项"""
        item = RadialMenuItem(icon, label, self)
        item.clicked.connect(callback)
        item.clicked.connect(self.hide)
        item.hide()
        self._items.append(item)

    def popup(self, center: QPoint):
        """在指定位置弹出菜单

        P3C-3c: 每次弹出都按**当前**令牌重出各个项的样式(多少个项由调用方决定,
        见 item_qss 的说明)。菜单对象被 chat_view 缓存(只建一次), 而项的内联样式
        表是按构造那一刻的角色色烘的 —— 不在这里重刷, "开过一次菜单再切角色"就会
        看到盘底(paintEvent 每次重绘取令牌)与各项两套色。选"在 popup 重刷"而不是
        "在 refresh_theme 里重建整个菜单": 菜单不是常驻面(只在弹出时可见), 开时取
        当前令牌最自然, 也不必把工具组的构造逻辑从 _show_tool_menu 搬走(那是
        Task 4 的范围)。

        **边界(已知残余)**: 只在**每次弹出时**取当前令牌 —— 菜单**开着的时候**切
        角色/切主题, 这些项不会即时跟随(盘底会跟, 因为它每帧重绘)。要做到即时
        跟随得订阅"令牌变了"的通知, 那是把第三类东西塞进 refresh_theme() 的准入线
        (那里只放没有别的重建路径的面), 本任务明确不做 —— 用户重新点一次 ⋯ 即可。
        """
        for item in self._items:
            item.refresh_theme()
        self.move(center.x() - 150, center.y() - 150)

        # 展开动画
        self.show()
        self._expand()

    def _expand(self):
        """展开菜单项"""
        if self._anim_group:
            self._anim_group.stop()

        cx, cy = 150, 150  # 中心点
        radius = 100
        count = len(self._items)
        self._anim_group = QParallelAnimationGroup()

        for i, item in enumerate(self._items):
            # 计算目标位置（圆形排列，从顶部开始顺时针）
            angle = -math.pi / 2 + (2 * math.pi * i / count)
            target_x = int(cx + radius * math.cos(angle) - 24)
            target_y = int(cy + radius * math.sin(angle) - 24)

            item.move(cx - 24, cy - 24)  # 从中心开始
            item.show()

            # 位置动画
            pos_anim = QPropertyAnimation(item, b"pos")
            pos_anim.setDuration(250 + i * 50)
            pos_anim.setStartValue(QPoint(cx - 24, cy - 24))
            pos_anim.setEndValue(QPoint(target_x, target_y))
            pos_anim.setEasingCurve(QEasingCurve.OutBack)

            self._anim_group.addAnimation(pos_anim)

        self._anim_group.start()
        self._expanded = True

    def paintEvent(self, event):
        """绘制背景

        **try/finally 收尾(P3C-3e)**: 帧内任何一个异常都会让 `p.end()` 不被执行,
        而"未收尾的 QPainter + 它的 paint device"会被 traceback 里的帧链**长期
        拴住**(测试侧保留 LogRecord 就是这条链: record.exc_info → traceback → 帧 →
        QPainter), 等控件销毁后 GC 再碰到它 → **访问违例**(实测 exit=139, 连
        summary 都打不出来)。把 end() 放进 finally, 这类异常就只留下"这一帧画到
        一半", 不再变成崩溃源 —— 未来任何在 QPainter(self) 与 end() 之间抛的异常
        都适用, 不只是下面这处历史缺陷。
        """
        if not self._expanded:
            return

        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)

            # 每次重绘都按当前令牌取值 → 切角色/切主题跟着走(与旧代码取 theme() 的
            # 时机相同, 只是换了来源)
            tok = resolved_tokens()

            # 半透明圆形背景 —— 底用 overlay_bg(浮层底令牌), 向边缘淡出到全透明
            gradient = QRadialGradient(150, 150, 140)
            gradient.setColorAt(0, QColor(color_alpha(tok["overlay_bg"], 80)))
            gradient.setColorAt(0.5, QColor(color_alpha(tok["overlay_bg"], 50)))
            gradient.setColorAt(1, QColor(0, 0, 0, 0))
            p.setBrush(QBrush(gradient))
            p.setPen(Qt.NoPen)
            p.drawEllipse(10, 10, 280, 280)

            # 中心按钮
            center_gradient = QRadialGradient(150, 150, 30)
            center_gradient.setColorAt(0, QColor(color_alpha(tok["primary"], 30)))
            center_gradient.setColorAt(1, QColor(color_alpha(tok["primary"], 10)))
            p.setBrush(QBrush(center_gradient))
            pen = QPen(QColor(color_alpha(tok["primary"], 40)))
            # setWidthF 而不是 setWidth: QPen.setWidth 是 **int** 槽, 传 1.5 会抛
            # TypeError —— 而它抛在 p.setPen(pen) **之前**, 于是 ①中心圆的描边永远
            # 画不出来(笔还是上一行的 Qt.NoPen), ②展开动画期间**每帧**刷一条未捕获
            # 异常; ③在**只有 gui 模块被 import** 的进程里(仍是 PyQt 默认钩子)它
            # 会让进程 qFatal 静默退出(实测 exit=127、无任何输出)。
            # 该行源自更早的提交(7752165), 不是 P3C-3 引入; 由
            # tests/test_chat_glass.py::test_radial_menu_paints_without_raising 钉住。
            pen.setWidthF(1.5)
            p.setPen(pen)
            p.drawEllipse(125, 125, 50, 50)
        finally:
            p.end()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        self.hide()
        super().focusOutEvent(event)
