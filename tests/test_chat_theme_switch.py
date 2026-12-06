"""主题刷新门禁(P3C-1 / 1b / 1c)—— 整窗 A/B 像素 + 期望色

同一缺陷的两个现场, 各由一条用例守着(着色面按轮次逐个补齐):
- **切换路径**(P3C-1): 设置面板切"浅紫白天"后, 聊天区仍是深色 #1a1035, 白气泡
  贴在深底上 —— 是"半截皮"而不是"没切主题"。修法: 把构造期烘死的样式表收敛成
  重发入口。
- **启动路径**(P3C-1b / 1c): ui.theme=light 的用户**重启 App** 后同样陈旧
  (init_ui() 早于 apply_theme(), 而 apply_theme() 不重发样式表), 要手动切一次
  主题才正常。1b 补 chat_view 七处, 1c 补标题栏/角色头部。

**两条刷新路径的唯一出口都是 apply_theme() 的"刷新聊天界面"段**(P3C-1c 裁定):
_on_theme_switch 必先走 apply_theme(), 所以 _propagate_theme 里不再重复下发。

断言分两层, 缺一不可:
- **期望色**: 每个采样点必须等于**当前主题推导出来的令牌色**(见 _surfaces 的表)。
  逐行删除矩阵靠它 —— 只断言"变了"时, 采样点量到的是层叠结果, 删掉滚动区样式后
  它会透出中央渐变(照样随主题变)从而漏过。
  (P3C-5 起"聊天区底"**就是**那片中央渐变 —— 它不再是"漏过"的漏洞而是设计口径,
  所以期望值改成按渐变推导, 并另在 _assert_surfaces_match_theme 里断它的**来源**:
  滚动区零样式表 + 认领 #GlassScroll。)
- **A/B**: 切主题前后必须不同、往返必须回到原样(防"期望色写死成常量"那种假绿)。

与 test_chat_glass.py 的分工: 那个只建聊天区、手动切令牌; 这个跑**真主窗口**、
走**真信号链**(设置面板 _theme_combo → theme_changed → _on_theme_switch →
apply_theme/_propagate_theme), 断言的是整窗 grab() 出来的像素 —— 只有这一层
能看到"谁没被通知到"。

沙箱: fixture 与 test_smoke_glass.py::main_window 同款(tmp settings.json +
tmp chats.db + 四个启动回调 monkeypatch + 停子定时器)。本文件**本地复制**一份
而不是 import 那个 fixture —— 那个文件还在长别的用例, 共用会让本门禁跟着它波动。
"""
import os
import re
import sys
from contextlib import contextmanager

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def _sandbox_memory_dir(monkeypatch, tmp_path):
    """把 MemoryService 的记忆目录指到临时目录(口径同 test_smoke_glass)"""
    from src.services import memory_service
    d = tmp_path / "memories"
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(memory_service, "_memory_dir", lambda: d)
    return d


def _sandbox(monkeypatch, tmp_path, ui_theme=None):
    """构造主窗口前的全部沙箱接线 —— 逐字照 test_smoke_glass.py:283-321 的口径

    ui_theme: 写进 tmp settings.json 的 ui.theme(启动路径那条用例要它 = "light",
    其余用例不传 → 走 ConfigManager 的默认 "dark")。
    """
    import json
    from src.core import chat_manager as _chat_manager
    from src.gui import main_window as _mw
    from src.models.config import ConfigManager as _ConfigManager
    from src.services.storage_service import StorageService as _StorageService

    # 配置与聊天库都指向临时目录 —— 不得写用户的 settings.json / chats.db。
    # 游戏模式默认 True, 一开就起 ScreenService 常驻线程(对**真实桌面**截图 + OCR),
    # 而 stop_monitoring() 打断不了正在进行的那一轮 → 必须显式关掉。
    settings = {"chat": {"game_mode_enabled": False}}
    if ui_theme is not None:
        settings["ui"] = {"theme": ui_theme}
    (tmp_path / "settings.json").write_text(
        json.dumps(settings), encoding="utf-8")
    monkeypatch.setattr(_mw, "ConfigManager",
                        lambda *a, **k: _ConfigManager(str(tmp_path / "settings.json")))
    monkeypatch.setattr(_chat_manager, "StorageService",
                        lambda *a, **k: _StorageService(str(tmp_path / "chats.db")))
    _sandbox_memory_dir(monkeypatch, tmp_path)
    # _db_health_check 经 project_root() 拼 <项目根>/data/cache/db_state.json ——
    # 不在 tmp 沙箱内, 且超 7 天时会起真线程重写它。
    # _start_life_clock 会起 catch_up: 真调 LLM(要网络 API Key)并按人设写
    # data/memories/*_life.json —— 沙箱外的真实副作用, 必须一起挡掉。
    for name in ("_auto_start_qq_bridge", "_check_api_health",
                 "_update_realtime_info", "_db_health_check", "_start_life_clock",
                 "_configure_gpt_runtime"):
        monkeypatch.setattr(_mw.MainWindow, name, lambda self: None)

    # 令牌层是**模块级全局状态**, 构造前显式归位, 让每个用例从同一个起点出发
    # (上一个用例切过主题后全局会留在那个主题) —— 现在它是**确定性护栏**, 不再是
    # 承重项: P3C-1b 之后 apply_theme() 会在启动时就按配置把烘死的面重刷一遍,
    # 所以就算全局留在浅色, 构造出来的窗口也会按配置收敛。留着是为了"起点已知",
    # 让断言失败时不必先猜是不是上一个用例留下的状态。
    # 归位成 night 也顺带对齐生产: 进程刚起来时令牌层就是 night(styles.py:212 的
    # 初值, main.py 全程不调 set_theme)。
    from src.gui import styles as _styles
    _styles.set_persona_accent("silver_wolf")
    _styles.set_theme("night")


def _dispose_window(win, qapp):
    """收尾 —— hide + 停子定时器(含桌宠) + 停屏服务 + 停 AvatarLabel 共享表
    + deleteLater + 全局令牌归位

    不能调 close(): closeEvent 会弹模态 QMessageBox, 离屏下把测试会话挂死。
    """
    from PyQt6.QtCore import QEvent
    from src.gui import styles as _styles
    from PyQt6.QtCore import QTimer
    try:
        win.hide()
        winner = getattr(win, "pet_overlay", None)
        if winner is not None:
            winner.hide()
            # 桌宠是无父顶层窗口: win.findChildren(QTimer) 管不到它的定时器
            for timer in winner.findChildren(QTimer):
                timer.stop()
        for timer in win.findChildren(QTimer):
            timer.stop()
        screen_service = getattr(win.chat_manager, "screen_service", None)
        if screen_service is not None:
            screen_service.stop_monitoring()
        # AvatarLabel 的类级共享定时器与实例表都不挂在窗口上, 必须显式停掉
        # (只 clear 表不停表仍会 segfault —— test_smoke_glass 四组对照实测)
        from src.gui.chat_widgets import AvatarLabel
        AvatarLabel._instances.clear()
        if AvatarLabel._shared_timer is not None:
            AvatarLabel._shared_timer.stop()
            AvatarLabel._shared_timer = None
        win.deleteLater()
        # 必须真的派发 DeferredDelete —— 没有事件循环时 processEvents() 不处理它
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    except Exception:
        pass
    # 全局主题/角色色归位, 别把浅色漏给后面的测试文件(令牌层是进程级单例)
    _styles.set_theme("night")
    _styles.set_persona_accent("silver_wolf")


def _build_window(qapp):
    """真主窗口 + 停子定时器 + 屏线程哨(show 一次让布局激活, 与生产一致)

    __init__ 同步部分不碰网络/外部进程; 健康检查/微信桥接/实时信息/库体检都是
    QTimer.singleShot 延迟触发, 而测试会话时长必然跨过它们的触发点, 所以已由
    _sandbox 逐个换成空实现(findChildren(QTimer) 只停得掉挂在窗口下的子定时器,
    **管不到 QTimer.singleShot 的静态定时器**)。
    """
    from PyQt6.QtCore import QTimer
    from src.gui import main_window as _mw

    win = _mw.MainWindow()
    for timer in win.findChildren(QTimer):
        timer.stop()
    assert not getattr(win.chat_manager.screen_service, "is_running", False), \
        "测试里起了屏幕监控线程 —— 它会截图并 OCR 真实桌面"
    win.show()          # 布局要激活过一次, 子控件才有真几何(与生产一致)
    qapp.processEvents()
    return win


@pytest.fixture
def main_window(qapp, tmp_path, monkeypatch):
    """真实主窗口(离屏), ui.theme 走默认(dark) —— 切换路径的用例用它"""
    _sandbox(monkeypatch, tmp_path)
    win = _build_window(qapp)
    yield win
    _dispose_window(win, qapp)


@pytest.fixture
def light_config_window(qapp, tmp_path, monkeypatch):
    """同上, 但 tmp settings.json 里写死 ui.theme="light" —— 启动路径的用例用它

    生产上的对应场景: 用户在设置面板选过"浅紫白天", 配置落盘, 下次**重启 App**。
    """
    _sandbox(monkeypatch, tmp_path, ui_theme="light")
    win = _build_window(qapp)
    yield win
    _dispose_window(win, qapp)


def _px(win, x, y):
    """窗口坐标 (x, y) 的像素 —— 走 grab() 的**渲染结果**, 不是控件属性"""
    from PyQt6.QtGui import QColor
    return QColor(win.grab().toImage().pixel(x, y)).name()


def _pump(win):
    """让一次主题切换真的画出来(改样式表只是脏了, 不重绘就量不到)"""
    from PyQt6.QtWidgets import QApplication
    QApplication.processEvents()
    win.grab()
    QApplication.processEvents()


def _center(win, widget):
    """控件在窗口坐标系里的**活**几何中心(布局一动它就跟着走)"""
    c = widget.mapTo(win, widget.rect().center())
    return (c.x(), c.y())


def _pad_pt(win, widget, px=8):
    """图标键的**净空**采样点：左上内边距 (8, 8)。

    为什么不用 `_center`: 输入行那两只非实心键的字形正压在几何中心上
    （"⋯" 中间那个点、"◇" 的竖笔），中心读出来的是抗锯齿**墨色**不是按钮底
    —— 本机实测 ⋯键中心 #848ebd、同键净空 #3d445a，差 92 远超容差 5。
    这与发送键"↑ 竖笔压中心"是同一类问题（见 `_surfaces` 里 send_pt 的注释）。
    (8, 8) 对 36/40 两种键都在圆角(10)内、字形(14px)上方，动不了字形。

    ⚠️ 2026-11-02 本机实测遗留: 换成净空后读到 #3d445a = **裸容器底**，而期望
    （bg_card 压在容器底上）是 #494d61，差 12 —— 即这两只键的 `#GlassIconBtn`
    background 在本机 grab 里**没有落地**（边框与字形都画了，只有填充缺）。
    采中心读到的是字形(差 92)、采净空读到的是缺填充(差 12)，两个都不是门禁要断的
    东西。这条属既有的取样/QSS 落地问题，与本轮「静默深空」无关，单独一轮查。
    """
    from PyQt6.QtCore import QPoint
    c = widget.mapTo(win, QPoint(px, px))
    return (c.x(), c.y())


