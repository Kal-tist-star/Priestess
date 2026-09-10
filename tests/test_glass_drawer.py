"""GlassDrawer 几何门禁 + 离屏渲染冒烟

分两部分: 几何是纯函数(无 Qt), 渲染需要 QApplication(offscreen)。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from src.gui.glass_drawer import (
    HEADER_TITLEBAR_H, PERSONA_HEADER_H, RAIL_WIDTH, drawer_geometry, drawer_top,
)


def test_drawer_top_clears_both_bars():
    """抽屉顶边必须在标题栏与角色头部之下 —— 三者都不能被盖住"""
    assert drawer_top() == HEADER_TITLEBAR_H + PERSONA_HEADER_H
    assert drawer_top() == 42 + 78


def test_drawer_geometry_starts_off_screen_ends_right_of_rail():
    """起点在图标栏左侧(完全看不见), 终点贴图标栏右缘(spec §4.1)"""
    g = drawer_geometry(parent_w=1200, parent_h=750, width=330)
    assert (g.width, g.height) == (330, 750 - drawer_top())
    assert (g.start_x, g.start_y) == (RAIL_WIDTH - 330, drawer_top())
    assert (g.end_x, g.end_y) == (RAIL_WIDTH, drawer_top())
    # 终点不能压住图标栏
    assert g.end_x >= RAIL_WIDTH
    # 起点必须完全在可视区外
    assert g.start_x + g.width <= RAIL_WIDTH


def test_drawer_geometry_survives_tiny_window():
    """窗口比抽屉还矮时高度不得为负(负高度会让 Qt 画出错乱矩形)"""
    g = drawer_geometry(parent_w=900, parent_h=100, width=330)
    assert g.height == 0
    g2 = drawer_geometry(parent_w=900, parent_h=drawer_top() + 1, width=420)
    assert g2.height == 1


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def test_drawer_open_close_moves_content(qapp):
    """开合把内容控件移到几何算出来的位置上, 并报告自身状态"""
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host); content.setObjectName("GlassDrawerSurface")
    d = GlassDrawer(host, content, width=330)
    host.show()

    assert not d.is_open
    d.open(animate=False)          # 动画要事件循环驱动, 测试里用非动画路径
    g = drawer_geometry(1200, 750, 330)
    assert d.is_open
    assert content.x() == g.end_x and content.y() == g.end_y
    assert content.width() == g.width

    d.close_now()
    assert not d.is_open
    assert content.isHidden()
    host.close()


def test_animated_open_starts_off_screen(qapp):
    """带动画开启时, 控件先被放到起点 —— 否则会"瞬间出现再滑一次"

    QPropertyAnimation.start() 会把属性立刻置为 startValue, 所以此刻应落在起点,
    终点由动画在事件循环里推进。测试不推进动画, 因此断言的是起点。
    """
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open()                      # 默认 animate=True
    g = drawer_geometry(1200, 750, 330)
    assert content.x() == g.start_x and content.y() == g.start_y
    host.close()


def test_backdrop_click_closes(qapp):
    """点遮罩关闭 —— 覆盖式抽屉的必要交互(spec §4.1)"""
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open(animate=False)
    assert d.is_open

    ev = QMouseEvent(QMouseEvent.MouseButtonPress, QPoint(5, 5),
                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    d.backdrop.mousePressEvent(ev)
    assert not d.is_open
    host.close()


def _run_loop(app, ms):
    """真的跑一段事件循环 —— 动画只在事件循环里推进, processEvents 不够"""
    from PyQt5.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def test_animated_open_actually_completes(qapp):
    """动画必须真的走完 —— 这是本组件的核心行为, 却是上一轮最大的盲区

    审查员实测: 不保引用时 QPropertyAnimation 被 sip 当场回收, 位移 = 0,
    而全量测试依旧全绿(因为其它动画测试只断言起点)。
    """
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open()
    _run_loop(qapp, 400)                    # 250ms 动画 + 余量
    g = drawer_geometry(1200, 750, 330)
    assert content.x() == g.end_x, f"动画没走完: x={content.x()} 期望 {g.end_x}"
    host.close()


def test_animated_close_slides_back_and_hides(qapp):
    """收起动画必须走完, 且 finished 回调要把内容与遮罩都藏掉

    不保引用时 finished 永不触发 → 抽屉与遮罩永久留在屏幕上(状态已 is_open=False,
    与实际不符), 这是比"滑不回去"更严重的后果。
    """
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open(animate=False)
    d.close()
    _run_loop(qapp, 400)
    assert content.isHidden(), "收起后内容仍显示"
    assert d.backdrop.isHidden(), "收起后遮罩仍显示"
    host.close()


def test_open_shows_content_and_backdrop(qapp):
    """open() 必须真的把内容与遮罩显示出来(而不只是设几何)"""
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open(animate=False)
    assert content.isVisible()
    assert d.backdrop.isVisible()
    host.close()


def test_close_is_idempotent(qapp):
    """未开时 close() 必须早退: 不重启动画、不覆盖状态"""
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.close(); d.close()          # 未开 → 两次都必须安全
    assert not d.is_open
    d.open(animate=False)
    d.close_now()
    d.close()                     # 已关 → 也必须安全
    assert not d.is_open
    host.close()


def test_relayout_follows_host_in_both_states(qapp):
    """relayout 跟随 host 尺寸: 展开态贴终点, 收起态停起点且保持隐藏"""
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()

    d.open(animate=False)
    host.resize(1000, 700); d.relayout()
    g = drawer_geometry(1000, 700, 330)
    assert content.x() == g.end_x and content.height() == g.height

    d.close_now()
    host.resize(900, 650); d.relayout()
    g2 = drawer_geometry(900, 650, 330)
    assert content.x() == g2.start_x and content.height() == g2.height
    assert content.isHidden(), "relayout 把收起的内容又显示出来了"
    host.close()


def test_content_property_returns_the_content(qapp):
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    assert d.content is content


def test_rail_width_comes_from_layout_breakpoints():
    """RAIL_WIDTH 必须导入, 不得在本模块写死(规格明文禁止)

    注意不能用 `gd.RAIL_WIDTH is lb.RAIL_WIDTH` 判定 —— CPython 小整数驻留,
    写死 46 也会是同一个对象。只能查 AST 有没有赋值。
    """
    import ast
    from src.gui import glass_drawer as gd
    from src.gui import layout_breakpoints as lb

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "src", "gui", "glass_drawer.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    assigned = {n.targets[0].id for n in ast.walk(tree)
                if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    assert "RAIL_WIDTH" not in assigned, "glass_drawer 又自己写死了 RAIL_WIDTH"
    assert gd.RAIL_WIDTH == lb.RAIL_WIDTH == 46


def test_backdrop_leaves_the_rail_clickable(qapp):
    """遮罩不得覆盖图标栏 —— 否则抽屉开着时点图标栏会被吃掉, 切面板要点两次

    _on_nav_settings 本身写了"先收其他面板再开自己"以支持一次点击直达;
    遮罩若盖住图标栏就把它废掉了。顺带也让图标栏区域的窗口拖拽不被吞。
    """
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open(animate=False)
    assert d.backdrop.x() >= RAIL_WIDTH, f"遮罩压住图标栏: x={d.backdrop.x()}"
    assert d.backdrop.width() <= 1200 - RAIL_WIDTH
    host.close()
