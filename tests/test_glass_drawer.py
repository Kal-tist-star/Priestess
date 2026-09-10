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