@contextmanager
def _pointer_hover(win, widget):
    """把 QSS 的 :hover **真的**翻到 widget 身上 —— Qt6 起合成事件不再驱动它

    Qt5 时代离屏测试发一个 `QEvent(Enter)` 就能翻: `QWidget::event()` 置
    `WA_UnderMouse`, QStyleSheetStyle 只看这个位。**Qt6.11 实测收紧了** —— 同一段
    代码发 `sendEvent(Enter)` 纹丝不动(控件隐藏时不翻; 已 show 也不翻; 补
    `setAttribute(WA_UnderMouse)` / `unpolish+polish` / `setActiveWindow` 全部无效,
    六种组合都试过)。唯一有效的是走**真指针通道** `QTest.mouseMove`: 指针真的进到
    控件上, QStyleSheetStyle 才把 `State_MouseOver` 交给 paint。

    本文件的 main_window fixture 本来就会 `show()`, 所以这里只要移进去/移出来。
    退出时把指针移到窗口左上角(那里没有按钮), 免得 hover 脏了下一条用例。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtTest import QTest
    try:
        QTest.mouseMove(widget, widget.rect().center())
        yield
    finally:
        QTest.mouseMove(win, QPoint(2, 2))


# 固定采样点(1200x750 的默认窗口几何下量得, 见 main_window.init_ui 的 setGeometry)。
# 三个按钮类控件不用固定坐标 —— 用 _center() 取活几何中心, 布局变了自己会跟。
# 2026-10-31（布局 D / 定调 10）：聊天区不再贴着 Rail —— 星图舱吃了左边，
# 对话舱按三档主角定宽。CHAT/INPUT/CONTAINER 三点改为从 chat_view 的**实时
# 几何**推导（_pts(win)），TITLE/HEADER 两面横贯全窗不受舱位影响，保留常量。
CHAT_PT = (600, 400)        # 聊天区底(消息滚动区) —— 仅作回退, 正路走 _pts()
INPUT_PT = (600, 700)       # 输入框(QTextEdit) —— 同上
CONTAINER_PT = (52, 700)    # 输入行容器左内边距 —— 同上
TITLE_PT = (600, 20)        # 标题栏底(y=20 落在 42px 高的条内)
HEADER_PT = (600, 83)       # 角色头部底(45+78 之内)


def _pts(win):
    """聊天区三面采样点：从 chat_view 的实时几何推导（布局 D 适配）。

    chat 点取滚动区上部 1/3（避开输入行与气泡密集的下半区）；input 点取
    输入框中部；container 点取输入行容器左内边距（chat_view 左缘 + 6px,
    输入框左边那 12px 的空档）。同一帧里取 —— 调用方(_surfaces)只调一次。
    """
    tl = win.chat_view.mapTo(win, win.chat_view.rect().topLeft())
    w, h = win.chat_view.width(), win.chat_view.height()
    x = tl.x() + min(200, max(40, w // 2))
    y_chat = tl.y() + max(80, h // 3)
    y_input = tl.y() + h - 40
    return {"chat": (x, y_chat), "input": (x, y_input),
            "container": (tl.x() + 6, y_input)}


# ── 期望色的推导工具(P3C-3) ──
# 输入行迁到玻璃契约后, 契约色在**深色档是半透明白纱**(bg_card/bg_input/bg_container
# 都是 rgba(255,255,255,0.06)), 直接与色号比会假红 —— 得按 alpha 压到它**实际的底**
# 上再比。与 tests/test_chat_glass.py 里的同名工具同一口径(那个文件与本文件各自
# 本地保留一份: 文件头写明"不 import 对方的内部件, 免得跟着对方波动")。
_RGBA_RE = re.compile(
    r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)")


def _parse_color(color_str):
    """令牌色 → (r, g, b, a)。不能交给 QColor: QColor 不认 'rgba(255,255,255,0.06)'
    这种 CSS 写法, 会 fail-silent 地退化成 (0,0,0,255)(合成会得到纯黑, 断言假红)。"""
    from PyQt6.QtGui import QColor
    m = _RGBA_RE.fullmatch(color_str.strip())
    if m:
        r, g, b, a = m.groups()
        return int(r), int(g), int(b), (255 if a is None else round(float(a) * 255))
    c = QColor(color_str)
    assert c.isValid(), f"解析不了的颜色: {color_str!r}"
    return c.red(), c.green(), c.blue(), c.alpha()


def _composite_over(top, backdrop):
    """把 top(可半透明)按 source-over 压到不透明 backdrop 上 → '#rrggbb'"""
    from PyQt6.QtGui import QColor
    r, g, b, a = _parse_color(top)
    dr, dg, db, _ = _parse_color(backdrop)
    return QColor(*[round((v * a + dv * (255 - a)) / 255.0)
                    for v, dv in ((r, dr), (g, dg), (b, db))]).name()


def _max_channel_delta(c1, c2):
    """两色逐通道的最大差值(0-255)"""
    a, b = _parse_color(c1), _parse_color(c2)
    return max(abs(a[i] - b[i]) for i in range(3))


def _composite_over_int_alpha(top, backdrop, alpha):
    """把 `styles.color_alpha(色, alpha)` 那种 **0-255 整数 alpha** 的色压到不透明底上

    与 _composite_over 分成两个函数是刻意的: 那个按本仓**令牌**的 rgba 写法解释第 4 位
    (0-1 小数, 见 _parse_color), 而 color_alpha() 出的是整数。实测 Qt 把
    `rgba(r,g,b,10)` 读作 alpha=10/255; 反过来 `rgba(r,g,b,0.0392)` 渲染出来是**另一个
    色**(小数形式在 QSS 里并不等于那个小数)。两者混用会算出被 QColor 夹到 255 的假期
    望色 —— 那种假期望色既可能假红, 也可能让真缺陷蒙过去。
    """
    from PyQt6.QtGui import QColor
    c, d = QColor(top), QColor(backdrop)
    a = alpha / 255.0
    return QColor(*[round(v * a + dv * (1 - a))
                    for v, dv in ((c.red(), d.red()), (c.green(), d.green()),
                                  (c.blue(), d.blue()))]).name()


def _gradient_at(win, x, y, angle):
    """窗口坐标 (x, y) 处, `QWidget#centralWidget` 那条 qlineargradient 的**插值**

    QSS 的 qlineargradient 按**对象包围盒的归一化坐标**定义: 采样点 P 投影到渐变轴
    A→B 上, t = (P-A)·(B-A)/|B-A|², 再按 t 在两端色之间插值。轴两端各距中心 0.5,
    故 |B-A| = 1(见 `design_tokens.gradient_line`), 于是
    t = 0.5 + (u-0.5)·dx + (v-0.5)·dy; u/v 是采样点在中央控件里的归一化坐标
    (取像素中心 +0.5)。

    P3C-5 之前聊天区底是 self.scroll 自己挂的 get_scrollable_style(): 一块**平底**
    `background: {bg_gradient_start}`, 所以期望值能写成"等于 bg_gradient_start"。
    滚动区认领 #GlassScroll(底 transparent)之后, 那片像素**就是** main_window
    给 centralWidget 画的那条渐变 —— 期望值必须按**渐变**推导。

    ⚠️ **别退回"按 y 插值"**(P5): 那是把"竖直"再抄一份进测试里 —— BG_ANGLE 一改,
    期望值就悄悄错, 而门禁照绿。角度走 `gradient_line()`(**与渲染同一个换算函数**),
    所以期望与主窗口画的表同源: 拨 BG_ANGLE, 两边一起走。

    两端色取自**令牌层**(P5-A): centralWidget 那条 qlineargradient 现在就是
    `resolved_tokens()["bg_start"]/["bg_end"]` —— 普瑞赛斯的紫底例外已经在 resolve()
    里换过值, 这里**不需要**按角色分支。那条 QSS 是渐变的**定义**, 不是复述某个像素值。
    本机实测(深/浅两档, y=400): 实际像素与下面这个式子**逐通道相等**; 而"平底"
    那个旧期望在浅色档差 6/通道、深色档差 3/通道 —— 两条都超出容差 2, 所以
    "退回内联旧皮肤"这个变异是红的。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor
    from src.gui import styles
    from src.gui.design_tokens import gradient_line
    tok = styles.resolved_tokens()
    cw = win.centralWidget()
    o = cw.mapTo(win, QPoint(0, 0))
    u = (x - o.x() + 0.5) / max(cw.width(), 1)
    v = (y - o.y() + 0.5) / max(cw.height(), 1)
    x1, y1, x2, y2 = gradient_line(angle)
    t = min(max(0.5 + (u - 0.5) * (x2 - x1) + (v - 0.5) * (y2 - y1), 0.0), 1.0)
    a, b = QColor(tok["bg_start"]), QColor(tok["bg_end"])
    return QColor(*[round(a.red() + (b.red() - a.red()) * t),
                    round(a.green() + (b.green() - a.green()) * t),
                    round(a.blue() + (b.blue() - a.blue()) * t)]).name()


