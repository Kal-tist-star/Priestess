"""覆盖式抽屉 —— 从图标栏右侧滑出, 覆盖而非挤压聊天区(spec §4.1)

收敛前: persona / data / history 三个面板各自复制了一份"设几何 + b'pos'
QPropertyAnimation", 宽度各写各的(330/420/340), titlebar 高度也各写各的
(45/46/45) 且都没算角色头部的 78px —— 滑出后会盖住角色头部; 终点又是 x=0,
会压住 46px 图标栏。

本模块只负责"移动与开合", 不关心内容控件内部实现: 传进来的 content 原样使用。
几何计算抽成模块级纯函数, 可无 QApplication 测试。
"""
from typing import NamedTuple

from PyQt5.QtCore import QEasingCurve, QObject, QPoint, QPropertyAnimation, Qt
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


def widget_alive(obj) -> bool:
    """Qt 对象是否"真的还在" —— 挡死壳: Python 包装还在(hasattr 为真), 但 C++ 对象
    已被 deleteLater() 的 DeferredDelete 收走, 碰它一下就是
    `RuntimeError: wrapped C/C++ object of type ... has been deleted`。

    hasattr 守卫是挡不住的(P3A-4 质量审查实测): 切主题会 dispose() 掉开着的抽屉,
    之后再调 _refresh_* 时属性名都还在。调用方拿不到对象时传 None, 本函数返回 False。
    """
    from PyQt5 import sip
    return obj is not None and not sip.isdeleted(obj)


def drawer_geometry(parent_w, parent_h, width, left=None, top=None) -> DrawerGeom:
    """算出抽屉的尺寸与起止位置。

    起点在图标栏左侧(完全移出可视区), 终点贴图标栏右缘 —— 这样滑出后
    既不压住图标栏, 也不盖住标题栏与角色头部。
    宽度按图标栏右侧的可用空间收缩: 生产宽度是写死的 330/420/340, 窗口被拖得
    比抽屉还窄时不钳, 抽屉会伸出窗口右缘, 而终点恒为图标栏右缘 —— 越界部分
    永远收不回来。

    left/top 为 None 时用常量默认值(RAIL_WIDTH / 42+78); 主窗口应传**实测锚点** ——
    常量算不出标题栏与角色头部之间那道 NeonDivider(3px), 也算不出 main_layout
    左右各 2px 的边距: 实测会压住角色头部最后 3px、盖掉图标栏右缘 2px。
    """
    top = drawer_top() if top is None else int(top)
    left = RAIL_WIDTH if left is None else int(left)
    w = max(0, min(int(width), int(parent_w) - left))
    h = max(int(parent_h) - top, 0)      # 窗口过矮时钳到 0, 负高度会画出错乱矩形
    return DrawerGeom(w, h, left - w, top, left, top)


class _Backdrop(QWidget):
    """点一下即关闭的透明遮罩; 位于抽屉之下。

    **不覆盖图标栏**(从锚点起, 默认 RAIL_WIDTH): 否则抽屉开着时点图标栏会被
    遮罩吃掉, 用户得点两次才能从"历史"切到"设置" —— 而 _on_nav_settings 本身
    写的"先收其他面板再开自己"正是为了支持一次点击直达。顺带也让图标栏区域的
    窗口拖拽不被吞掉。
    """

    def __init__(self, drawer, host):
        super().__init__(host)
        self._drawer = drawer
        self._host = host
        self.setObjectName("GlassDrawerBackdrop")
        self.hide()

    def sync_to_host(self, left=None):
        """铺满 host, 但让开图标栏那一条(左缘与抽屉内容面同一锚点)"""
        left = RAIL_WIDTH if left is None else int(left)
        self.setGeometry(left, 0,
                         max(self._host.width() - left, 0),
                         self._host.height())

    def mousePressEvent(self, event):
        self._drawer.close()
        event.accept()


