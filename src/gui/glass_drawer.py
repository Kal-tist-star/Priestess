"""覆盖式抽屉 —— 从图标栏右侧滑出, 覆盖而非挤压聊天区(spec §4.1)

收敛前: persona / data / history 三个面板各自复制了一份"设几何 + b'pos'
QPropertyAnimation", 宽度各写各的(330/420/340), titlebar 高度也各写各的
(45/46/45) 且都没算角色头部的 78px —— 滑出后会盖住角色头部; 终点又是 x=0,
会压住 46px 图标栏。

本模块只负责"移动与开合", 不关心内容控件内部实现: 传进来的 content 原样使用。
几何计算抽成模块级纯函数, 可无 QApplication 测试。
"""
from typing import NamedTuple

from PyQt5.QtCore import QEasingCurve, QObject, QPoint, QPropertyAnimation
from PyQt5.QtWidgets import QWidget

from .layout_breakpoints import RAIL_WIDTH   # 单一来源, 不要再写死 46

HEADER_TITLEBAR_H = 42     # QWidget#titleBar 固定高(main_window.py:243)
PERSONA_HEADER_H = 78      # QWidget#personaHeader 固定高(main_window.py:459)

SLIDE_IN_MS = 250          # spec §3.5: 位置滑入 ≤250ms
SLIDE_OUT_MS = 200


class DrawerGeom(NamedTuple):
    """纯数据(不含 QPoint), 所以本模块的几何部分可无 Qt 测试"""
    width: int
    height: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int


def drawer_top() -> int:
    """抽屉顶边: 标题栏 + 角色头部之下"""
    return HEADER_TITLEBAR_H + PERSONA_HEADER_H


def drawer_geometry(parent_w, parent_h, width) -> DrawerGeom:
    """算出抽屉的尺寸与起止位置。

    起点在图标栏左侧(完全移出可视区), 终点贴图标栏右缘 —— 这样滑出后
    既不压住图标栏, 也不盖住标题栏与角色头部。
    """
    top = drawer_top()
    w = int(width)
    h = max(int(parent_h) - top, 0)      # 窗口过矮时钳到 0, 负高度会画出错乱矩形
    return DrawerGeom(w, h, RAIL_WIDTH - w, top, RAIL_WIDTH, top)


class _Backdrop(QWidget):
    """点一下即关闭的透明遮罩; 位于抽屉之下。

    **不覆盖图标栏**(从 RAIL_WIDTH 起): 否则抽屉开着时点图标栏会被遮罩吃掉,
    用户得点两次才能从"历史"切到"设置" —— 而 _on_nav_settings 本身写的
    "先收其他面板再开自己"正是为了支持一次点击直达。顺带也让图标栏区域的
    窗口拖拽不被吞掉。
    """

    def __init__(self, drawer, host):
        super().__init__(host)
        self._drawer = drawer
        self._host = host
        self.setObjectName("GlassDrawerBackdrop")
        self.hide()

    def sync_to_host(self):
        """铺满 host, 但让开图标栏那一条"""
        self.setGeometry(RAIL_WIDTH, 0,
                         max(self._host.width() - RAIL_WIDTH, 0),
                         self._host.height())

    def mousePressEvent(self, event):
        self._drawer.close()
        event.accept()


class GlassDrawer(QObject):
    """把一个已有的内容控件变成覆盖式抽屉(不改内容控件实现)"""

    def __init__(self, host: QWidget, content: QWidget, width: int, parent=None):
        super().__init__(parent or host)
        self._host = host
        self._content = content
        self._width = int(width)
        self._anim = None
        self._open = False
        self.backdrop = _Backdrop(self, host)

    # ── 状态 ──────────────────────────────────────────
    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def content(self) -> QWidget:
        return self._content

    # ── 开合 ──────────────────────────────────────────
    def open(self, animate: bool = True):
        """滑出抽屉。

        animate=False 直接落到终点位置 —— 测试与离屏预览都用它:
        动画要事件循环驱动, 而 `grab()` 前没有事件循环, 否则抽屉停在起点,
        截图里什么都看不到。
        """
        g = drawer_geometry(self._host.width(), self._host.height(), self._width)
        self.backdrop.sync_to_host()
        self.backdrop.show()
        self.backdrop.raise_()
        self._content.setGeometry(g.start_x, g.start_y, g.width, g.height)
        self._content.show()
        self._content.raise_()
        if animate:
            # 必须留住返回值: 动画无 C++ 父对象, 最后一个 Python 引用一掉就被
            # GC 连 C++ 对象一起销毁, 滑入会"纹丝不动"(既有面板都靠 _xxx_anim
            # 保引用)。close() 同样存了 self._anim。
            self._anim = self._animate(g.start_x, g.end_x, g.start_y, SLIDE_IN_MS,
                                       QEasingCurve.OutCubic)
        else:
            self._content.move(g.end_x, g.end_y)
        self._open = True

    def close(self):
        if not self._open:
            return
        g = drawer_geometry(self._host.width(), self._host.height(), self._width)
        self._open = False
        self._anim = self._animate(g.end_x, g.start_x, g.start_y, SLIDE_OUT_MS,
                                   QEasingCurve.InCubic, on_done=self._finish_close)

    def close_now(self):
        """立即收起(无动画) —— 切主题/销毁前的强制复位"""
        self._open = False
        self._anim = None
        self.backdrop.hide()
        self._content.hide()

    def relayout(self):
        """窗口尺寸变化后重新摆位; 收起状态下只更新尺寸不显示"""
        g = drawer_geometry(self._host.width(), self._host.height(), self._width)
        self.backdrop.sync_to_host()
        x = g.end_x if self._open else g.start_x
        self._content.setGeometry(x, g.start_y, g.width, g.height)

    # ── 内部 ──────────────────────────────────────────
    def _finish_close(self):
        self.backdrop.hide()
        self._content.hide()

    def _animate(self, x0, x1, y, ms, curve, on_done=None):
        anim = QPropertyAnimation(self._content, b"pos")
        anim.setDuration(ms)
        anim.setStartValue(QPoint(x0, y))
        anim.setEndValue(QPoint(x1, y))
        anim.setEasingCurve(curve)
        if on_done is not None:
            anim.finished.connect(on_done)
        anim.start()
        return anim