def _central_gradient_at(win, y):
    """"聊天区底"在窗口坐标 y 处的像素 —— 取**当前** BG_ANGLE, x 取中央控件水平中点

    180°(竖直)下 t 只剩 v 那一项、与 x 无关 ⇒ 本函数对既有调用点的取值**逐字不变**;
    留它只是省得那 7 处采样点各自写一遍 x(以及各自再挑一个角度来传)。
    """
    from PyQt6.QtCore import QPoint
    from src.gui.design_tokens import BG_ANGLE
    cw = win.centralWidget()
    o = cw.mapTo(win, QPoint(0, 0))
    return _gradient_at(win, o.x() + cw.width() // 2, y, BG_ANGLE)


def _gradient_between(top_hex, bot_hex, canvas_h, y):
    """线性渐变在 y 处的插值（与 QPainter QLinearGradient(0,0,0,h) 同公式）"""
    from PyQt6.QtGui import QColor
    t = QColor(top_hex)
    b = QColor(bot_hex)
    frac = min(max(y / max(1, canvas_h), 0.0), 1.0)
    return QColor(int(t.red()+(b.red()-t.red())*frac),
                  int(t.green()+(b.green()-t.green())*frac),
                  int(t.blue()+(b.blue()-t.blue())*frac)).name()


def _chat_base(win, x=None, y=None):
    """v3「台面」: 聊天区底 = 令牌 `bg_start` 的**平涂**, 没有第二层

    v2 那套「窗口渐变 ← scrim ← 柱玻璃」的三层合成本轮整件退场了:
    `graph_cabin._refresh_ambient_qss` 现在只给 `#ChatCabin` 一句
    `background: {bg_start}; border: none`; `_chat_scrim` 是 0×0 不可见件;
    `_graph_canvas` 是 0×0 的 `_NullCanvas` —— 聊天柱里既没有幕, 也没有一张
    会呼吸的星图当底。于是期望值**就是** `bg_start` 本身, 不再有"合成"。

    参数 (x, y) 只是留着让调用点读起来仍是"在某个位置取样"; v3 的底与采样
    位置无关(平涂), 传什么都不影响结果。容差留给栅格量化, 不留层间误差。
    """
    from src.gui import styles
    return styles.resolved_tokens()["bg_start"]


def _bar_fill(win, y):
    """条底在窗口坐标 y 处的**实际填充** = bg_container 压在中央渐变上(P5-A)

    深色档 `bg_container` 是 6% 白纱 —— 条底下没有别的东西了(条的父级就是
    centralWidget, 那层渐变), 所以压的就是同一条竖直渐变在同 y 处的插值;
    浅色档它不透明(#f7f8fc), 合成结果就是它自己。角色头部**同一个底**(用户裁决的
    B 案: 条与头部一起迁, 只迁一条会在那道 3px 分隔线两侧露出接缝)。

    ⚠️ 期望值不能写成"等于 bg_container": 深色档那样写是拿**纱**去比**纱压出来的
    像素**, 逐通道差 15 上下 —— 那是**来源**错了, 不是容差不够。
    """
    from src.gui import styles
    return _composite_over(styles.resolved_tokens()["bg_container"],
                           _central_gradient_at(win, y))


def _container_fill(win, y, x=None):
    """输入行容器在窗口坐标 (x|左内边距, y) 处的**实际填充像素**

    取样条默认取容器的左内边距(12px, 里面没有子控件) —— 输入行那几件的契约色
    就压在这一层上, 所以它是"同一帧里量到的底", 不必猜它身后是调色板还是渐变。
    v2 氛围底: scrim 是横向往右加深的渐变幕, 容器左缘与键位下方的底**不再同色**
    —— 传 x 则按键位的 x 直接取样(容器在该列的本色, 键底合成对的是它)。
    """
    from PyQt6.QtCore import QPoint
    c = win.chat_view.input_container
    if x is None:
        p = c.mapTo(win, QPoint(6, 0))
        return _px(win, p.x(), y)
    return _px(win, x, y)


def _container_tol(tk):
    """「输入行底」期望值的容差: (1-α) × 代理底与真底的最大差 + 2(舍入)

    深色档 bg_container 是 6% 白纱, 而它**身后的底**(主窗口中央渐变)被容器自己
    盖住了, 取不到 —— 代理只能取**聊天区那片像素**, 即同一条中央渐变在聊天区采样
    点 y 处的插值(P3C-5 之前它是"平底 bg_gradient_start"的**纯色**, 理由随滚动区
    认领 #GlassScroll 而过期; 现在两个点都在同一条渐变上, 差只会更小)。
    代理与真底的差 ≤ 中央渐变两端之差(逐通道 |end-start| —— 那是**上界**, 不是等号),
    传到最终像素上还要乘 (1-α)。浅色档 bg_container 不透明(#f7f8fc) → (1-α)=0 →
    容差就是舍入的 2。

    这条**只**给输入行底: 其余采样点要么底直接可取(子控件取容器的填充条), 要么
    契约色本身不透明(发送键 = 实心 primary)。
    """
    span = _max_channel_delta(tk["bg_start"], tk["bg_end"])
    alpha = _parse_color(tk["bg_container"])[3] / 255.0
    return round(span * (1 - alpha)) + 2


def _surfaces(win):
    """采样点表: (名字, 窗口坐标, 期望色函数, 该点应落在的控件, 逐通道容差)

    期望色**一律从当前令牌/主题推导**, 不写死色号 —— 令牌将来调色不会让门禁变红:

    | 面 | 样式来源 | 期望色 |
    |---|---|---|
    | 聊天区底 | `#GlassScroll` 契约(底 transparent)→ 透出主窗口中央渐变 | 中央渐变在该 y 处的插值(P3C-5) |
    | 输入行底 | `#inputContainer` 契约(P3C-3) | bg_container 压在它身后的底上 |
    | 输入框 | `#GlassInput` 契约 | bg_input 压在输入行容器上 |
    | ⋯菜单键 / 图片键 | `#GlassIconBtn` 契约 | bg_card 压在输入行容器上 |
    | 发送键 | `#GlassSendBtn` 契约 | primary(实心, 不用合成) |
    | 标题栏 | get_titlebar_style() 的 #titleBar | bg_container 压在中央渐变上(P5-A) |
    | 角色头部 | get_persona_header_style() 的 #personaHeader | 同上(B 案: 两处同底) |

    P3C-3 之前输入行那几面是**内联样式表**, 期望色取自旧 `Theme` 对象(header_bg /
    bg_card); 迁到玻璃契约后色来自令牌(深色档还是半透明白纱)→ 期望值必须按 alpha
    合成, 直接比色号是一定会假红的。

    P3C-5 之前聊天区底是滚动区自己的内联皮肤(get_scrollable_style 的平底
    bg_gradient_start)—— 现在滚动区认领 #GlassScroll(零内联), 那片像素改为透出
    中央渐变, 期望值随之从"平底"改成"渐变插值"。**别把它改回平底**: 浅色档差
    6/通道、深色档差 3/通道, 都会红(值在深色档只差一点, 但差的正是"来源")。
    """
    from src.gui import styles
    tk = styles.resolved_tokens()      # 全部采样面的唯一期望来源(P5-A 起含条/头部)
    cv = win.chat_view
    # 聊天区三面采样点（布局 D: 从 chat_view 实时几何推导, 见 _pts）—— 同一帧里量
    pts = _pts(win)
    chat_pt, input_pt, container_pt = pts["chat"], pts["input"], pts["container"]
    # 聊天区那片像素(容器身后真底的代理, 见 _container_tol) —— 同一帧里量
    chat_px = _px(win, *chat_pt)
    tool_pt = _pad_pt(win, cv.tool_menu_btn)
    img_pt = _pad_pt(win, cv.image_btn)
    # v2 字体栈: ↑ 竖笔压按钮几何中心(JetBrains Mono 生效后), 采样点挪左下净空区
    _sc = _center(win, cv.send_btn)
    send_pt = (_sc[0] - 16, _sc[1] + 10)
    return [
        # v3「台面」: 聊天柱里只剩一层 `#ChatCabin { background: bg_start }` ——
        # 没有 scrim, 没有柱玻璃, 也没有星图当底。容差只留给栅格量化(±1~2),
        # 真回归("底又被人加了一层")是 Δ30+ 的量级, 不受损。
        ("聊天区底", chat_pt,
         lambda w: _chat_base(w, chat_pt[0], chat_pt[1]),
         cv.scroll, 3),
        # 输入行容器: `#inputContainer { background: bg_container }` —— 令牌是不透明
        # 实色(dark #121316 / light #EDEAE4), 所以压完就是它自己, 不再有 v2 那层
        # 半透明白纱要合成。
        ("输入行底", container_pt,
         lambda w: _composite_over(
             tk["bg_container"],
             _chat_base(w, container_pt[0], container_pt[1])),
         cv.input_container, 3),
        # 输入框 `#GlassInput { background: bg_input }` —— 同样不透明实底
        ("输入框", input_pt,
         lambda w: _composite_over(tk["bg_input"], _container_fill(w, input_pt[1])),
         cv.input_field, 3),
        # 键底: v3 的 `#GlassIconBtn` **常态是 transparent**(只在 :hover 才铺
        # `bg_hover`, :checked 才铺 accent_soft) —— 于是采样点看到的就是父容器
        # `#inputContainer` 的 `bg_container` 实底。v2 那层"bg_card 白纱压在容器上"
        # 已经不存在了: 还按 bg_card 算会得到 #1a1c20(实测 #121316, 差 10)。
        # 采样点仍在按钮 30×30 的圆角内侧(_pad_pt(8,8)), 5 的余量留给边缘抗锯齿。
        ("⋯菜单键", tool_pt, lambda w: tk["bg_container"], cv.tool_menu_btn, 5),
        ("图片键", img_pt, lambda w: tk["bg_container"], cv.image_btn, 5),
        ("标题栏", TITLE_PT, lambda w: _bar_fill(w, TITLE_PT[1]), win._titlebar, 2),
        ("角色头部", HEADER_PT, lambda w: _bar_fill(w, HEADER_PT[1]),
         win._persona_header, 2),
        # v3 `#GlassSendBtn { background: _solid(t) }`, 而 `_solid(t)` 是
        # `t["bubble_me_stops"][0]`(角色色暗端, 白字对比 ≥ 4.5) —— **不是** primary。
        # 这条期望跟着改: 断的仍是"发送键 = 当前角色色实心", 只是那个"角色色"在
        # v3 里的令牌键换了名字。
        ("发送键", send_pt, lambda w: tk["bubble_me_stops"][0], cv.send_btn, 2),
    ]


# 头部三处: **像素断不了**的面, 改核对样式表字符串(P3C-1e)
# —— 头部是文字色(离屏平台没有字体 → 画不出来)。期望值仍是主题推导(不是写死色号)。
# 字数统计原先也在这张表里(P3C-3 之前它自己挂着内联样式表); 迁到 #GlassInputHint
# 契约后控件身上零样式表, 改成核对**输入行容器**上那份契约的声明值(见下)。
_TEXT_SURFACES = (
    ("_header_name", "text_primary", "角色名"),
    ("_header_desc", "text_secondary", "角色描述"),
    ("_header_tagline", "text_hint", "口头禅"),
)


def _covered_by_bubble(widget, win):
    """该点是否落在消息气泡上(气泡不透明, 会盖掉它在量的那块底)"""
    cur = widget
    while cur is not None and cur is not win:
        if hasattr(cur, "_msg_content"):
            return True
        cur = cur.parentWidget()
    return False


def _input_row_rect(win):
    """输入行容器在**窗口坐标**里的矩形 (x, y, w, h) —— 没进布局/不可见时 None

    v3 的遮挡件从"输入行里的 chibi"换成了**输入行容器本身**: chibi 已从布局摘掉
    (`chat_view.chibi_label.hide()` 且不再 `addWidget`), 而输入行是 `bg_container`
    实底 + 一排行内控件 —— 聊天区采样点一旦漂进去, 量到的就绝不是 `bg_start`。

    为什么不靠 childAt: `childAt()` 只看**顶层**控件, 落进容器内部的空隙时它给的
    是容器(护栏照样通过), 落进装饰件的抗锯齿边时给的又是别的件 —— 这条要的是
    "整块矩形"的粗判, 与 _point_in 的半开区间口径配套, 不依赖 Qt 的命中测试。
    """
    from PyQt6.QtCore import QPoint
    ic = getattr(getattr(win, "chat_view", None), "input_container", None)
    if ic is None or not ic.isVisible():
        return None
    tl = ic.mapTo(win, QPoint(0, 0))
    if tl.x() < 0 or tl.y() < 0:      # 还没进布局(离屏首帧/被父件裁掉) → 假矩形不判
        return None
    return (tl.x(), tl.y(), ic.width(), ic.height())


def _point_in(x, y, rect):
    """点是否落在矩形里(半开区间, 与 QRect.contains 同口径)"""
    if rect is None:
        return False
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _assert_points_clear_of(ctx, pts, rect, what):
    """采样点逐个过"有没有压在 `what` 上" —— 抽成函数是为了能用**植入点**自检
    (见 test_chat_sample_point_stays_clear_of_the_input_row 的正控/负控)
    """
    for name, (x, y) in pts:
        assert not _point_in(x, y, rect), (
            f"{ctx}: {name} 采样点 {x},{y} 落在**{what}**上 {rect} —— 量到的是它自己"
            f"的像素, 不是它身后的底。childAt() 对这种情形不可靠(容器内部的空隙会"
            f"回容器, 装饰件的抗锯齿边会回别的件), 所以这条判据只能按矩形挡。")


def _sample_all(win):
    """所有采样点的像素快照 —— 启动值 vs 参照值的比对单元"""
    return tuple(_px(win, x, y) for _, (x, y), _, _, _ in _surfaces(win))


def _assert_surfaces_match_theme(win, ctx):
    """每个采样点: ①真的落在它要量的控件上 ②像素等于该令牌/主题下的**期望色**
    ③像素断不了的文字色面, 核对样式表/契约字符串里出现该主题的令牌值

    ①是"点落偏了会静默变绿"的护栏(P3B 踩过: 断言像素前必须先 grab() 一帧);
    用 childAt 取该点最顶层控件 —— 只判"在不在 area 里"是拦不住的, 滚动区覆盖
    整个聊天区, 采样点落进气泡也会过。所以额外判"不被消息气泡盖住"。
    ②是 P3C-1c 的加强: 只断言"变了"时, 采样点量到的是**层叠结果** —— 删掉滚动区
    样式后它会透出中央渐变(照样随主题变), 逐行删除矩阵里那样是绿的。P3C-3 起输入
    行那几面的期望值还要按 alpha 合成(契约色是半透明白纱)。
    ③补的是头部三处文字色 + 字数统计 —— 都是"离屏无字体画不出来 / 底是 transparent"
    的面, 只能核对样式表; 期望值仍是推导值, 不是写死色号。
    ④(P3C-5)补"聊天区底"的**来源**: 它的像素值现在由中央渐变给(见
    _central_gradient_at), 而"值恰好相等"说明不了来源 —— 内联旧皮肤那块平底在
    深色档只差 2~3/通道。所以同时断结构: 滚动区零样式表 + 认领 #GlassScroll。
    """
    from src.gui import styles
    tk = styles.resolved_tokens()
    surfaces = _surfaces(win)       # 只算一次: 它内部要 grab() 整窗, 而且两次调用取的
                                    # 是两帧 —— 采样点必须来自同一帧
    # v3「台面」: 聊天区采样点不许漂进**输入行容器** —— 那是一条 bg_container 实底
    # 加一排行内控件, 落进去量到的绝不是聊天区底色。input/container 两个点本来就在
    # 输入行里(它们要量的正是输入行), 所以只对"聊天区底"这一项挡。
    _assert_points_clear_of(
        ctx, [(n, pt) for n, pt, _, _, _ in surfaces if n == "聊天区底"],
        _input_row_rect(win), "输入行容器")
    for name, (x, y), expect, widget, tol in surfaces:
        under = win.childAt(x, y)
        assert under is not None and (under is widget or widget.isAncestorOf(under)), \
            f"{ctx}: {name} 采样点 {x},{y} 没落在目标控件上(其上是 {under})"
        assert not _covered_by_bubble(under, win), \
            f"{ctx}: {name} 采样点 {x},{y} 被消息气泡盖住了 —— 量到的不是它自己的底"
        got = _px(win, x, y)
        want = expect(win)
        assert _max_channel_delta(got, want) <= tol, (
            f"{ctx}: {name} = {got}, 期望 {want}(当前令牌/主题推导), 容差 {tol}")

    for attr, token_name, label in _TEXT_SURFACES:
        sheet = getattr(win, attr).styleSheet()
        want = tk[token_name]
        assert want in sheet, (
            f"{ctx}: {label}({attr}) 的文字色没跟着主题刷新 —— "
            f"样式表里没有**令牌层**的 {token_name}={want}: {sheet!r}")

    # 聊天区底的**来源**(P3C-5): 那片像素现在是"透出来的中央渐变", 它的底由
    # #GlassScroll 契约给(从带样式表的祖先送到滚动区) —— 值对不对只是结果, 这里
    # 补断"是不是那个来源": 滚动区自己一旦挂上样式表, 它**声明了的**属性(如
    # background)就会以更近的 depth 压过契约那份(就近级联覆盖, **不是**"整棵子树
    # 被截断"——判别表见 test_smoke_glass.py::test_midlayer_stylesheet_is_near_
    # cascade_not_truncation), 聊天区底于是退回一块平底(浅色档差 6/通道)。
    scroll = win.chat_view.scroll
    assert scroll.objectName() == "GlassScroll", (
        f"{ctx}: 聊天区滚动区没认领 #GlassScroll(当前 {scroll.objectName()!r})—— "
        f"底不再由玻璃契约给")
    assert not scroll.styleSheet(), (
        f"{ctx}: 聊天区滚动区又挂了自己的样式表({len(scroll.styleSheet())} 字符)—— "
        f"聊天区底退回内联旧皮肤(它声明了的 background 就近压过契约那份)")

    # 字数统计(P3C-3): 颜色由**输入行容器**上的 #GlassInputHint 契约给, 控件自己
    # 零样式表 —— 核对契约声明值 == 当前令牌的 text_hint(旧代码是它自己挂样式表,
    # 且超限态还有一个写入者写死在 _update_char_count 里)
    m = re.search(r"#GlassInputHint \{([^}]*)\}",
                  win.chat_view.input_container.styleSheet())
    assert m and f"color: {tk['text_hint']}" in m.group(1), (
        f"{ctx}: 字数统计的文字色没跟着令牌刷新 —— 输入行容器的契约里没有"
        f" #GlassInputHint 的 text_hint={tk['text_hint']}: {m.group(1) if m else None!r}")


# 构造器 `_create_persona_header` 往 self 上挂的那七个名字。它**不读** self 的
# 这几个属性, 但会覆盖 —— 下面调它之前先存下来, 比完还原。
_HEADER_ATTRS = ("_header_avatar", "_header_name", "_header_style_badge",
                 "_header_desc", "_header_tagline", "_header_active_dot",
                 "_header_deco")


def test_persona_header_text_styles_come_from_one_source(main_window):
    """头部三条文字只有**一个来源** —— 构造期与刷新型不许各写一份(P5-B2)

    `_assert_surfaces_match_theme` 跑的是**刷新路径**(`_on_theme_switch` 之后),
    构造期那条(`_create_persona_header`)它碰不到 —— 而那正是本缺陷的形态: 同一段
    样式在这两处**逐字各写一份**, 改一处漏一处就是"切主题只换一半"(P3C-1e 给容器
    `#personaHeader` 做过同样的收口, 文字这三条当时漏了)。

    判据断的是"两条路径下发的是同一份", 不是"值等不等于某个色号" —— 后者两处都
    写对也能过, 两处都写错也能过。期望值现算 `get_persona_header_text_styles()`。

    变异: 把**任一条**路径的 setStyleSheet 换回内联字面量 → 本条红。
    """
    from src.gui import styles
    from src.gui.styles import PERSONA_HEADER_TEXT, get_persona_header_text_styles

    from PyQt6 import sip

    saved = {n: getattr(main_window, n, None) for n in _HEADER_ATTRS}
    # v3 的第三层: 状态条(`_status_strip`)挂在 `_header_layout` 的右缘, 由
    # `_attach_status_strip()` 追加 —— 而 `_create_persona_header()` 会**覆盖**
    # `self._header_layout` 指向一只没有父件的新 header。构造前不摘, 旧 header 连同
    # 挂在它布局里的状态条会被一起回收, 下一次 `_refresh_ambient_qss` 直接
    # `RuntimeError: wrapped C/C++ object of type QWidget has been deleted`。
    live_layout = main_window._header_layout
    strip = getattr(main_window, "_status_strip", None)
    if strip is not None and sip.isdeleted(strip):
        # 前面哪条用例把父件连坐删了 → 重建一根, 否则下面 setParent 就炸
        main_window._build_status_strip()
        strip = main_window._status_strip
    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)
            tok = styles.resolved_tokens()
            assert tok["mode"] == mode, "前置: 模式没切过去"

            # 真的构造器, 不是复制品。三点必须记着:
            # ① 它把三条控件挂在 **self** 上(返回的是那个容器 QWidget), 所以构造期
            #    那三条要从 main_window 上读;
            # ② 那个容器**没有父件** —— 不持有返回值, 函数一返回它就被回收, 连带把
            #    子件删掉(self._header_name 变成"已删除的包裹对象")。活窗口上它有
            #    父件(init_ui 里 addWidget), 所以只有直接调构造器时才看得到这一层;
            # ③ (v3) 它还会换掉 `_header_layout`, 状态条得先摘再挂回 —— 见上面。
            if strip is not None:
                strip.setParent(None)
                main_window._strip_attached = False
            kept_alive = main_window._create_persona_header()
            built = {role: getattr(main_window, f"_header_{role}").styleSheet()
                     for role, _key, _extra in PERSONA_HEADER_TEXT}
            assert kept_alive is not None      # 明确"持有"这件事, 别被优化掉
            # 立刻还原: 不还原的话下一轮 _on_theme_switch 会把样式刷到**孤儿**上,
            # 活着那三条读到的就还是上一档(断言会以"刷新型没跟上"的假象变红)。
            # `_header_layout` 一并还原, 再把状态条挂回**活** header 的右缘。
            for n, w in saved.items():
                setattr(main_window, n, w)
            main_window._header_layout = live_layout
            if strip is not None:
                main_window._attach_status_strip()

            want = get_persona_header_text_styles()
            for role, key, _extra in PERSONA_HEADER_TEXT:
                got_live = getattr(main_window, f"_header_{role}").styleSheet()
                assert built[role] == want[role], (
                    f"{mode}: 构造期下发的 {role} 样式 {built[role]!r} != 单出口的 "
                    f"{want[role]!r} —— 构造路径又自己写了一份字面量?")
                assert got_live == want[role], (
                    f"{mode}: 刷新型下发的 {role} 样式 {got_live!r} != 单出口的 "
                    f"{want[role]!r} —— 刷新路径又自己写了一份字面量?")
                assert tok[key] in built[role], (
                    f"{mode}: {role} 样式里没有令牌层的 {key}={tok[key]} —— "
                    f"{built[role]!r}")
    finally:
        for n, w in saved.items():
            setattr(main_window, n, w)
        main_window._header_layout = live_layout
        if strip is not None and not sip.isdeleted(strip):
            main_window._attach_status_strip()
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")


