"""GlassDrawer 几何门禁 + 离屏渲染冒烟

分两部分: 几何是纯函数(无 Qt), 渲染需要 QApplication(offscreen)。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

# 锚点(P3A-6 起必填): 模块里的常量默认值(46/120)本身就是错的 ——
# 会压图标栏右缘 2px、压角色头部 3px, 生产永远传实测锚点, 所以
# drawer_geometry/GlassDrawer 的 left/top 已改为必填。本文件统一用实测值
# 48/123; 几何规则(起止/钳位/动画)与锚点取值无关, 换任何值断言都成立。
LEFT, TOP = 56, 123

from src.gui.glass_drawer import (
    HEADER_TITLEBAR_H, PERSONA_HEADER_H, RAIL_WIDTH, drawer_geometry, drawer_top,
)


def test_drawer_top_clears_both_bars():
    """抽屉顶边必须在标题栏与角色头部之下 —— 三者都不能被盖住"""
    assert drawer_top() == HEADER_TITLEBAR_H + PERSONA_HEADER_H
    assert drawer_top() == 38 + 62


def test_drawer_geometry_starts_off_screen_ends_right_of_rail():
    """起点在图标栏左侧(完全看不见), 终点贴图标栏右缘(spec §4.1)"""
    g = drawer_geometry(parent_w=1200, parent_h=750, width=330, left=LEFT, top=TOP)
    assert (g.width, g.height) == (330, 750 - TOP)
    assert (g.start_x, g.start_y) == (LEFT - 330, TOP)
    assert (g.end_x, g.end_y) == (LEFT, TOP)
    # 终点不能压住图标栏 —— 锚点必须落在 rail 右缘**或更右**（v3 的 rail 是 56px，
    # 锚点跟着 RAIL_WIDTH 走；这里不比字面量，免得下次调 rail 宽度又假红）
    assert g.end_x >= RAIL_WIDTH
    # 起点(抽屉右缘)必须落在锚点上: 再往右就露进可视区了
    assert g.start_x + g.width == LEFT


def test_geometry_accepts_measured_anchors(qapp):
    """left/top 可传实测锚点, 且 open()/relayout() 都要透传

    常量锚点(RAIL_WIDTH / 42+78)漏算了标题栏与角色头部之间那道 NeonDivider 的
    3px 与 main_layout 左右各 2px 的边距: 实测会压住角色头部最后 3px、盖掉图标栏
    右缘 2px。主窗口因此传真实控件位置(实测 123 / 48)。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer, drawer_geometry

    g = drawer_geometry(1200, 750, 330, 48, 123)
    assert (g.start_x, g.end_x, g.start_y, g.height) == (48 - 330, 48, 123, 750 - 123)
    # 宽度钳制按"左侧可用空间"算, 不能退回 RAIL_WIDTH
    assert drawer_geometry(200, 750, 330, 48, 123).width == 200 - 48

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=48, top=123)
    host.show()
    d.open(animate=False)
    assert (content.x(), content.y(), content.height()) == (48, 123, 627)

    # 收起态下 relayout 必须按新锚点回到起点(锚点与尺寸无关, 但可重新指定)
    d.close_now()
    host.resize(1000, 700); d.relayout(48, 123)
    assert (content.x(), content.y(), content.height()) == (48 - 330, 123, 577)
    d.relayout(60, 200)
    assert (content.x(), content.y(), content.height()) == (60 - 330, 200, 500)
    host.close()


def test_drawer_geometry_survives_tiny_window():
    """窗口比抽屉还矮时高度不得为负(负高度会让 Qt 画出错乱矩形)"""
    g = drawer_geometry(parent_w=900, parent_h=100, width=330, left=LEFT, top=TOP)
    assert g.height == 0
    g2 = drawer_geometry(parent_w=900, parent_h=TOP + 1, width=420, left=LEFT, top=TOP)
    assert g2.height == 1