class GlassDrawer(QObject):
    """把一个已有的内容控件变成覆盖式抽屉(不改内容控件实现)"""

    def __init__(self, host: QWidget, content: QWidget, width: int, parent=None,
                 left=None, top=None):
        super().__init__(parent or host)
        self._host = host
        self._content = content
        self._width = int(width)
        # 贴住的两条边(host 坐标系); None = 用模块常量。调用方(主窗口)应传实测
        # 锚点, 见 drawer_geometry。锚点与窗口尺寸无关(定高 + 固定边距), 用
        # relayout(left, top) 可重新指定, 属防御性接口。
        self._left = left
        self._top = top
        self._anim = None
        self._open = False
        # 收起态先藏好: 内容若早于 host.show() 建好, Qt 的显示级联会连它一起
        # 显示出来 —— 抽屉还没开, 聊天区就先漏出一块内容面。调用方不必记得 hide()。
        self._content.hide()
        # 自定义 QWidget 子类不设这个属性时, QSS 的 background 根本不绘制。
        # glass_decor 的 CONTAINER_NAMES 只覆盖容器契约, GlassDrawerSurface 在
        # OBJECT_NAMES 里拿不到那条不变量, 只能在这里补。
        self._content.setAttribute(Qt.WA_StyledBackground, True)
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
        if not self._content_alive():
            return
        g = drawer_geometry(self._host.width(), self._host.height(), self._width,
                            self._left, self._top)
        self.backdrop.sync_to_host(self._left)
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
        # 状态与遮罩先无条件收 —— 与 close_now() 同一条取舍。内容若已被外部
        # 销毁, 早退会让遮罩变成一块活的点击吞噬层(点空白关闭失效, 聊天区
        # 收不到鼠标事件), 且 is_open 永远报 True。
        self._open = False
        self.backdrop.hide()
        if not self._content_alive():
            self._anim = None
            return
        g = drawer_geometry(self._host.width(), self._host.height(), self._width,
                            self._left, self._top)
        # 起点取"当前位置": 滑入到一半就点遮罩时, 恒用 g.end_x 会让内容先瞬移
        # 到全开位再滑走(旧实现 main_window/history_panel 也是用 panel.pos())。
        self._anim = self._animate(self._content.pos().x(), g.start_x, g.start_y,
                                   SLIDE_OUT_MS, QEasingCurve.InCubic,
                                   on_done=self._finish_close)

    def close_now(self):
        """立即收起(无动画) —— 切主题/销毁前的强制复位"""
        self._open = False
        self._anim = None
        # 遮罩永远收, 只有内容的操作才做存活判断: 内容若被外部销毁(未走
        # dispose()), 连遮罩一起早退会留下一块 (RAIL_WIDTH,0,W,H) 的隐形
        # 点击吞噬层 —— 点它只会走 mousePressEvent → close() → 早退, 聊天区
        # 直到下次开合前都是死的。
        self.backdrop.hide()
        if self._content_alive():
            self._content.hide()

    def relayout(self, left=None, top=None):
        """窗口尺寸变化后重新摆位; 收起状态下只更新尺寸不显示

        left/top 传 None 时沿用建抽屉时存的锚点(位置没动过就还是那两条边)。
        缩放本身不改变锚点(实测与尺寸无关), 主窗口重取只是防御布局改动 ——
        这里真正要更新的东西是宽高与遮罩范围。
        """
        if left is not None:
            self._left = left
        if top is not None:
            self._top = top
        if not self._content_alive():
            return
        g = drawer_geometry(self._host.width(), self._host.height(), self._width,
                            self._left, self._top)
        self.backdrop.sync_to_host(self._left)
        # 展开态: 终点恒为图标栏右缘, 与父窗口尺寸无关 —— 所以位置交给动画自己
        # 推进(动画途中硬拽到终点会抖); 收起态才按新几何回到起点。
        x = self._content.pos().x() if self._open else g.start_x
        self._content.setGeometry(x, g.start_y, g.width, g.height)

    def dispose(self):
        """彻底拆除: 内容和遮罩都挂在 host 上, 单 deleteLater() 抽屉不够。

        Task 4 每次重建抽屉内容都要调它 —— 否则每点一次导航就多留一个
        (RAIL_WIDTH, 0, W, H) 的全窗隐形遮罩, 会话内无限累积。
        同一事件循环轮次内可重复调用, 内容已被销毁时也不抛。DeferredDelete 处理
        掉之后(抽屉与遮罩的 C++ 对象已销毁): open()/close()/relayout() 仍会安全
        早退, 而 close_now()/dispose() 会抛 RuntimeError(它们要碰遮罩) —— 调用方
        到那时本就该丢掉引用(Task 4 是 delattr)。
        """
        self._open = False
        self._anim = None
        self.backdrop.hide()
        self.backdrop.deleteLater()
        if self._content_alive():
            self._content.hide()
            self._content.deleteLater()
        self.deleteLater()

    # ── 内部 ──────────────────────────────────────────
    def _content_alive(self) -> bool:
        """内容控件是否还在 —— 它可能已被 deleteLater()。

        危险路径: resizeEvent → relayout(), 这是在 Qt 虚拟函数里调的,
        抛未捕获异常会让 PyQt5 直接 abort 整个进程。
        """
        return widget_alive(self._content)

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