@pytest.mark.fast
def test_chat_area_follows_theme_switch(main_window):
    """切到浅色后, 各处必须跟着变且**变成该主题的令牌色** —— 否则就是半截皮

    用户实测报告: 切'浅紫白天'后聊天区仍是深色 #1a1035, 白气泡贴在深底上。
    根因是这些样式表在 chat_view 里**构造期下发一次就再也不刷新**, 而
    _propagate_theme() 从没碰过 chat_view(玻璃件跟得上是因为 apply_theme()
    会重排消息, 气泡是那时重建的)。

    两条断言各管一半: 期望色管"变成对的那个色", A/B 管"确实随主题动了"
    —— 只留 A/B 时, 采样点量到的是**层叠结果**, 删掉滚动区样式后它会透出中央
    渐变(照样随主题变)从而漏过(P3C-1c 的逐行删除矩阵实测)。
    """
    _assert_surfaces_match_theme(main_window, "深色基线")

    _pts0 = _pts(main_window)
    dark_chat = _px(main_window, *_pts0["chat"])
    dark_input = _px(main_window, *_pts0["input"])
    # v2: 同上, 避开 ↑ 竖笔 —— 采样点只要"在键上且跨主题稳定"即可
    _sc = _center(main_window, main_window.chat_view.send_btn)
    send_pt = (_sc[0] - 16, _sc[1] + 10)
    dark_send = _px(main_window, *send_pt)
    # 三个采样点在深色下必须是三种不同的像素, 否则"三条断言"其实只测了一件事
    assert len({dark_chat, dark_input, dark_send}) == 3, \
        f"三个采样点落在同一块底上: {dark_chat}/{dark_input}/{dark_send}"

    main_window.settings_panel._theme_combo.setCurrentIndex(1)   # 走真实信号链
    _pump(main_window)

    assert _px(main_window, *CHAT_PT) != dark_chat, \
        f"聊天区底没跟随主题(仍是 {dark_chat})"
    assert _px(main_window, *INPUT_PT) != dark_input, \
        f"输入行没跟随主题(仍是 {dark_input})"

    # v3 的发送键取 `bubble_me_stops[0]`(**角色色**实心), 不跟主题轴 —— 深浅两档对
    # 普瑞赛斯是同一个 #6a48c8, 所以 v2 那句"切主题后必须换色"在 v3 下必然假红。
    # 换成它真正的轴: 切**角色**必须重发(样式表在构造期下发, 漏刷新就停在旧角色色)。
    # 主题轴那一半没丢 —— 上面 `_assert_surfaces_match_theme("切浅色后")` 断的是
    # "发送键 == 当档令牌的角色色实心", 两档各跑一次。
    from src.gui import styles as _styles
    main_window._update_persona_ui("流萤")
    _pump(main_window)
    flare_solid = _styles.resolved_tokens()["bubble_me_stops"][0]
    got_send = _px(main_window, *send_pt)
    assert got_send != dark_send, (
        f"切角色后发送键没重发(仍是 {dark_send}) —— #GlassSendBtn 的表在构造期下发, "
        f"角色漏斗漏了它")
    assert _max_channel_delta(got_send, flare_solid) <= 2, (
        f"切角色后发送键 {got_send} != 当前角色色实心 {flare_solid}")
    main_window._update_persona_ui("银狼")       # 归位(与本文件其它用例同一习惯)
    _pump(main_window)
    # 变更之后还必须等于**浅色主题的期望色**(不是"变了就行")
    _assert_surfaces_match_theme(main_window, "切浅色后")


@pytest.mark.fast
def test_theme_switch_round_trips(main_window):
    """浅 → 深必须完整回去 —— 修的是"切换时重发", 不是"单向写死"

    用户报的是深→浅半截皮; 反向如果也坏就是另一条 bug(值被单向覆盖)。
    这条同时钉住"每次切换都按**当前**令牌重新出图", 而不只是"变过一次颜色"。
    """
    # v3: `_graph_canvas` 已是 `_NullCanvas`(0×0、隐藏), 没有星图可动 —— 下面三句现在
    # 只剩"把状态钉死"的意义(空实现, 无害), 保留是为了这条用例的确定性口径不变。
    # v2 的原由(留档): 聊天柱各面的底 = scrim 之后的**活星图**, 页内 rAF 动效(整图呼吸/
    # Lissajous 21~42s)会让同一样点在两轮采样间漂几个灰阶, 15s 生长节拍还会添新节点。
    # 测"切主题回到原样"先把两个变量分开: ①定时器停(不添节点)
    # ②画布冻结(rAF 停) + **每轮采样前 refresh() 把布局重置回确定性基位**
    # (applyFull 走 SVG DOM 立即落位, 不依赖 rAF) —— 三轮采到的都是同一张
    # 静态图, 严格相等语义照旧成立; 活星图本身的呼吸由 set_running 恢复后继续。
    main_window._graph_canvas.set_running(False)
    main_window._status_timer.stop()
    try:
        main_window._graph_canvas.refresh()
        _pump(main_window)
        _assert_surfaces_match_theme(main_window, "深色基线")
        dark = _sample_all(main_window)

        main_window.settings_panel._theme_combo.setCurrentIndex(1)
        _pump(main_window)
        light = _sample_all(main_window)
        assert light != dark, f"切浅色后所有采样点都没变: {light}"

        main_window.settings_panel._theme_combo.setCurrentIndex(0)
        _pump(main_window)
        main_window._graph_canvas.refresh()
        _pump(main_window)
        back = _sample_all(main_window)
        # 五层半透明(渐变←scrim←柱玻璃←容器←键)的栅格舍入随**绘制次序**微差
        # (首绘与切回重绘路径不同, 实测最坏 Δ5) —— "回到原样"按每面登记的
        # 容差判(与 _assert_surfaces_match_theme 同一口径), 严格相等是旧单层时代的口径
        info = _surfaces(main_window)
        bad = []
        for i, (d, b) in enumerate(zip(dark, back)):
            if d == b:
                continue
            tol = info[i][4] if i < len(info) else 2
            if max(abs(int(d[k:k+2], 16) - int(b[k:k+2], 16))
                   for k in (1, 3, 5)) > tol:
                name = info[i][0] if i < len(info) else f"#{i}"
                bad.append(f"{name} {d}→{b} (Δ>容差{tol})")
        assert not bad, f"浅 → 深没回到原样: {bad} 深={dark} 浅={light} 回={back}"
    finally:
        main_window._status_timer.start()
        main_window._graph_canvas.set_running(True)


def test_font_size_change_reaches_the_input_row(main_window):
    """改用户字号后输入行的字号必须跟着变 —— 与气泡同一个"随用户缩放"口径

    P3C-3c 补的那一行: `ui.font_size` 分支原先只 clear+load(重建消息) —— 气泡跟着
    变, 而输入行的契约是**按当时的字号烘出来的**, 不重发就停在旧字号(改前也是烘死
    的, 不是回归, 但契约已把"随用户缩放"写成口径, 只剩一半就是口径没落地)。

    走真实信号链: _font_spin.valueChanged → apply_font_size → config_changed →
    _on_config_changed → chat_view.refresh_theme() → 契约重出 → QSS 的 font-size
    在 polish 时落到控件字体上(与气泡那条同一机制)。
    """
    from src.gui import styles
    from src.gui.design_tokens import FONT_SIZES
    cv = main_window.chat_view
    spin = main_window.settings_panel._font_spin
    try:
        base0 = styles.get_base_font_size()
        assert cv.send_btn.font().pixelSize() == styles.chat_font_px(FONT_SIZES["sub"]), \
            f"前置: 起始字号就不一致(base={base0})"

        spin.setValue(19)                      # 走真实控件 + 真实信号链
        _pump(main_window)
        assert styles.get_base_font_size() == 19, "字号没进 styles(信号链断了)"
        want = styles.chat_font_px(FONT_SIZES["sub"])
        assert want == 19, f"sub 档在 base=19 下应为 19px, 实际 {want}"
        got = cv.send_btn.font().pixelSize()
        assert got == want, \
            f"改字号后发送键停在 {got}px(期望 {want}px) —— 输入行没重出契约"
        hint = cv.char_count.font().pixelSize()
        assert hint == styles.chat_font_px(FONT_SIZES["hint"]), \
            f"字数统计没跟上字号: {hint}px"
    finally:
        spin.setValue(13)
        _pump(main_window)


def test_icon_keys_hover_is_token_derived(main_window):
    """⋯/◇ 的 hover 底 = bg_hover 令牌铺在**输入行容器**上 —— 像素级

    为什么要落在真主窗口这个文件里(而不是裸 ChatView 的 test_chat_glass):
    裸 ChatView 没有聊天区深底(抓帧初始化成调色板 Window 色 #efefef), 令牌色的
    alpha 合成在浅底上被压平(逐通道差 ≈1/255), 断不出确定性差异; 真主窗口上
    v3 的常态/hover 是 `transparent` → `bg_hover` 的**实底切换**, 差距是整块面。

    v3 口径: `#GlassIconBtn` 常态 `background: transparent`(只透出
    `#inputContainer` 的 `bg_container`), `:hover` 才铺 `bg_hover` —— v2 那层
    "bg_card 白纱常驻 + hover 再加一层"没了。所以这里断的是:
    ① 常态像素 == 容器底(按钮自己没偷偷铺底色); ② hover 确实翻动了;
    ③ hover 像素 == `bg_hover` 压在容器底上(即"取的是令牌, 不是写死的色")。

    hover 靠 `_pointer_hover` 走**真指针**: Qt6 起合成 Enter 事件推不动 QSS 的
    :hover(见该 helper 的注释)。
    """
    from src.gui import styles
    tk = styles.resolved_tokens()
    cv = main_window.chat_view
    bad = []
    def _key_backdrop(x, y):
        # 键下的真实底 = 输入行容器(bg_container 实色)压在聊天区底上。v3 里
        # bg_container 不透明, 逐键按 x 算只是为了让调用点与 _surfaces 同形,
        # 数值上整行相同(没有 v2 的 scrim 横向渐变了)。
        return _composite_over(tk["bg_container"],
                               _chat_base(main_window, x, y))

    for name, btn in (("⋯菜单键", cv.tool_menu_btn), ("图片键", cv.image_btn)):
        # 采样点走**净空**(字形压在几何中心上, 见 `_pad_pt`)。
        x, y = _pad_pt(main_window, btn)
        base = _px(main_window, x, y)
        with _pointer_hover(main_window, btn):
            _pump(main_window)
            hover = _px(main_window, x, y)
        _pump(main_window)
        backdrop = _key_backdrop(x, y)
        want_base = backdrop
        want_hover = _composite_over(tk["bg_hover"], backdrop)
        if _max_channel_delta(base, want_base) > 5:
            bad.append(f"{name} 常态 {base} != 容器底 {want_base}"
                       f"(v3: #GlassIconBtn 常态 transparent)")
        if hover == base:
            bad.append(f"{name} 的指针进到按钮上也没翻动 :hover(本用例失去意义)")
        if _max_channel_delta(hover, want_hover) > 5:
            bad.append(f"{name} hover {hover} != bg_hover 压在容器底 "
                       f"{backdrop} 上的 {want_hover}")
    assert not bad, "; ".join(bad)