def test_three_panels_share_one_geometry_rule(qapp):
    """三个抽屉用同一个几何规则 —— 防止某一处又写死自己的 titlebar_h

    历史 bug: titlebar_h 写死 45/46 且没算角色头部 78px, 滑出后盖住角色头部。
    """
    from src.gui.glass_drawer import drawer_geometry
    for width in (330, 420, 340):        # persona / data / history 三个宽度
        g = drawer_geometry(1200, 750, width, LEFT, TOP)
        assert g.start_y == TOP == 123
        assert g.end_x == LEFT == 56
        assert g.height == 750 - TOP


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def test_drawer_open_close_moves_content(qapp):
    """开合把内容控件移到几何算出来的位置上, 并报告自身状态"""
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host); content.setObjectName("GlassDrawerSurface")
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()

    assert not d.is_open
    d.open(animate=False)          # 动画要事件循环驱动, 测试里用非动画路径
    g = drawer_geometry(1200, 750, 330, LEFT, TOP)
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
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open()                      # 默认 animate=True
    g = drawer_geometry(1200, 750, 330, LEFT, TOP)
    assert content.x() == g.start_x and content.y() == g.start_y
    host.close()


def test_backdrop_click_closes(qapp):
    """点遮罩关闭 —— 覆盖式抽屉的必要交互(spec §4.1)"""
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    assert d.is_open

    ev = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(5, 5),
                     Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    d.backdrop.mousePressEvent(ev)
    assert not d.is_open
    host.close()


def _run_loop(app, ms):
    """真的跑一段事件循环 —— 动画只在事件循环里推进, processEvents 不够"""
    from PyQt6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_animated_open_actually_completes(qapp):
    """动画必须真的走完 —— 这是本组件的核心行为, 却是上一轮最大的盲区

    审查员实测: 不保引用时 QPropertyAnimation 被 sip 当场回收, 位移 = 0,
    而全量测试依旧全绿(因为其它动画测试只断言起点)。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open()
    _run_loop(qapp, 400)                    # 250ms 动画 + 余量
    g = drawer_geometry(1200, 750, 330, LEFT, TOP)
    assert content.x() == g.end_x, f"动画没走完: x={content.x()} 期望 {g.end_x}"
    host.close()


def test_animated_close_slides_back_and_hides(qapp):
    """收起动画必须走完, 且 finished 回调要把内容与遮罩都藏掉

    不保引用时 finished 永不触发 → 抽屉与遮罩永久留在屏幕上(状态已 is_open=False,
    与实际不符), 这是比"滑不回去"更严重的后果。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    d.close()
    _run_loop(qapp, 400)
    assert content.isHidden(), "收起后内容仍显示"
    assert d.backdrop.isHidden(), "收起后遮罩仍显示"
    host.close()


def test_open_shows_content_and_backdrop(qapp):
    """open() 必须真的把内容与遮罩显示出来(而不只是设几何)

    内容若是先于 host.show() 建的, Qt 的显示级联已经把它显示了 —— 那种顺序
    下 open() 里的 content.show() 是冗余的, 删掉也全绿。生产顺序(Task 4)是
    host 已显示之后才建/重建内容, 必须靠 open() 自己 show 出来。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    content.hide()                 # 生产顺序: 内容在 host 已显示后才建/重建,
                                   # 必须靠 open() 自己 show 出来
    d.open(animate=False)
    assert content.isVisible()
    assert d.backdrop.isVisible()
    host.close()


def test_close_is_idempotent(qapp):
    """未开时 close() 必须早退: 不重启动画、不覆盖状态

    删掉 close() 的早退 → 第二次 close() 会重建动画, 把正在滑出的内容从
    当前位置硬拽回终点(先弹回全开再滑走), 所以必须断言动画对象没被换掉。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.close(); d.close()          # 未开 → 两次都必须安全
    assert not d.is_open
    d.open(animate=False)
    d.close()
    assert d._anim is not None
    first = d._anim
    d.close()                     # 第二次必须早退, 不重建动画
    assert d._anim is first, "close() 不幂等: 重启动了动画"
    d.close_now()
    assert d.backdrop.isHidden(), "close_now 后遮罩仍在, 会吞掉聊天区点击"
    d.close()                     # 已关 → 也必须安全
    assert not d.is_open
    host.close()


def test_relayout_follows_host_in_both_states(qapp):
    """relayout 跟随 host 尺寸: 展开态贴终点, 收起态停起点且保持隐藏"""
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()

    d.open(animate=False)
    host.resize(1000, 700); d.relayout()
    g = drawer_geometry(1000, 700, 330, LEFT, TOP)
    assert content.x() == g.end_x and content.height() == g.height
    host.resize(1600, 900); d.relayout()
    assert d.backdrop.width() == 1600 - LEFT, "relayout 没同步遮罩宽度"
    assert d.backdrop.height() == 900

    d.close_now()
    host.resize(900, 650); d.relayout()
    g2 = drawer_geometry(900, 650, 330, LEFT, TOP)
    assert content.x() == g2.start_x and content.height() == g2.height
    assert content.isHidden(), "relayout 把收起的内容又显示出来了"
    host.close()