def test_titlebar_button_hover_fill_follows_the_token_layer(main_window):
    """标题栏三只键的 hover **填充**由令牌层给 —— v3: ⚙/— 是半透明 text_primary, × 是实心 error

    (v2 的配方是三只都走 `color_alpha(色, 10)`; 台面重做把 × 改成实色错误色 ——
    "危险动作不做 alpha 合成"是新的口径, 不是把旧数值调一调。)

    P4-3 之后条上那几件的色才由 get_titlebar_style() 从条下发; 改前它们各挂内联表,
    色是旧 Theme 的霓虹常量(与角色无关, 切角色永远不变)。

    **为什么必须落像素, 而不是"断 QSS 字符串"就够了** —— 质量审查实测三条能全绿蒙
    过去的变异: 整条删掉 `#titleBarMin:hover` 规则、把 ⚙ 的 hover `background` 换成
    transparent、把三只键的基色一起改红。断字符串只看得见声明, 看不见这些。
    也不接受"离屏造不出 hover"这个理由: 走真指针 `_pointer_hover` 在本平台**是**
    稳定可复现的, 实测连测三次像素完全一致。唯一让步是 hover 的**字形墨色** ——
    `:hover` 的 `color` 不写进调色板(实测进/出前后 ButtonText 完全相同), 那半面留在
    test_smoke_glass::titlebar_accented_widgets_have_no_inline_sheet 里断字符串。

    ⚠️ Qt6 口径: 合成 Enter 事件不再驱动 QSS 的 :hover(六种组合实测全无效), 所以
    这里改成 `QTest.mouseMove` 走真指针 —— 见 `_pointer_hover` 的注释。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QPushButton

    from src.gui import styles

    _pump(main_window)
    bad = []
    for idx, mode in ((0, "night"), (1, "day")):
        main_window.settings_panel._theme_combo.setCurrentIndex(idx)   # 走真实信号链
        _pump(main_window)
        tk = styles.resolved_tokens()
        # v3 的配方(theme_v3.titlebar_qss): ⚙/— 的 hover 填充 = color_alpha(
        # text_primary, 16) 压在条底; × 是**实心 error**(危险动作不做 alpha 合成)。
        # 旧期望(primary / text_secondary / error 各 alpha 10)是 v2 的层叠法 —— 那时
        # 三只键的 hover 都是"半透明色压条底", v3 只留下一个, 另一只改成实色。
        for obj_name, key, alpha in (("titleBarSettings", "text_primary", 16),
                                     ("titleBarMin", "text_primary", 16),
                                     ("titleBarClose", "error", None)):
            btn = main_window._titlebar.findChild(QPushButton, obj_name)
            if btn is None:
                bad.append(f"{mode}: 标题栏里没有 {obj_name}")
                continue
            tl = btn.mapTo(main_window, QPoint(0, 0))
            x, y = tl.x() + btn.width() // 2, tl.y() + 3   # 偏上 3px: 避开字形
            bar_bg = _bar_fill(main_window, y)             # 纱压出来的**像素**, 不是纱本身
            base = _px(main_window, x, y)
            with _pointer_hover(main_window, btn):
                _pump(main_window)
                hover = _px(main_window, x, y)
            _pump(main_window)
            if alpha is None:
                want = tk[key]                      # 实心: 不做 alpha 合成
                how = f"令牌 {key} 的实心"
            else:
                want = _composite_over_int_alpha(tk[key], bar_bg, alpha)
                how = f"令牌 {key} 的 color_alpha(…, {alpha}) 压在条底 {bar_bg} 上"
            if hover == base:
                bad.append(f"{mode}/{obj_name} 的指针进到按钮上也没翻动 :hover"
                           f"(本用例失去意义)")
            elif _max_channel_delta(hover, want) > 2:
                bad.append(f"{mode}/{obj_name} hover {hover} != {how} 的 {want}")
    main_window.settings_panel._theme_combo.setCurrentIndex(0)        # 归位
    _pump(main_window)
    assert not bad, "; ".join(bad)


@pytest.mark.fast
def test_input_row_follows_the_persona(main_window):
    """切角色后输入行必须跟着换色 —— 发送键是**角色色实心**(spec §4.1)

    P3C-3 之前发送键是霓虹青渐变(与角色无关), "切角色它不动"看不出来; 换成
    #GlassSendBtn 之后它必须等于当前令牌的 primary —— 而那份契约是 refresh_theme()
    按**当时的令牌**烘出来的: 谁在切角色时忘了重发, 这里就红。

    实测(离屏, 修复前): 启动时角色已经是普瑞赛斯(会话/配置决定), 发送键却停在
    构造期那份银狼紫 #6f7bff —— 与 Rail/抽屉"构造期烘死"是同一个病(P2-3c 修过
    Rail, P3C-3 修这里)。
    """
    from src.gui import styles
    cv = main_window.chat_view

    def send_px():
        # v2 字体栈(JetBrains Mono 注册生效)后, ↑ 的竖笔恰好压过按钮几何中心
        # (Cascadia 时代中心是空心), 采样点挪到按钮内左下净空区 —— 仍在键上、
        # 避开字形, 断的依旧是"键底 = 角色色"这件事本身
        cx, cy = _center(main_window, cv.send_btn)
        return _px(main_window, cx - 16, cy + 10)

    def assert_is_current_accent(ctx):
        # v3 `#GlassSendBtn { background: _solid(t) }`, `_solid(t)` = 角色色暗端
        # `bubble_me_stops[0]` —— 不再是 primary。断言口径不变(发送键 = 当前角色色
        # 的实心填充), 变的只是这份"角色色"在令牌里的键名。
        want = styles.resolved_tokens()["bubble_me_stops"][0]
        got = send_px()
        assert _max_channel_delta(got, want) <= 2, (
            f"{ctx}: 发送键 {got} != 当前角色色实心 {want}"
            f"(当前角色 {styles.get_persona_accent()})")

    # 启动路径: 这一条同时钉住"角色是从会话/配置来的"这个前提 —— 若沙箱里角色
    # 恰好等于构造期那份, 本用例就失去意义(下面那条交叉断言会替它报出来)
    startup_accent = styles.get_persona_accent()
    assert_is_current_accent(f"启动后(角色={startup_accent})")
    startup_px = send_px()

    main_window._update_persona_ui("流萤")   # 切角色路径的权威刷新函数
    _pump(main_window)
    assert styles.get_persona_accent() == "flare", "切角色没进令牌层, 本用例失去意义"
    assert_is_current_accent("切到流萤后")
    assert send_px() != startup_px, \
        "切角色前后发送键像素没变 —— 采样点或断言失去意义"

    main_window._update_persona_ui("银狼")
    _pump(main_window)
    assert_is_current_accent("切回银狼后")


@pytest.mark.fast
def test_startup_honors_saved_light_theme(light_config_window):
    """存过浅色的用户重启 App 后不能还是半截深色皮 —— 启动路径的刷新入口

    根因(规格审查探针实测, 与"切换路径"同因同症): 进程启动时令牌层是 night
    (styles.py:212 的 `_current = THEME_NIGHT`, main.py 全程不调 set_theme), 而
    MainWindow.__init__ 的次序是 init_ui()(各面按 **night** 烘死) → 之后
    :105 才 apply_theme() → set_theme("day")。apply_theme() 若不重发样式表,
    ui.theme=light 的用户启动后就是半截深色皮, 要手动切一次主题才正常。

    三批面各自有实测证据(离屏整窗像素, 配置=light):
      聊天区底/输入行/发送键  #1a1035 / #221840 / #00d0e7  → P3C-1b 修
      标题栏(y=20)/角色头部(y=83)  #1c1230 为深色 ---  → P3C-1c 修
      (图标栏/设置面板/抽屉实测本来就正常 —— 见 P3C-1c 报告里的 A/B 数据)

    断言口径: **自校准**, 不写死色号 —— 同一用例里把主题切到 night 取一次深色
    参照、再切回 light 取一次浅色参照(手动路径是已知能修好的那条), 然后断言
    "启动快照 == 浅色参照快照"; 外加 _assert_surfaces_match_theme 断言启动那一刻
    每个面就**等于浅色主题的令牌色**(不是"不等于深色"这种弱条件)。
    """
    # 启动即必须已经是浅色 —— 直接按令牌色断, 不依赖后面的参照
    _assert_surfaces_match_theme(light_config_window, "启动后(配置=light)")
    startup = _sample_all(light_config_window)

    light_config_window.settings_panel._theme_combo.setCurrentIndex(0)   # → night
    _pump(light_config_window)
    dark_ref = _sample_all(light_config_window)

    light_config_window.settings_panel._theme_combo.setCurrentIndex(1)   # → light
    _pump(light_config_window)
    light_ref = _sample_all(light_config_window)

    assert light_ref != dark_ref, \
        f"参照没跟着主题变, 这条用例失去意义: {light_ref}"
    assert startup != dark_ref, (
        f"启动后拿到的是深色: {startup} —— settings.json 里写着 ui.theme=light, "
        f"说明启动路径没刷新(init_ui 早于 apply_theme)")
    assert startup == light_ref, (
        f"启动值与手动切到浅色后的参照不一致:\n  启动={startup}\n  参照={light_ref}"
        f"\n—— 重启后要手动切一次主题才正常, 正是用户报的那个半截皮")


# ══════════════════════════════════════════════════════════
def test_wechat_is_absent_from_desktop_startup(main_window):
    from PyQt6.QtWidgets import QLabel
    assert not hasattr(main_window, "_wechat_ctrl")
    assert not hasattr(main_window, "_auto_start_wechat")
    assert not hasattr(main_window.chat_view, "wechat_btn")
    assert main_window.findChild(QLabel, "titleBarWechat") is None


def _strip_comments(s, style):
    """抽符号前先去掉注释。

    复核实测 A4/A5: 源码或契约文件的**注释**里出现 `_set_state("ghost")` /
    `[wxState="idle"]`, 两侧的符号集合都会被污染成**假警报** —— 而在契约文件里
    写一句"idle 为什么豁免"是好习惯, 不该被门禁惩罚。
    Python 那支只在 `#` 前是空白时才算注释, 所以不会碰 `"#ff0000"` 这种字面量。
    """
    if style == "qss":
        return re.sub(r"/\*.*?\*/", "", s, flags=re.S)
    return re.sub(r"(?m)(?<=\s)#[^\n]*", "", s)


def _py_code_only(src):
    """Python 源码 → **注释**换成等长空白(行号/列位不动), **字符串原样保留**

    为什么不复用上面的 `_strip_comments(s, "py")`: 那条把"`#` 前是空白"当注释
    开头, 于是字符串里的 `background: #ff0000`(**冒号后正好一个空格**)会被整段
    吃掉 —— 而"色号写在 styleSheet 字符串里"恰是颜色门禁最该抓的形态。
    """
    import io
    import tokenize
    lines = src.splitlines()
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type != tokenize.COMMENT:
            continue
        (r0, c0), (r1, c1) = tok.start, tok.end
        ln = lines[r0 - 1]
        lines[r0 - 1] = ln[:c0] + " " * (c1 - c0) + ln[c1:]
    return "\n".join(lines)



def test_wechat_status_table_covers_every_status_the_bot_emits():
    """控制器的状态表必须**穷尽** bot 真正会发的那几个 status —— 结构化枚举

    为什么单独来一条: P4-3 我在"唯一出口/都迁移了"这类断言上栽过两次, 两次都是
    **范围没枚举全**。所以这里不写"我认为 status 有几个", 而是去 wechat_bot.py 的
    源码里把 `_notify("xxx"` 全抓出来, 与控制器那张表求集合相等 —— 以后 bot 加了
    新状态而控制器没跟上, 这条先红, 而不是等用户看见一个没上色的标签。
    """
    import re
    from pathlib import Path
    from src.gui.wechat_controller import WeChatController

    bot_src = (Path(__file__).resolve().parents[1]
               / "src" / "services" / "wechat_bot.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'_notify\(\s*"([a-z_]+)"', bot_src))
    assert emitted, "没从 wechat_bot.py 抓到任何 _notify 状态 —— 正则失效了, 别当绿"
    handled = set(WeChatController._STATUS)
    assert emitted == handled, (
        f"bot 发的状态与控制器处理的对不上:\n"
        f"  bot 发了但控制器没处理: {sorted(emitted - handled)}\n"
        f"  控制器处理了但 bot 不发: {sorted(handled - emitted)}")


def test_wechat_controller_writes_no_color_literals():
    """wechat_controller.py 里**一个颜色字面量都不许有** —— 源码级不变量

    模块 docstring 就是这么承诺的("一个颜色字面量都不写")。这条与像素门禁互补:
    像素断"这次渲染对不对", 这条断"以后没人偷偷塞回去"。注释里提到色号也算 ——
    那正是上一版 9 处硬编码的藏身处。
    """
    import re
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1]
           / "src" / "gui" / "wechat_controller.py").read_text(encoding="utf-8")
    hits = [(i, ln.strip()) for i, ln in enumerate(src.splitlines(), 1)
            if re.search(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b", ln)]
    assert not hits, "wechat_controller.py 里出现颜色字面量了:\n  " + "\n  ".join(
        f"{i}: {ln}" for i, ln in hits)


def test_settings_panel_writes_no_color_literals():
    """设置页(试点页)**自己不下发任何颜色字面量** —— 色一律走令牌层

    来处: spec §2.2 原文要求「试点页 grep 校验」。2026-09-15 收窄时实测**这条门禁
    并不存在**(现有 4 条颜色扫描各扫单文件: chat_view / wechat_controller /
    memory_view), 设置页当天无残留 —— 但那是**巧合, 不是被守住的状态**。

    ⚠️ 口径: 判据是"**下发了什么**", 不是"文件里出现过什么字" ⇒ 先剥注释再扫;
    355 行那句"调色板 Window 色(#efefef…)"是解释性注释, 不该被门禁惩罚。
    ⚠️ 剥注释走 `_py_code_only`(tokenize), 不走 `_strip_comments(s, "py")` 那条
    正则 —— 它会把字符串里的 `background: #ff0000` 当注释吃掉。区分度自检见末尾。

    变异: 往 settings_panel.py 的**代码**里塞一条
    `setStyleSheet("…; color: #ff0000;")` ⇒ 红; 塞进**注释** ⇒ 仍绿(口径本身)。
    """
    import re
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1]
           / "src" / "gui" / "settings_panel.py").read_text(encoding="utf-8")
    # 三种写法都要抓(与上面那条 wechat 门禁同一张正则): #hex / rgb()·hsl() 家族
    LIT = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|\bhs[vla]a?\([^)]*\)")

    hit = [(i, ln.strip())
           for i, ln in enumerate(_py_code_only(src).splitlines(), 1)
           if LIT.search(ln)]
    assert not hit, ("settings_panel.py 里出现颜色字面量了(色必须走令牌层):\n  "
                     + "\n  ".join(f"{i}: {ln}" for i, ln in hit))

    # 自检(判据有区分度): 同一条判据 —— 字符串里的色号必须抓到, 注释里的必须放过
    probe = ('        self.setStyleSheet("color: #ff0000;")\n'
             '        # 注释里提一句 #00ff00 不该挨罚\n')
    got = [ln for ln in _py_code_only(probe).splitlines() if LIT.search(ln)]
    assert len(got) == 1 and "#ff0000" in got[0], (
        f"判据没有区分度: 字符串里的色号该抓、注释里的该放 —— 实测 {got}")


def test_settings_panel_puts_its_hints_in_the_contract(main_window, qapp):
    """设置面板的提示文字走**契约**, 面板根以外不再有内联表（#8 前半）

    来处: 待裁决 #8（裸选择器大扫除）的**前半** —— 只做设置面板这两处。修前现场
    （真主窗口量过）:
      · `_add_form_row` 造的每条提示: objectName 是 `settingHint`（**非契约名**），色由
        `apply_theme()` 逐只 `setStyleSheet(f"color: {text_secondary}; …")` 现挂；
      · GPU 行那个纯几何容器: `setStyleSheet("background: transparent;")`。
    裸声明**在本控件子树内等价于 `*{…}`**（本仓既成口径），而设置面板是**嵌真实子控件**
    的容器（不属于 NeonBadge 那类"叶子像素件"的豁免）⇒ 落在"禁止"那一侧。修法: 提示改名
    **`GlassSettingHint`** 进 `OBJECT_NAMES`、色改由 `glass_qss` 下发；几何容器那条删掉。

    ⚠️ **范围划清**: 面板整棵子树里**另有 26 个**内联表（角色卡 `#PersonaCard`、抽屉件、
    几个带色 QLabel…），它们在 #8 **后半**（61 处）的账上、**不在本批** ⇒ 判据不能写成
    "整棵子树零内联表" —— 那会在本批范围外的地方红，等于把别人的账算到自己头上。

    判据（四条，各挡一种"又长回来"的路径）:
      ① **源级**: `settings_panel.py` 的**代码**里不许再出现 `setStyleSheet`（剥注释后；
         口径是"**下发了什么**"、不是"文件里出现过什么字" —— 90 行那句解释性注释留档
         不算违规）。挡的是"从本文件再挂一张表"。
      ② **旧名绝迹 / 新名在册且干净**: 面板子树里 `settingHint` 必须 0 个；
         `GlassSettingHint` 至少 1 个（自检: 空集会让本条退化成空断言），且它们自身表为空
         —— 契约件的属性只许一个写入者，谁再挂一张就是形同虚设。
      ③ **契约真在**: 面板根拿到的表里有 `#GlassSettingHint` 规则、色 =
         `tok['text_secondary']` —— 只断①②的话，把契约规则删掉（提示全退回默认黑）照样绿。
      ④ **那两处现场之一**: GPU 行容器（`_gpu_slider` 的父）自身表为空 —— 与 ① 同一
         属性的两道（① 挡**本文件**再挂、④ 挡**别处**挂）。
         ⚠️ **如实登记**: 单个变异打不响 ④（往本文件塞回那张表时 ① 恒先红；而 GPU 行
         容器是 `_add_form_row` 里的局部变量、没有对外引用，「别处挂」这条路径目前不
         存在）—— 不当成「已被守住」。**同类已证能单独打红的是 ② 的脏表判据**: 变异
         M7 让 `glass_decor.apply_glass` 给提示挂表（源级 ① 保持绿）⇒ ② 红在「6 个
         GlassSettingHint 自带内联表」上。

    为什么必须**先 `apply_theme()`**: 修前那两张表正是它现挂的 —— 不跑它，控件上一张表
    都没有 ⇒ ①④ 在**修前也是绿的**，这条门禁就成了摆设（本仓的老坑: 门禁自己不叫醒
    被测代码，就只测了"没跑的代码"）。
    """
    import re
    from pathlib import Path

    from PyQt6.QtWidgets import QWidget

    from src.gui import styles
    from src.gui.glass_decor import OBJECT_NAMES

    panel = main_window.settings_panel
    panel.apply_theme()          # ⚠️ 见上: 修前那两张表就是这里挂的

    # ① 源级
    src = (Path(__file__).resolve().parents[1]
           / "src" / "gui" / "settings_panel.py").read_text(encoding="utf-8")
    hits = [(i, ln.strip()) for i, ln in enumerate(_py_code_only(src).splitlines(), 1)
            if "setStyleSheet" in ln]
    assert not hits, ("settings_panel.py 的代码里又出现 setStyleSheet 了"
                      "（色/底都该走契约）:\n  " + "\n  ".join(f"{i}: {ln}" for i, ln in hits))

    # ② 旧名绝迹 / 新名在册且干净
    old = [w for w in panel.findChildren(QWidget) if w.objectName() == "settingHint"]
    new = [w for w in panel.findChildren(QWidget) if w.objectName() == "GlassSettingHint"]
    assert not old, f"面板里还有 {len(old)} 个旧名 settingHint 的控件（没进契约）"
    assert new, ("自检: 面板里一个 GlassSettingHint 都没找到 ⇒ 本条后面全是空断言"
                 "（修前就是这个状态）")
    dirty = [w for w in new if w.styleSheet().strip()]
    assert not dirty, (f"{len(dirty)} 个 GlassSettingHint 自带内联表（契约件的属性只许"
                       f"一个写入者）: {dirty[0].styleSheet()!r}")
    assert "GlassSettingHint" in OBJECT_NAMES, \
        "契约表 OBJECT_NAMES 里没有 GlassSettingHint（名字没在册就没人保证它被下发）"

    # ③ 契约真在（且色对得上令牌）
    tok = styles.resolved_tokens()
    m = re.search(r"#GlassSettingHint\s*\{([^}]*)\}", panel.styleSheet())
    assert m, "面板根的表里没有 #GlassSettingHint 规则（提示会退回默认墨色）"
    assert f"color: {tok['text_secondary']}" in m.group(1), (
        f"#GlassSettingHint 的色不是 text_secondary({tok['text_secondary']}): {m.group(1)!r}")

    # ④ GPU 行那个几何容器
    gpu_w = panel._gpu_slider.parentWidget()
    assert gpu_w is not None and gpu_w is not panel, "前提失效: 拿不到 GPU 行容器"
    assert not gpu_w.styleSheet().strip(), \
        f"GPU 行容器又挂上内联表了: {gpu_w.styleSheet()!r}"


def test_badge_ink_stays_inside_its_box_at_every_font_size(main_window, qapp):
    """徽章(NeonBadge)的文字**真墨迹**必须塞得进它的盒子 —— 字号 10~24 全档

    来处: 待裁决 #6 —— 规格里记着"字号拨大后降部会被切"。**逐档实测(真字体)之后
    这句话要分两半说**, 两半都记在下面, 别互相顶替。

    实测(盒子 `setFixedHeight(22)` + `border 1px` + `padding: 2px 10px` ⇒ 可用 16px;
    徽章**真实内容就是角色名**(中文, 最长是普瑞赛斯的"文明终末守护者"):
      · **windows 平台(用户真跑的那个)**: base 24(上界)时最长角色名墨迹 **16px**,
        `jg`(ASCII 降部最深)14px, `v4` 11px ⇒ **全档都不越界 —— 但余量为 0**:
        16 ≤ 16 恰好贴线。所以"降部会被切"在真平台**不成立**(用户裁决"产品不动"),
        可它离成立只差 1px, 这条门禁守的就是那 1px。
      · **离屏平台(本套件跑的那个)**: 同一个 base 24、同一个角色名, 墨迹量到 **19px**
        (> 可用 16)。**这不是缺陷, 是平台差**: 离屏下家族解析落到回退串(缓存空集)、
        中文走我挂进来的那支 CJK 字体, 与 windows 的回退链不是同一条 —— 两平台差
        1~3px(见 docstring 末尾的对照表)。⇒ **绝对像素**这条口径在离屏上是**假红**
        (反过来说, 谁要是只在离屏上量一次就下结论, 会得出"中文被切了"的错判)。

    ⚠️ **离屏平台一个字体都没有**(`tightBoundingRect` 会退化成 pixelSize、desc=0,
    量出来的一切都是假的, 而且**假绿假红都可能**) ⇒ 本条自带真字体:
    `cour.ttf`(ASCII 那支) + `msyh.ttc`(中文回退), `finally` 里
    `removeApplicationFont` 摘掉(实测可逆, 摘掉后度量回到退化值)。
    ⚠️ 家族缓存 `styles._FAMILIES` 必须在**挂字体之前**先捂热 —— 离屏下它缓存的是
    **空集**, 顺序反了这一整个会话的家族解析都会偏。`main_window` fixture 已经建过
    控件 ⇒ 本条拿到手时缓存已是热的。

    判据(分两层, 平台口径不同, 各有各的理由):
      ① **硬判据**(对**全部**样本): 墨迹 ≤ **盒子高** + 平台容差 —— 越过盒子就是真的
         被切, 与"回退到哪支字体"无关。v3 的盒高收到 18(`NeonBadge.setFixedHeight(18)`):
         windows 16 ≤ 18(余量 2), 离屏 19 > 18 —— 但那是回退链多出来的 1~3px, 判成
         "裁切"就是拿平台差当缺陷。所以**离屏放 3px 容差**(19 ≤ 21), **windows 仍是 0**;
         容差不白给: 盒高改小、或字号跟着 base 放大到 21+, 两个平台都红。
         ⚠️ **对 ASCII 而言 ② 蕴含 ①**(可用高 ≤ 盒子高 ⇒ ② 必先红), 所以 ① 真正
         承重的是**中文样本**。
         ⚠️ 但**如实登记**: 在**当前这组判据**下 ① 打不响 —— 想让 ① 先红需要
         "ASCII 放得下、中文放不下", 而 ASCII 最深的 `jg` 墨迹(15) < 中文(19)、
         可用高又恒 ≤ 盒子高 ⇒ ② 永远先红(已逐条推过, 不是没试)。留着的理由:
         ① 是**中文这一类**唯一的底线 —— 谁要把 ② 的取样范围挪走或改口径, 中文
         就只剩它挡着。**不当成"已被守住"**, 也别因为"打不响"就删。
      ② **设计判据**(只对 **ASCII** 样本): 墨迹 ≤ **可用高**(盒子 − 2×边框 − 2×上下
         padding) —— 即"不许吃掉 padding 去贴边框"。中文样本不参与这条: 离屏下它量
         出来的数偏高(见上), 拿它判会红; 而它的真值(windows, 16 ≤ 16)已经写在上面。
      ③ **真窗口那两个徽章**(`findChildren`): 它们**带着调用点的配置**(高度/字号/
         padding 只要是调用点改的就都不在本类默认值里), 所以单独走一遍硬判据; 自带
         **非空 + 有文字 + 非退化**三重自检(空集会让本条静默变成零次断言)。
      ④ **退化自检**(全条的地基, 两条): `descent() > 0`(字体真挂上了吗) + 墨迹随
         字号长高。为什么是 `descent`(实测出来的签名, 不是猜的): 离屏零字体时 Qt
         给的是 `desc=0`、`fm.height() == pixelSize`、**单字墨迹 = pixelSize ×
         pixelSize**(px=9 时 'v' 量到 9x9); 挂了真字体则是 `desc=2~5`、
         `fm.height() > pixelSize`、'v' 量到 5x4。
         ⚠️ 变异 M5(把挂字体那行改成 `fid = 0`)逼出来一条**被否掉的候选**:
         "不同长度的串必须量出不同宽度"**分辨不出** —— 退化态的宽度是 `字符数 ×
         pixelSize`('v4' 18px / 7 字中文 63px), 两个串本来就不等, 那条地板在退化
         态下照样绿。
    """
    import re
    from PyQt6.QtGui import QFontDatabase, QFontMetrics
    from src.gui import styles
    from src.gui.design_tokens import DESIGN_BASE_PX
    from src.gui.sw_decor import NeonBadge

    ASCII = ("v4", "jg")                    # v4 = 标题栏那枚真内容; jg = 降部最深
    CJK = ("黑客少女", "文明终末守护者")      # 真角色名(4 字档与 7 字档)
    FONTS = ("C:/Windows/Fonts/cour.ttf", "C:/Windows/Fonts/msyh.ttc")
    for f in FONTS:
        assert os.path.exists(f), (
            f"量真墨迹需要盘上字体, 缺 {f} —— 离屏平台**一个字体都没有**, 不挂字体的话"
            f"tightBoundingRect 会退化成 pixelSize, 本条会假绿(或假红)")

    styles._get_families()        # ⚠️ 必须先捂热缓存, 再挂字体(顺序反了会污染整会话)

    from PyQt6.QtWidgets import QApplication
    # v3 把徽章盒高从 v2 的 22 收到 **18**(`NeonBadge.setFixedHeight(18)`, 零 padding):
    # 离屏平台量到的中文墨迹 19px 因此越界 1px。**这是平台差, 不是裁切** —— windows
    # 上同一字号中文墨迹 16px(余量 2), 离屏的回退链多 1~3px(见本用例 docstring 的
    # 对照表)。所以容差按平台给: 真实平台 0(那 2px 余量正是要守的), 离屏 3px。
    # 变异仍能抓住真回归: 盒高改 12、或字号跟着 base 放大到墨迹 21+, 两个平台都红。
    _offscreen = QApplication.platformName() == "offscreen"
    _slack = 3 if _offscreen else 0
    _where = "离屏" if _offscreen else "真实平台"

    def _boxes(w):
        """(盒子高, 可用高) —— 可用 = 盒 − 2×边框 − 2×上下 padding, 从**它自己的表**解析

        v3「台面」把 NeonBadge 收成纯文字(`border: none; padding: 0`): 没有边框、
        没有内边距块, 于是"可用高 == 盒子高" —— ②(ASCII 不许吃掉 padding)与①等价。
        **登记这个退化**, 不假装判据还分两层: 留着这条分支是为了给"哪天又把边框/
        padding 加回来"一个显式出口 —— 一旦表里出现数值, 旧公式与旧判据自动复活。
        """
        qss = w.styleSheet()
        mb = re.search(r"border:\s*(\d+)px", qss)
        mp = re.search(r"padding:\s*(\d+)px\s+(\d+)px", qss)
        if mb and mp:
            bw, pad_v = int(mb.group(1)), int(mp.group(1))
            assert pad_v > 0, "自检: 上下 padding 解析成 0 ⇒ 设计判据退化成硬判据, 白守一层"
            return w.height(), w.height() - 2 * bw - 2 * pad_v
        # v3 口径: 零边框、零内边距。必须**明写**在表里 —— "没写"会从祖先继承,
        # 那才是看不见的第二层(也正是这条门禁要抓的形态)。
        assert re.search(r"border:\s*none", qss), (
            f"徽章自带表既不是数值边框也不是 none(表被改了?): {qss!r}")
        assert re.search(r"padding:\s*0\b", qss), (
            f"徽章自带表 padding 既不是数值也不是 0(表被改了?): {qss!r}")
        return w.height(), w.height()

    def _ink_h(w, text):
        r = QFontMetrics(w.font()).tightBoundingRect(text)
        return r.width(), r.height()

    ids = []
    base0 = styles.get_base_font_size()
    try:
        for f in FONTS:
            fid = QFontDatabase.addApplicationFont(f)
            assert fid >= 0, f"{f} 没挂进来(量不到墨迹)"
            ids.append(fid)

        # ④ 退化自检(先做): 字体真挂上了吗(descent 签名) + 墨迹随字号长高
        _ink = {}
        for base in (10, 24):
            styles.set_base_font_size(base)
            b = NeonBadge("v4")
            try:
                fm = QFontMetrics(b.font())
                assert fm.descent() > 0, (
                    f"退化自检失败: base={base} 的 descent={fm.descent()} / "
                    f"fm.height()={fm.height()} / pixelSize={b.font().pixelSize()} —— "
                    f"离屏零字体的签名就是 desc=0 且 fm.height()==pixelSize, 说明字体"
                    f"没真挂上, 后面的判据全是空的")
                _ink[base] = {t: _ink_h(b, t) for t in ASCII + CJK}
            finally:
                b.deleteLater()
        for t in ASCII + CJK:
            assert _ink[24][t][1] > _ink[10][t][1] > 0, (
                f"退化自检失败: {t!r} 在 base 10/24 量到 {_ink[10][t]} / {_ink[24][t]} —— "
                f"墨迹没随字号变(或全 0) ⇒ 字体没真挂上, 后面的判据全是空的")

        # ①② 单件全档
        for base in range(10, 25):
            styles.set_base_font_size(base)
            b = NeonBadge("v4")
            try:
                box, usable = _boxes(b)
                for t in ASCII + CJK:
                    bw_, bh = _ink_h(b, t)
                    assert bh <= box + _slack, (
                        f"base={base}: 徽章文字 {t!r} 墨迹 {bw_}x{bh} **越过盒子** {box}px"
                        f"(+{_slack} 的{_where}平台容差) ⇒ 文字真的被切了"
                        f"(设计值 px={b.font().pixelSize()})")
                for t in ASCII:
                    bw_, bh = _ink_h(b, t)
                    assert bh <= usable, (
                        f"base={base}: ASCII {t!r} 墨迹 {bh}px > 可用 {usable}px"
                        f"(盒 {box}px) ⇒ 文字吃掉 padding 贴到边框上了")
            finally:
                b.deleteLater()

        # ③ 真窗口里那两个(带调用点配置)
        badges = main_window.findChildren(NeonBadge)
        assert badges, "自检: 主窗口里一个 NeonBadge 都没找到 ⇒ 本条静默变成零次断言"
        assert any(b.text() for b in badges), \
            f"自检: {len(badges)} 个徽章全没文字 ⇒ 量不到墨迹"
        for base in (10, DESIGN_BASE_PX, 24):
            styles.set_base_font_size(base)
            for b in badges:
                if not b.text():
                    continue
                box, _ = _boxes(b)
                bw_, bh = _ink_h(b, b.text())
                assert bh <= box + _slack, (
                    f"base={base}: 真窗口徽章 {b.objectName() or type(b).__name__} 的"
                    f"{b.text()!r} 墨迹 {bw_}x{bh} 越过盒子 {box}px"
                    f"(+{_slack} 的{_where}平台容差; 调用点改过高度/字号?)")
        assert len(badges) >= 2, f"主窗口徽章少了: {len(badges)} 个(标题栏 v4 + 头部角色名)"
    finally:
        for fid in ids:
            QFontDatabase.removeApplicationFont(fid)
        styles.set_base_font_size(base0)


def test_main_window_keeps_toasts_clear_of_the_input_row(main_window, qapp):
    """Toast 落位: 底边抬在输入行之上 + 水平居中于窗 —— 这件的真主窗口验收

    来处: spec §2.3「底部居中」。**字面照做会 100% 压在打字区里** —— 实测真窗
    1200x750: 贴窗底的 Toast 落 (500,686)-(700,730), 而输入框 `GlassInput` 占
    (116,632)-(843,742)。2026-09-17 用户裁决「抬到输入行之上」⇒ 主窗口给出
    `toast_bottom_inset()`(底边离**窗底**的像素数), Toast 按它落位。

    分工(别把两条判据当成重复): `test_toast_pet_surfaces.py` 那条用**替身父窗**
    断几何(居中/贴锚线/堆叠间距/退回常量), 它替身的正是"父窗愿意给锚线"这件事 ——
    所以对"**真主窗口压根没实现这个钩子**"是瞎的(会静默退回常量 20, 而 20 正好压在
    输入行里, 替身那条照样绿)。这条守的就是那根接线: 真窗口上, 钩子有没有被消费、
    算出来的数是不是真把输入行让开了。

    **区分度自检**(不是可选的): 先证明"退回常量就一定会压住" —— 否则本判据分不出
    「钩子生效」与「钩子被删」, 删掉钩子照样绿。
    """
    from PyQt6.QtCore import QCoreApplication, QEvent, QPoint
    from src.gui.toast import ToastWidget

    win = main_window
    ic = win.chat_view.input_container
    ic_o = ic.mapToGlobal(QPoint(0, 0))
    win_o = win.mapToGlobal(QPoint(0, 0))

    # 前提自检: 输入行得真的落在窗内偏下的位置 —— 贴在窗顶的话"没压住"是蹭来的
    assert ic_o.y() - win_o.y() > 60 and ic.height() > 0, (
        f"前提失效: 输入行在窗顶往下 {ic_o.y() - win_o.y()}px 处、高 {ic.height()}"
        f" —— 判据没有区分度(窗口 {win.width()}x{win.height()})")

    # 堆叠偏移会被同窗的旧 toast 推上去 ⇒ 先清干净(本文件不造 toast, 保险起见)
    saved_toasts = list(ToastWidget._active_toasts)
    ToastWidget._active_toasts.clear()
    t = None
    try:
        t = ToastWidget(win, "设置已保存", "success")
        # t.x()/t.y() 是**屏幕坐标**(_position_self 用 mapToGlobal 算的) ⇒ 输入行也要
        # 换算到屏幕系再比 —— 混着局部坐标比会在"窗口不在屏幕原点"时假绿
        ov_w = max(0, min(t.x() + t.width(), ic_o.x() + ic.width()) - max(t.x(), ic_o.x()))
        ov_h = max(0, min(t.y() + t.height(), ic_o.y() + ic.height()) - max(t.y(), ic_o.y()))
        assert ov_w * ov_h == 0, (
            f"Toast 压在输入行里了: 重叠 {ov_w}x{ov_h} 像素; "
            f"Toast ({t.x()},{t.y()})-({t.x() + t.width()},{t.y() + t.height()}), "
            f"输入行 ({ic_o.x()},{ic_o.y()})-"
            f"({ic_o.x() + ic.width()},{ic_o.y() + ic.height()})")

        center_got = t.x() + t.width() // 2
        center_want = win_o.x() + win.width() // 2
        assert abs(center_got - center_want) <= 1, (
            f"没居中于主窗: Toast 中轴 {center_got}, 窗口中轴 {center_want}"
            f"(窗口全局原点 x={win_o.x()})")

        # 区分度自检: 退回常量时必须**真的**压进输入行(纯算术, 不依赖实现)
        fb_bottom = win_o.y() + win.height() - ToastWidget.BOTTOM_INSET
        fb_h = max(0, min(fb_bottom, ic_o.y() + ic.height()) - max(fb_bottom - t.height(), ic_o.y()))
        assert fb_h > 0, (
            f"区分度自检失败: 退回常量 BOTTOM_INSET={ToastWidget.BOTTOM_INSET} 也不会"
            f"压住输入行 ⇒ 本判据分不出「钩子生效」与「钩子被删」, 等于没守")
    finally:
        ToastWidget._active_toasts[:] = saved_toasts
        if t is not None:
            t.hide()
            t.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_titlebar_button_radius_comes_from_the_radius_catalog(main_window):
    """标题栏三只键的圆角必须取 radius 目录的 button, 不许写死字面量

    §3.4 形状: 卡片 12 / 气泡 14 / 按钮 9 / 输入 9 / 抽屉 16 —— 这套在
    design_tokens.RADIUS 里**已经是令牌**(tok['radius']['button']=9), 所以这是
    "取目录"而不是"把 6 改写成 9"。

    **为什么这里没有像素判据**(如实登记, 别当成漏了): 三只键静止态是
    `background: transparent`, 圆角只在 hover 时可见, 而 hover 填充是
    `color_alpha(令牌, 10)` 压在条底上 —— 6px 与 9px 的角差在那个 alpha 下不足
    1 个通道, 像素断不出来的。拿真 QSS 渲的 A/B 对照图见
    `memory/ui-redesign-state.md`(结论: 38×30 上 9px 是柔圆角, 不是药丸形)。
    """
    from src.gui import styles
    from src.gui.styles import get_titlebar_style

    tk = styles.resolved_tokens()
    r = tk["radius"]["button"]
    qss = get_titlebar_style()
    bad = []
    qss = _strip_comments(qss, "qss")
    for name in ("titleBarSettings", "titleBarMin", "titleBarClose"):
        # 选择器用 `#名字` 匹配:
        #  · **不要求 `QPushButton#` 前綴** —— `#titleBarMin:hover {` 的特异度高于
        #    基规则组, hover 时会真的覆盖(复核实测 C2, 像素确实变了) 而字面要求
        #    类型前缀就看不见它;
        #  · `(?![A-Za-z0-9_])` 是别让 `#titleBarClose2` 被当成 `#titleBarClose`
        #    (子串断言的老坑, P4-3 复核已记过一次);
        #  · 断**该名字的全部规则**, 不止第一条 —— QSS 里后写的同名规则胜出, 只查
        #    第一条的话"末尾再追加一条 Min 圆角 6px"能全绿(质量复核实测 NA6)。
        rules = re.findall(r"#%s(?![A-Za-z0-9_])[^{]*\{([^}]*)\}" % name, qss)
        if not rules:
            bad.append(f"条上找不到 {name} 的规则(名字被改了?)")
            continue
        # **逐角属性也算**: `border-top-left-radius` 不是字面 `border-radius` 的子串,
        # 只查后者会漏(复核实测 C1: 四角各写 6px 判绿, 而渲染已不是 9px)。
        # 值只比**第一个分量** —— Qt 对 `9px 9px 0 0` 只取首值, 判绿是忠实的(C3)。
        vals = [v.split()[0] for body in rules
                for v in re.findall(r"border[\w-]*radius:\s*([^;]+);", body)]
        if not vals:
            bad.append(f"{name} 没声明圆角")
        elif set(vals) != {f"{r}px"}:
            bad.append(f"{name} 的圆角不是 radius 目录的 button={r}px: {vals}")
    assert not bad, "; ".join(bad)


def test_window_base_is_flat_and_persona_free(main_window):
    """v3 台面: 窗口底是**单色平涂**且不随角色变 —— v2 的角色底色例外已退场

    P5-A 时这里守的是"普瑞赛斯的 `bg_override` 被揉进 `bg_start`/`bg_end`, 而窗口底
    只有 `apply_theme()` 一个出口 ⇒ 切角色后要手动切一次主题才变"。v3「台面」把那条例外
    整件删了: 两档令牌都只有 `bg_start == bg_end` 一个色, 角色只改**强调色**
    (`primary` / `bubble_me_stops`), 不改台面。于是"逐角色像素必须不同"不但不成立,
    **反过来**才是口径 —— 谁哪天把角色底色塞回令牌层, 下面两条立刻红。

    断两层:
      ① 令牌层(纯 Python): 两档 × 三角色, `bg_start == bg_end`(没有渐变两端差),
         且三个角色 `bg_start` 全同;
      ② 像素: 两档 × 三角色, 标题栏采样点 == `bg_container`(条是实底), 且三角色同色。
    """
    from src.gui import styles
    from src.gui.design_tokens import resolve, resolve_accent

    personas = ("银狼", "普瑞赛斯", "流萤")

    for mode in ("dark", "light"):
        starts = {resolve(resolve_accent(p).key, mode)["bg_start"] for p in personas}
        assert len(starts) == 1, (
            f"{mode}: 角色又在改窗口底色({sorted(starts)}) —— v2 的 bg_override 复活了?")
        for persona in personas:
            t = resolve(resolve_accent(persona).key, mode)
            assert t["bg_start"] == t["bg_end"], (
                f"{mode}/{persona}: 台面底又成了渐变两端({t['bg_start']} → "
                f"{t['bg_end']}) —— v3 是单色平涂; 若真要把渐变请回来, 这条门禁与 "
                f"_chat_base/_bar_fill 要一起改写, 别只改实现")

    for idx, mode in ((0, "dark"), (1, "light")):
        main_window.settings_panel._theme_combo.setCurrentIndex(idx)
        _pump(main_window)
        assert styles.get_theme_mode() == mode, "前置: 模式没切过去"
        seen = {}
        for persona in personas:
            main_window._update_persona_ui(persona)      # 切角色的权威刷新函数
            _pump(main_window)
            assert styles.get_persona_accent() == resolve_accent(persona).key, \
                f"切角色没进令牌层, 本用例失去意义({persona})"
            want = styles.resolved_tokens()["bg_container"]
            got = _px(main_window, *TITLE_PT)
            assert _max_channel_delta(got, want) <= 2, (
                f"{mode}/切到{persona}后: 标题栏底 {got} != 令牌 bg_container {want}")
            seen[persona] = got
        assert len(set(seen.values())) == 1, (
            f"{mode}: 角色把窗口底/标题栏底改了({seen}) —— 台面不该有角色例外")
    main_window.settings_panel._theme_combo.setCurrentIndex(0)       # 归位
    _pump(main_window)


def test_window_base_axis_comes_from_the_token(main_window, monkeypatch):
    """窗口底那条 qlineargradient 的**轴**必须是 BG_ANGLE 换算出来的, 不是硬写的

    ⚠️ 为什么不能"拿当前值比对": BG_ANGLE 现在就是 180°(竖直), 而改前那四个坐标
    **硬写**的正好也是竖直 —— 两串逐字节相同 ⇒ 值比对**分辨不出**"读了常量"还是
    "又硬写了一遍"。分辨它的唯一办法是把常量**动起来**, 看表跟不跟。这是那条
    "断**取值来源**、不断字面量形式"的直接应用。

    变异: 把 `_apply_window_base` 里的坐标改回硬写的竖直 ⇒ 本用例红(常量拨到 90° 了,
    表里的轴却没动)。
    """
    import re

    from src.gui import design_tokens as dt

    def axis():
        m = re.search(r"qlineargradient\(([^)]*)\)", main_window.styleSheet())
        assert m, "前置: 窗口自己的表里没有 qlineargradient —— 抓到别的表上了"
        return tuple(float(v) for v in
                     re.findall(r"[xy]\d\s*:\s*(-?\d*\.?\d+)", m.group(1)))

    assert axis() == dt.gradient_line(dt.BG_ANGLE) == (0.5, 0.0, 0.5, 1.0), \
        f"前置: 当前 BG_ANGLE={dt.BG_ANGLE} 换出来不是竖直? 本用例的对照失去意义"
    assert dt.gradient_line(90) != dt.gradient_line(dt.BG_ANGLE), \
        "前置: 90° 与当前角度换出的坐标相同 —— 拨动常量分辨不出任何东西"

    orig = dt.BG_ANGLE
    monkeypatch.setattr(dt, "BG_ANGLE", 90)
    try:
        main_window._apply_window_base()
        assert axis() == dt.gradient_line(90) == (0.0, 0.5, 1.0, 0.5), (
            f"BG_ANGLE 拨到 90°(水平)了, 窗口底的轴还是 {axis()} —— 那四个坐标是"
            f"**硬写**的, 并没有真的读 BG_ANGLE")
    finally:
        monkeypatch.setattr(dt, "BG_ANGLE", orig)
        main_window._apply_window_base()


def test_window_base_is_flat_so_the_axis_cannot_show_up_in_pixels(main_window, monkeypatch):
    """v3 台面: 底是单色 ⇒ 拨 BG_ANGLE 后像素**不该**变(v2「转轴可见」已退场)

    v2 那条要让水平档两个 x 不同色, 用来证明"画出来的就是那张渐变表"。台面重做把
    底色收敛成单色(`bg_start == bg_end`), 而标题栏/聊天区都是**不透明实底**
    (`bg_container` / `bg_start`) —— 转轴在像素上已经不可能有差; 再断"必须有差"
    就是对着设计口径反着写。

    改成断反过来的那一半(保住"像素确实来自那张表"这层价值):
      ① 令牌前置: `bg_start == bg_end`(单色) —— 一旦渐变两端又被拉开, 这里先红;
      ② 180° 与 90° 下, 同一组采样点**逐点相同** —— 没有藏在别处的第二层渐变;
      ③ 采样点 == 令牌 `bg_container`(条是实底, 不是透出来的渐变)。
    变异: 把 `bg_end` 改回另一种颜色, 并让条透出渐变 ⇒ ② 在 90° 档立刻红
    (两端差会在水平轴上露出来)。
    """
    from src.gui import design_tokens as dt
    from src.gui import styles

    xs = (500, 900)
    y = 20

    tok = styles.resolved_tokens()
    assert tok["bg_start"] == tok["bg_end"], (
        f"令牌层又是渐变两端({tok['bg_start']} → {tok['bg_end']}) —— v3 台面是单色, "
        f"本用例的前提(转轴在像素上不可见)没了, 请连同设计口径一起复核")

    def snap():
        _pump(main_window)
        img = main_window.grab().toImage()
        assert 0 <= xs[0] < xs[1] < img.width() and 0 <= y < img.height(), \
            f"前置: 采样点越界(窗口 {img.width()}x{img.height()}, 采样 x={xs}@{y})"
        return tuple(img.pixelColor(x, y).name() for x in xs)

    a = snap()
    assert a[0] == a[1], (
        f"竖/单色档下同一 y 的 x={xs[0]}/{xs[1]} 本该同色, 却 {a[0]}/{a[1]}"
        f" —— 采样点压到别的东西上了(气泡/控件?), 换个点再来")
    assert _max_channel_delta(a[0], tok["bg_container"]) <= 2, (
        f"标题栏底 {a[0]} != 令牌 bg_container {tok['bg_container']} —— "
        f"条又变成透出底下的渐变(或纱)了")

    orig = dt.BG_ANGLE
    monkeypatch.setattr(dt, "BG_ANGLE", 90)
    try:
        main_window._apply_window_base()
        b = snap()
        assert b == a, (
            f"BG_ANGLE 拨到 90°(水平)后像素从 {a} 变成 {b} —— 台面底下又出现了一层"
            f"随轴变化的渐变(v3 的底是单色平涂, 转轴不该有任何视觉差异)")
    finally:
        monkeypatch.setattr(dt, "BG_ANGLE", orig)
        main_window._apply_window_base()




def _titlebar_block(style):
    """从标题栏自己的表里抠出 `QWidget#titleBar { … }` 的规则体"""
    m = re.search(r"QWidget#titleBar\s*\{(.*?)\}", style, re.S)
    assert m, "标题栏自己的表里没有 QWidget#titleBar 规则 —— 抓到别的表上了"
    return m.group(1)


def test_the_titlebar_separator_is_a_border_not_a_painted_widget(main_window):
    """v3「台面」: 条下沿的分隔是 QSS 边框, 那道自绘 3px 霓虹线已退场

    v2 这条守的是"3px 分隔线 = 角色色低透明度 + 切角色必须重画"(自绘件、没有定时器,
    只能靠 `update()` 踢)。台面重做把 `NeonDivider` / `ParticleSystem` 从 MainWindow
    整件删掉, 分隔改由 `QWidget#titleBar` 的 `border-bottom: 1px` 给 —— 静态边框没有
    "重画"这回事, 像素拟合与 update() spy 都失去了对象。

    改断"退场"本身(防止自绘件被悄悄挂回来 —— 那会同时复活第三个取色出口和"没人踢
    update() 就停在旧色"的时序洞):
      ① 主窗子树里 `NeonDivider` / `ParticleSystem` 实例为 0;
      ② 连属性都没留 —— 半留半删最容易被"先塞个空实现"糊过去;
      ③ 分隔仍在, 但由标题栏自己的表给: `QWidget#titleBar` 块里含 `border-bottom`,
         色是当档令牌 `border`。
    变异: 在 `MainWindow.__init__` 里重新挂 `self._neon_divider = NeonDivider(...)`
    ⇒ ①② 立刻红。
    """
    from src.gui import styles
    from src.gui.sw_decor import NeonDivider, ParticleSystem

    assert not main_window.findChildren(NeonDivider), (
        "主窗又挂上了 NeonDivider —— v3 用 QSS 边框做分隔; 自绘件会带回第三个取色出口"
        "和'没人 update() 就停在旧色'的时序洞")
    assert not main_window.findChildren(ParticleSystem), (
        "主窗又挂上了 ParticleSystem —— 台面没有星空层了")

    leftovers = [n for n in vars(main_window)
                 if "neon" in n.lower() or "particle" in n.lower()]
    assert leftovers == [], (
        f"主窗还留着自绘件的属性 {leftovers} —— 退场要退干净, 别留空壳糊门禁")

    tok = styles.resolved_tokens()
    block = _titlebar_block(main_window._titlebar.styleSheet())
    assert "border-bottom" in block, (
        f"#titleBar 不再用 border-bottom 画分隔了: {block!r} —— 分隔要么没了, "
        f"要么又变成某个自绘件")
    assert tok["border"] in block, (
        f"#titleBar 的分隔色不是令牌 border {tok['border']}: {block!r}")


def test_titlebar_separator_follows_the_theme_axis(main_window):
    """两档主题下分隔都在, 且取**当档**的 border 令牌 —— 只跑深色档不算数

    v2 那条断的是 `NeonDivider` 取 `resolved_tokens()["primary"]` 且按模式折叠。换成
    QSS 边框后意图不变: 浅色档若还写深色档的 `#2A2D33`, 会在米白底上糊成一道重线;
    反过来深色档用 `#DCD8D0` 则几乎看不见。
    """
    from src.gui import styles

    seen = {}
    for mode, idx in (("dark", 0), ("light", 1)):
        main_window.settings_panel._theme_combo.setCurrentIndex(idx)
        _pump(main_window)
        assert styles.resolved_tokens()["mode"] == mode, f"前置: 没切到 {mode} 档"
        tok = styles.resolved_tokens()
        block = _titlebar_block(main_window._titlebar.styleSheet())
        assert "border-bottom" in block, f"{mode}: 分隔没了: {block!r}"
        assert tok["border"] in block, (
            f"{mode}: 分隔色不是当档令牌 border {tok['border']}: {block!r} —— "
            f"把色在构造期烘死、或写死另一档的色就会这样")
        seen[mode] = tok["border"]
    assert seen["dark"] != seen["light"], (
        f"两档的 border 令牌相同({seen}) —— 本条没有区分度")
    main_window.settings_panel._theme_combo.setCurrentIndex(0)       # 归位
    _pump(main_window)


def test_pet_overlay_follows_the_theme_and_persona(main_window):
    """桌宠浮层的名字色/菜单底必须跟着**主题与角色**两个轴重发 —— 它是常驻顶层窗口

    用户报的"桌宠的名字和人物对不上"两半都在这里: `set_persona` 原来只赋值不落地,
    而取色只在构造期烘一次。浮层**不像抽屉**那样切主题会被拆掉重建(抽屉的内容烘在
    构造里、拆了就等于没了), 它是自始至终活着的那一个 —— 所以两个轴都得有人显式喊:
      · 角色轴 —— _update_persona_ui() → pet_overlay.set_persona();
      · 模式轴 —— _refresh_theme_surfaces() → pet_overlay.apply_theme()。
    变异: 删掉 _refresh_theme_surfaces 里那一行 ⇒ 名字色留在深色档, 本条红。

    ⚠️ 这条**不拿像素断**: _pump/_px 走 grab(), 它会强制整树重画 —— 漏了刷新钩子
    也照样出图, 像素上根本看不见(本文件 neon_divider 那条记的是同一个坑)。所以断
    **样式表内容必须等于当前令牌那个色** —— 断的是"重发没重发", 不是"画没画"。
    """
    from PyQt6.QtCore import Qt

    from src.gui import styles

    ov = main_window.pet_overlay
    assert ov._menu.windowFlags() & Qt.WindowType.Popup,         "前提失效: 菜单不是弹出式顶层窗口 —— '底下没有可叠的层'这条理由就不成立了"
    assert styles.resolved_tokens()["mode"] == "dark", "本用例前提: 起点是深色档"

    main_window._update_persona_ui("流萤")
    _pump(main_window)
    assert styles.get_persona_accent() == "flare", "切角色没进令牌层, 本用例失去意义"
    assert ov._name_label.text() == "流萤", "切角色后桌宠名字还是上一位的"
    tok_dark = styles.resolved_tokens()          # ← 切完角色再取, 否则拿的是上一位的色
    assert tok_dark["primary"] in ov._name_label.styleSheet(),         f"名字色不是当前角色色 {tok_dark['primary']}: {ov._name_label.styleSheet()!r}"
    dark_name = ov._name_label.styleSheet()

    main_window.settings_panel._theme_combo.setCurrentIndex(1)   # 真实信号链 → 浅色
    _pump(main_window)
    tok_light = styles.resolved_tokens()
    assert tok_light["mode"] == "light", "没切到浅色档"
    assert tok_light["primary"] != tok_dark["primary"],         "前提失效: 深浅两档的角色色相同 —— 这条就断不出东西了"
    assert ov._name_label.styleSheet() != dark_name, (
        "切主题后桌宠的名字色没重发 —— 它是常驻顶层窗口, 不刷新就留着上一档的色")
    assert tok_light["primary"] in ov._name_label.styleSheet()
    assert tok_light["overlay_bg"] in ov._menu.styleSheet(),         "切主题后菜单底没跟着令牌走(顶层弹窗要 overlay_bg, 不是那层纱)"

    main_window._update_persona_ui("银狼")        # 归位(与本文件其它用例同一习惯)
    _pump(main_window)


def test_chat_sample_point_stays_clear_of_the_input_row(main_window):
    """聊天区采样点不得落进**输入行容器** —— 正控 + 负控 + 活矩形自检

    这条原先是"采样点不得落在桌宠(chibi)身上": 证据是一次间歇红里桌宠左移了约 8px,
    正好压住 CONTAINER_PT, 于是量到的是桌宠的抗锯齿边缘(#3f2a63 vs 期望 #201a37);
    桌宠鼠标穿透 ⇒ `childAt()` 看不见它 ⇒ 那条护栏拦不住, 症状长成"颜色莫名其妙不对"。

    v3 把 chibi 从输入行摘了(`chat_view.chibi_label` 仍存在, 但 `hide()` 且没有
    `addWidget` 进输入行布局) —— 桌宠不再是输入行里的遮挡件, 那个具体风险消失。
    留下的是同一类风险里更普遍的那一半: 采样点漂进输入行容器(它的底、圆角、阴影),
    于是"聊天区底"量到的根本不是聊天区。

    改断:
      ① v3 结构: chibi 还在, 但**不在输入行布局里** —— 防止谁把它 addWidget 回去
         (48px 的小人会把 margins(14,10,14,10)/spacing 6/高 34 的紧凑行撑开);
      ② 活矩形自检: `_input_row_rect` 与"全局坐标相减"两种算法一致, 否则下面正控
         验的是一块**想象中**的矩形;
      ③ 判据会响: 往矩形正中植一个点, 必须当场判"压在输入行容器上";
      ④ 判据不空响: 同一批点、rect=None 时必须过;
      ⑤ 边界是半开区间: 左外 1px / 下外 1px 都不算压住;
      ⑥ 今天这张表里**只有"聊天区底"**这一个点受这条护栏约束, 且它确实不在矩形里
         —— 上面几条只证明判据会响, 这条证明它今天没有制造假红。
    """
    from PyQt6.QtCore import QPoint

    main_window._update_persona_ui("银狼")
    _pump(main_window)

    cv = main_window.chat_view
    ic = cv.input_container
    chibi = getattr(cv, "chibi_label", None)
    layout = ic.layout()
    assert layout is not None, "输入行容器没有布局 —— v3 判据的前提没了"
    assert chibi is not None, "chibi 组件被删了? 本用例要断的是'它在, 但不占位'"
    assert layout.indexOf(chibi) == -1, (
        "chibi 又被 addWidget 回输入行布局了 —— v3 的输入行是 margins(14,10,14,10)/"
        "spacing 6/高 34 的紧凑行, 塞回 48px 的小人会把行高撑开")

    rect = _input_row_rect(main_window)
    assert rect is not None, (
        "前提变了: 此刻量不到输入行容器(不可见/几何未定) —— 那条护栏正在**静默空跑**")

    tl = ic.mapToGlobal(QPoint(0, 0))
    org = main_window.mapToGlobal(QPoint(0, 0))
    assert rect == (tl.x() - org.x(), tl.y() - org.y(), ic.width(), ic.height()), (
        f"mapTo(win) 与全局坐标相减对不上: {rect} vs "
        f"{(tl.x() - org.x(), tl.y() - org.y(), ic.width(), ic.height())}")

    cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
    # ③ 判据会响: 容器正中那个点必须当场判"压在输入行容器上"
    with pytest.raises(AssertionError, match="输入行容器"):
        _assert_points_clear_of("planted", [("植入点", (cx, cy))], rect, "输入行容器")
    # ④ 判据不空响: 同一批点, 没有容器(rect=None)时必须过
    _assert_points_clear_of("planted", [("植入点", (cx, cy))], None, "输入行容器")
    # ⑤ 边界是半开区间: 左边界外 1px / 下边界外 1px 都不算压住
    _assert_points_clear_of(
        "planted", [("左外", (rect[0] - 1, cy)), ("下外", (cx, rect[1] + rect[3]))],
        rect, "输入行容器")
    # ⑥ 今天这张采样点表里, 受约束的只有"聊天区底"(input/container 两个点本来就该在
    #    输入行里, 一起判会自相矛盾)
    chat_only = [(n, pt) for n, pt, _, _, _ in _surfaces(main_window)
                 if n == "聊天区底"]
    assert chat_only, "采样表里没有'聊天区底' —— 判据挂在空集合上"
    _assert_points_clear_of("今天", chat_only, rect, "输入行容器")

    main_window._update_persona_ui("银狼")       # 归位(与本文件其它用例同一习惯)
    _pump(main_window)


def test_input_row_chibi_follows_the_persona(main_window):
    """输入行左边那只 chibi 必须**真的**跟着切角色走 —— 断的是接线, 不只是组件

    test_toast_pet_surfaces.py 里那条只测 ChibiPet 自己; 而"用户看到的是上一位的图"
    还要求 main_window 真的喊了它(chat_view.chibi_label.set_persona)。变异: 删掉
    _update_persona_ui 里那行 ⇒ 本条红(组件那条仍绿 —— 两者互补)。
    """
    from src.gui.chibi_pet import PERSONA_MAPS

    pet = main_window.chat_view.chibi_label

    def shown():
        px = pet.pixmap()
        if px is None or px.isNull():
            return None
        key = px.cacheKey()
        for fn, p in pet._pixmaps.items():
            if not p.isNull() and p.cacheKey() == key:
                return fn
        return None

    main_window._update_persona_ui("银狼")
    _pump(main_window)
    assert shown() in PERSONA_MAPS["银狼"][0].values(),         f"银狼档下标签上不是银狼的图: {shown()!r}"

    main_window._update_persona_ui("流萤")        # ← 修复前这一步图不变
    _pump(main_window)
    got = shown()
    assert got is not None, "切到流萤后标签上留着一张不属于流萤的图(旧图残留)"
    assert got in PERSONA_MAPS["流萤"][0].values(), f"流萤档下不是流萤的图: {got!r}"