def test_content_property_returns_the_content(qapp):
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    assert d.content is content
    assert d.backdrop.isHidden(), "构造后遮罩必须是藏着的(否则一上来就吞点击)"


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
    assert gd.RAIL_WIDTH == lb.RAIL_WIDTH == 56


def test_backdrop_leaves_the_rail_clickable(qapp):
    """遮罩不得覆盖图标栏 —— 否则抽屉开着时点图标栏会被吃掉, 切面板要点两次

    _on_nav_settings 本身写了"先收其他面板再开自己"以支持一次点击直达;
    遮罩若盖住图标栏就把它废掉了。顺带也让图标栏区域的窗口拖拽不被吞。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    assert d.backdrop.x() == LEFT, f"遮罩左缘没对准图标栏右缘: x={d.backdrop.x()}"
    assert d.backdrop.width() == 1200 - LEFT
    host.close()


def test_drawer_geometry_clamps_width_to_available():
    """抽屉宽度不得超过图标栏右侧的可用空间

    生产上宽度写死 330/420/340; 窗口被拖得比抽屉还窄时不钳, 抽屉会伸出窗口
    右缘(而且终点恒为图标栏右缘, 越界部分永远收不回来)。
    """
    g = drawer_geometry(parent_w=200, parent_h=750, width=330, left=LEFT, top=TOP)
    assert g.width == 200 - LEFT == 144
    assert g.start_x + g.width == LEFT           # 起点仍完全在可视区外
    assert g.end_x == LEFT
    g2 = drawer_geometry(parent_w=20, parent_h=750, width=330, left=LEFT, top=TOP)   # 比图标栏还窄
    assert g2.width == 0


def test_construction_leaves_content_hidden(qapp):
    """构造后内容必须是收起的

    内容若先于 host.show() 建好, Qt 的显示级联会连它一起显示出来 —— 抽屉
    还关着, 聊天区就先漏出一块内容面。调用方不该被要求"记得 hide()"。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    assert content.isHidden(), "构造后内容没被收起 —— 收起态会漏出内容面"
    host.close()


def test_content_gets_styled_background_attribute(qapp):
    """内容必须带 WA_StyledBackground

    GlassDrawerSurface 归在 OBJECT_NAMES, 拿不到 CONTAINER_NAMES 那条
    WA_StyledBackground 不变量; 换成自定义 QWidget 子类承载时 QSS 的
    background 会被静默丢弃(合成路径实测 #efefef), 而控件自己的 grab()
    仍显示正确颜色 —— 纯像素断言会被骗过, 只能直接查属性。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    assert content.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)


def test_close_slides_from_current_position(qapp):
    """收起必须从"当前位置"起滑, 不能恒从终点起步

    否则滑入到一半(250ms 的 60ms 处, x=-128)点遮罩, 内容会先瞬移到全开位
    (46)再往左滑 —— 前一段动画白看。旧实现(main_window / history_panel)也是
    用 self._panel.pos() 作起点的。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    g = drawer_geometry(1200, 750, 330, LEFT, TOP)
    content.move(-128, g.end_y)          # 模拟滑入到一半

    d.close()
    assert d._anim is not None
    assert d._anim.startValue().x() == -128, "收起动画没从当前位置起步"
    host.close()


def test_relayout_does_not_jump_mid_animation(qapp):
    """展开途中 relayout 不得把内容硬拽到终点

    Task 4 的 resizeEvent → relayout() 是活路径, 窗口一拖就抖。位置交给动画
    自己推进, relayout 只更新尺寸; 收起态才需要按新几何回到起点。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    g = drawer_geometry(1200, 750, 330, LEFT, TOP)
    content.move(-128, g.end_y)          # 模拟滑入到一半

    host.resize(1000, 700); d.relayout()
    g2 = drawer_geometry(1000, 700, 330, LEFT, TOP)
    assert content.x() == -128, "relayout 把动画途中的内容硬拽到了终点"
    assert content.height() == g2.height
    assert d.backdrop.width() == 1000 - LEFT

    d.close_now()
    d.relayout()                          # 收起态: 必须回到新几何的起点
    assert content.x() == g2.start_x
    assert content.isHidden(), "relayout 把收起的内容又显示出来了"
    host.close()


def test_dispose_removes_backdrop_and_content(qapp):
    """dispose() 要把挂在 host 上的遮罩与内容都拆掉

    Task 4 每次重建内容都新建 content + 新建 GlassDrawer, 而遮罩的父是 host:
    只 deleteLater() 抽屉的话, 每点一次导航就多留一个全窗隐形遮罩(实测 4 次
    重建累积 4 个), 会话内无限增长。
    """
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    bd = d.backdrop                # 提前抓住引用: C++ 对象销毁后属性不一定还在
    host.show()
    d.open(animate=False)
    assert len(host.findChildren(QWidget, "GlassDrawerBackdrop")) == 1

    d.dispose()
    d.dispose()                    # 重复调用必须安全
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    assert host.findChildren(QWidget, "GlassDrawerBackdrop") == [], "遮罩仍挂在 host 上"
    assert sip.isdeleted(bd), "遮罩的 C++ 对象没被销毁"
    assert sip.isdeleted(content), "内容的 C++ 对象没被销毁"
    host.close()


def test_public_methods_survive_deleted_content(qapp):
    """内容被销毁后, 四个公开方法必须安全早退而不是抛异常

    危险路径: resizeEvent → relayout() 是在 Qt 虚拟函数里调的, 未捕获的
    RuntimeError 会让 PyQt 直接 abort 整个进程(Task 4 每次重建内容都会遇到)。
    """
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    content.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert sip.isdeleted(content), "前置条件: 内容已被销毁"

    d.open(animate=False)          # 四个都不许抛
    d.close()
    d.close_now()
    d.relayout()
    host.close()


def test_dispose_survives_already_deleted_content(qapp):
    """内容已被销毁时 dispose() 也必须安全(它内部会碰 content)"""
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    content.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert sip.isdeleted(content)

    d.dispose()                    # 不许抛
    d.dispose()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    host.close()


def test_close_now_hides_backdrop_after_content_deleted(qapp):
    """内容被外部销毁(未走 dispose)时, close_now() 仍必须把遮罩收掉

    遮罩若跟着内容一起早退, 就会留下一块 (RAIL_WIDTH, 0, W, H) 的隐形点击
    吞噬层: 点它只会走 _Backdrop.mousePressEvent → close() → 早退, 聊天区
    直到下次开合前都是死的。
    """
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    assert d.backdrop.isVisible()
    content.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert sip.isdeleted(content), "前置条件: 内容已被销毁"

    d.close_now()                  # 不许抛
    assert not d.is_open
    assert d.backdrop.isHidden(), "内容被外部销毁后 close_now 留下了一块活的遮罩"
    host.close()


def test_close_hides_backdrop_after_content_deleted(qapp):
    """点空白关闭(close)在内容被外部销毁后也必须收掉状态与遮罩

    close() 若在死内容分支整体早退, 遮罩会变成一块活的点击吞噬层: (600,400)
    仍命中 GlassDrawerBackdrop, is_open 也永远报 True, "点空白关闭"失效且聊天区
    收不到鼠标事件 —— 只有 close_now()/dispose() 能解。
    """
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330, left=LEFT, top=TOP)
    host.show()
    d.open(animate=False)
    assert d.is_open and d.backdrop.isVisible()
    content.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert sip.isdeleted(content), "前置条件: 内容已被销毁"

    d.close()                      # 不许抛
    assert not d.is_open
    assert d.backdrop.isHidden(), "内容被外部销毁后 close() 留下了一块活的遮罩"
    assert host.childAt(600, 400) is not d.backdrop, "聊天区仍被遮罩命中测试吞掉"
    host.close()


def test_anchors_are_required_not_defaulted():
    """left/top 必须**必填** —— 旧的常量默认值(46/120)本身就是错的

    P3A-6 终审 A7: 常量锚点会压图标栏右缘 2px、压角色头部最后 3px。生产永远传
    实测锚点, 但新调用方照抄本文件的写法就可能拿到那套错的; 现在传漏直接
    TypeError(而不是静默画出一个压住角色头部的抽屉)。
    """
    import pytest
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer, _Backdrop, drawer_geometry

    with pytest.raises(TypeError):
        drawer_geometry(1200, 750, 330)
    host = QWidget()
    content = QWidget(host)
    with pytest.raises(TypeError):
        GlassDrawer(host, content, 330)
    with pytest.raises(TypeError):
        _Backdrop(None, host).sync_to_host()
    host.close()
