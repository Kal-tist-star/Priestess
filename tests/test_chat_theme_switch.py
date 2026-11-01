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
    for name in ("_auto_start_wechat", "_auto_start_qq_bridge", "_check_api_health",
                 "_update_realtime_info", "_db_health_check", "_start_life_clock"):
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


def _ambient_chat_base(win, x, y):
    """v2 氛围底：聊天柱内采样点的合成底（自底向上三层）

    窗口中央渐变(y) ← scrim(横向往右线性加深的 bg_start 幕, alpha = 档位值 ×
    采样点在幕内的横向占比) ← 对话柱玻璃(bg_card 白纱)。与 graph_cabin.
    _refresh_ambient_qss 的 QSS 逐层对齐 —— scrim 档位值(0.78/0.85)改了,
    这里必须跟, 否则期望值就脱离了真实渲染。"""
    from src.gui import styles
    tok = styles.resolved_tokens()
    # 批 N7: 氛围底改 QPainter 自绘(AmbientCanvas), 深空渐变不再是窗口令牌
    # 渐变 —— 背景层换成 ambient_canvas 的固定色（#0a0f1c→#111a2e）
    from src.gui.ambient_canvas import _BG_TOP as _AC_TOP, _BG_BOTTOM as _AC_BOT
    g = _gradient_between(_AC_TOP, _AC_BOT, win._graph_canvas.height(), y)
    geo = win._chat_scrim.geometry()
    frac = (x - geo.x()) / max(geo.width() - 1, 1)
    frac = min(max(frac, 0.0), 1.0)
    a = (0.78 if tok["mode"] == "dark" else 0.85) * frac
    h = tok["bg_start"].lstrip("#")
    rgb = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    scrim = f"rgba({rgb[0]},{rgb[1]},{rgb[2]},{a:.4f})"
    base = _composite_over(scrim, g)
    return _composite_over(tok["bg_card"], base)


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
    tool_pt = _center(win, cv.tool_menu_btn)
    img_pt = _center(win, cv.image_btn)
    # v2 字体栈: ↑ 竖笔压按钮几何中心(JetBrains Mono 生效后), 采样点挪左下净空区
    _sc = _center(win, cv.send_btn)
    send_pt = (_sc[0] - 16, _sc[1] + 10)
    return [
        # v2 氛围底: 聊天柱内像素 = 渐变←scrim←柱玻璃 三层合成(见 _ambient_chat_base)。
        # 深浅往返时该面实测最坏 Δ5(QSS 渐变插值 vs 手工合成 + Chromium 层往返微差),
        # 容差取 8 —— 真回归(半截皮)是 Δ30+ 的量级, 不受损
        ("聊天区底", chat_pt,
         lambda w: _ambient_chat_base(w, chat_pt[0], chat_pt[1]),
         cv.scroll, 8),
        ("输入行底", container_pt,
         lambda w: _composite_over(tk["bg_container"], chat_px),
         cv.input_container, _container_tol(tk)),
        # v2: 氛围底后字段链多两层(scrim+柱玻璃), 手工合成的舍入累积实测最坏 Δ5
        ("输入框", input_pt,
         lambda w: _composite_over(tk["bg_input"], _container_fill(w, input_pt[1])),
         cv.input_field, 8),
        # v2: 键底五层解析链 = bg_card ← bg_container ← 柱玻璃 ← scrim ← 渐变
        # (与 test_icon_keys_hover 的 _key_backdrop 同口径; 按键位 x 取 scrim 占比,
        # 五层半透明的合成舍入, 容差 2→5)
        ("⋯菜单键", tool_pt,
         lambda w: _composite_over(tk["bg_card"], _composite_over(
             tk["bg_container"], _ambient_chat_base(w, tool_pt[0], tool_pt[1]))),
         cv.tool_menu_btn, 10),   # 往返微差上限(真回归 Δ30+)
        ("图片键", img_pt,
         lambda w: _composite_over(tk["bg_card"], _composite_over(
             tk["bg_container"], _ambient_chat_base(w, img_pt[0], img_pt[1]))),
         cv.image_btn, 10),   # 同上
        ("标题栏", TITLE_PT, lambda w: _bar_fill(w, TITLE_PT[1]), win._titlebar, 2),
        ("角色头部", HEADER_PT, lambda w: _bar_fill(w, HEADER_PT[1]),
         win._persona_header, 2),
        ("发送键", send_pt, lambda w: tk["primary"], cv.send_btn, 2),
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


def _pet_is_drawing(eff):
    """桌宠此刻**画不画** —— 淡出收尾停在 0 而**不** hide()(见 chibi_pet._fade_out),
    矩形那时还在、但一个像素都不画; 那时判"压住了采样点"就是**假红**。
    没有效果器 = 淡入收尾把它摘掉了 = 全亮(不是"没量到")。"""
    if eff is None:
        return True
    return eff.opacity() > 0.01


def _pet_rect(win):
    """输入行桌宠在**窗口坐标**里的矩形 (x, y, w, h) —— 没在画东西时 None

    为什么不靠 childAt: `ChibiPet` 设了 `WA_TransparentForMouseEvents`(鼠标穿透),
    `childAt()` 会**跳过**它 ⇒ 采样点落在桌宠身上时, 那条"点必须落在目标控件上"的
    护栏看到的仍是它身后的容器, 照样通过 —— 桌宠是那条护栏**结构性**的盲区。
    2026-09-16 那条间歇红的证据正是这一幕: 失败帧里桌宠左移了约 8px 压住
    CONTAINER_PT, 症状却长成"颜色莫名其妙不对"。
    """
    from PyQt6.QtCore import QPoint
    pet = getattr(getattr(win, "chat_view", None), "chibi_label", None)
    if pet is None or not pet.isVisible():
        return None
    if not _pet_is_drawing(pet.graphicsEffect()):
        return None
    tl = pet.mapTo(win, QPoint(0, 0))
    return (tl.x(), tl.y(), pet.width(), pet.height())


def _point_on_the_pet(x, y, rect):
    """点是否落在桌宠矩形里(半开区间, 与 QRect.contains 同口径)"""
    if rect is None:
        return False
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _assert_points_clear_of_the_pet(ctx, pts, rect):
    """采样点逐个过"有没有压在桌宠上" —— 抽成函数是为了能用**植入点**自检
    (见 test_the_sample_points_stay_clear_of_the_input_row_chibi 的正控)
    """
    for name, (x, y) in pts:
        assert not _point_on_the_pet(x, y, rect), (
            f"{ctx}: {name} 采样点 {x},{y} 落在**桌宠**上 {rect} —— 量到的是桌宠自己"
            f"画出来的像素, 不是它身后的底。桌宠设了 WA_TransparentForMouseEvents, "
            f"childAt() 看不见它, 所以上面那条护栏拦不住这一幕。要么采样点该挪开, "
            f"要么桌宠真的漂了(2026-09-16 那次间歇红就是这么来的: 桌宠左移约 8px)。")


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
    _assert_points_clear_of_the_pet(
        ctx, [(n, pt) for n, pt, _, _, _ in surfaces], _pet_rect(win))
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

    saved = {n: getattr(main_window, n, None) for n in _HEADER_ATTRS}
    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)
            tok = styles.resolved_tokens()
            assert tok["mode"] == mode, "前置: 模式没切过去"

            # 真的构造器, 不是复制品。两点必须记着:
            # ① 它把三条控件挂在 **self** 上(返回的是那个容器 QWidget), 所以构造期
            #    那三条要从 main_window 上读;
            # ② 那个容器**没有父件** —— 不持有返回值, 函数一返回它就被回收, 连带把
            #    子件删掉(self._header_name 变成"已删除的包裹对象")。活窗口上它有
            #    父件(init_ui 里 addWidget), 所以只有直接调构造器时才看得到这一层。
            kept_alive = main_window._create_persona_header()
            built = {role: getattr(main_window, f"_header_{role}").styleSheet()
                     for role, _key, _extra in PERSONA_HEADER_TEXT}
            assert kept_alive is not None      # 明确"持有"这件事, 别被优化掉
            # 立刻还原: 不还原的话下一轮 _on_theme_switch 会把样式刷到**孤儿**上,
            # 活着那三条读到的就还是上一档(断言会以"刷新型没跟上"的假象变红)
            for n, w in saved.items():
                setattr(main_window, n, w)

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
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")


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
    assert _px(main_window, *send_pt) != dark_send, \
        f"发送键没跟随主题(仍是 {dark_send})"
    # 变更之后还必须等于**浅色主题的期望色**(不是"变了就行")
    _assert_surfaces_match_theme(main_window, "切浅色后")


def test_theme_switch_round_trips(main_window):
    """浅 → 深必须完整回去 —— 修的是"切换时重发", 不是"单向写死"

    用户报的是深→浅半截皮; 反向如果也坏就是另一条 bug(值被单向覆盖)。
    这条同时钉住"每次切换都按**当前**令牌重新出图", 而不只是"变过一次颜色"。
    """
    # v2 氛围底: 聊天柱各面的底 = scrim 之后的**活星图** —— 页内 rAF 动效
    # (整图呼吸/Lissajous 21~42s)会让同一样点在两轮采样间漂几个灰阶, 15s 生长
    # 节拍还会添新节点。测"切主题回到原样"先把两个变量分开: ①定时器停(不添节点)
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
    """⋯/◇ 的 hover 底 = bg_hover 令牌压在**输入行容器**上 —— 像素级

    为什么要落在真主窗口这个文件里(而不是裸 ChatView 的 test_chat_glass):
    深色档两只键的 hover 可见差 = (bg_hover 10% 白 − bg_card 6% 白) 压在容器上,
    而容器自己也是 6% 白纱 —— 裸 ChatView 没有聊天区深底(抓帧初始化成调色板
    Window 色 #efefef), 两档压在浅底上只差 ≈1/255, 断不出确定性差异; 真主窗口的
    深底上实测 #37304f → #403956(逐通道 9/9/7), 远超阈值。这是边界事实, 别再把它
    简化成"差 1/255 所以不可测"。

    P3C-1 的口径复核登记过"按钮 hover 态(发送键/⋯键/图片键走另一组渐变)未纳入期望
    值, Task 3/4 动输入行时按同一口径补": 发送键那只在 test_chat_glass(实心, 底不
    依赖背景), 这里补 ⋯/◇ 两只(半透明, 得靠深底才断得出)。

    hover 靠 `_pointer_hover` 走**真指针**: Qt6 起合成 Enter 事件推不动 QSS 的
    :hover(见该 helper 的注释)。
    """
    from src.gui import styles
    tk = styles.resolved_tokens()
    cv = main_window.chat_view
    bad = []
    def _key_backdrop(x, y):
        # v2 氛围底: 键下的真实底 = 输入行容器(bg_container)压在氛围底合成
        # (渐变←scrim←柱玻璃)上 —— scrim 横向渐变使同一行不同 x 的底不同,
        # backdrop 必须**逐键按 x 算**, 不能再拿容器左缘一个点代表整行
        return _composite_over(tk["bg_container"],
                               _ambient_chat_base(main_window, x, y))

    for name, btn in (("⋯菜单键", cv.tool_menu_btn), ("图片键", cv.image_btn)):
        x, y = _center(main_window, btn)
        base = _px(main_window, x, y)
        with _pointer_hover(main_window, btn):
            _pump(main_window)
            hover = _px(main_window, x, y)
        _pump(main_window)
        backdrop = _key_backdrop(x, y)
        want_base = _composite_over(tk["bg_card"], backdrop)
        want_hover = _composite_over(tk["bg_hover"], backdrop)
        if _max_channel_delta(base, want_base) > 5:
            bad.append(f"{name} 常态 {base} != bg_card 压在容器底上的 {want_base}")
        if hover == base:
            bad.append(f"{name} 的指针进到按钮上也没翻动 :hover(本用例失去意义)")
        if _max_channel_delta(hover, want_hover) > 5:
            bad.append(f"{name} hover {hover} != bg_hover 压在容器底 "
                       f"{backdrop} 上的 {want_hover}")
    assert not bad, "; ".join(bad)


def test_titlebar_button_hover_fill_follows_the_token_layer(main_window):
    """标题栏三只键的 hover **填充** = 令牌色按 `color_alpha(色, 10)` 压条底 —— 像素级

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
        for obj_name, key in (("titleBarSettings", "primary"),
                              ("titleBarMin", "text_secondary"),
                              ("titleBarClose", "error")):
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
            want = _composite_over_int_alpha(tk[key], bar_bg, 10)
            if hover == base:
                bad.append(f"{mode}/{obj_name} 的指针进到按钮上也没翻动 :hover"
                           f"(本用例失去意义)")
            elif _max_channel_delta(hover, want) > 2:
                bad.append(f"{mode}/{obj_name} hover {hover} != 令牌 {key} 的 "
                           f"color_alpha(…, 10) 压在条底 {bar_bg} 上的 {want}")
    main_window.settings_panel._theme_combo.setCurrentIndex(0)        # 归位
    _pump(main_window)
    assert not bad, "; ".join(bad)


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
        want = styles.resolved_tokens()["primary"]
        got = send_px()
        assert _max_channel_delta(got, want) <= 2, (
            f"{ctx}: 发送键 {got} != 当前角色色 {want}"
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
#  微信状态色：由条下发（P4 微信批次）
# ══════════════════════════════════════════════════════════
# 改前: WeChatController._update_ui 每报一次状态就
#   self._status_label.setStyleSheet("color: #00ff88; ...") —— **9 处硬编码色**
#   直接覆写标题栏里那个 #titleBarWechat。三个后果:
#     ① 切主题/切角色时状态色**不跟**(条重下发了, 但标签自己那层更近, 压过条);
#     ② 那个标签身上**永远挂着一张内联表** —— P4-3 明说"收口点在
#        wechat_controller.py", 当时门禁只能断"构造期"那半边;
#     ③ 色与令牌层无关(#00ff88 / #00e5ff / #ffaa00 都是旧霓虹, 浅色档全不可读)。
# 改后: 控制器只写 **wxState 属性**(改完 unpolish/polish), 色由
#   get_titlebar_style() 的 QLabel#titleBarWechat[wxState="..."] 那组规则下发。
#
# 为什么断言落在"标签解析后的墨色"而不是 QSS 字符串:
#   "字符串里写了 tok['success']" 与 "标签真的解析成了 success"是两回事 ——
#   属性选择器靠 polish 生效, 少了那一步字符串照样绿。

# 期望表: **wxState 取值 → 该取值的令牌键**。故意在测试里重写一遍(不从代码读),
# 于是"改代码不改测试"会红。
#
# ⚠️ 这张表**必须穷尽条上的规则**, 由下面那条集合断言钉住 —— 这条是补洞补出来的:
# 原先它按 **bot 状态** 列表(6 档, 手抄), 而条上规则是 7 档, 漏的 `connecting`
# 恰好是用户最先看到的一档; 更要命的是复核实测 **E1**: bot 加一个新 status +
# `_STATUS` 加一档 + 条上加一条 `[wxState="reconnecting"] { color: #ff0000 }`,
# **14 条门禁全绿** —— 因为"驱动表"是手抄的第二份清单, 没人断言它没漏。
# 补了 connecting 只是补了那一档, 类的洞原样在; 现在改成: 表按 wxState 列,
# 且与规则集**求集合相等**, 少写一档/多一档都红。
_WX_INK_EXPECT = {
    "qr":         "primary",
    "scanned":    "warning",
    "connecting": "warning",     # start() 直接设的本地态, bot 不发它
    "connected":  "success",
    "expired":    "error",
    "error":      "error",
}
# idle **不在**上表里: 它没有专属规则(故意取基础规则的 text_hint)。
_WX_IDLE = ("idle", "text_hint")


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



def _wc_rgb(spec):
    """'#rrggbb' 或 'rgba(r,g,b,a)' → (r, g, b, a)"""
    s = spec.strip()
    if s.startswith("#"):
        return tuple(int(s.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) + (1.0,)
    r, g, b, a = (float(x) for x in s[s.index("(") + 1:s.rindex(")")].split(","))
    return r, g, b, a


def _wc_over(fg, bg):
    """把(可能半透的)fg 叠到实底 bg 上 → '#rrggbb'

    令牌层的容器色在**深色档是 rgba(255,255,255,0.06) 那层白纱, 不是实色**
    (浅色档才是实色 #f7f8fc)。所以"令牌条底"必须先合成出来再量 —— 直接拿
    rgba 去算对比度会解析失败。这里 fg 半透时的底取当前条底, 即"条迁到令牌
    容器色之后看上去是什么"。
    """
    fr, fg_, fb, a = _wc_rgb(fg)
    br, bg_, bb, _ = _wc_rgb(bg)
    mix = lambda f, b: int(round(f * a + b * (1 - a)))
    return "#%02x%02x%02x" % (mix(fr, br), mix(fg_, bg_), mix(fb, bb))


def _wc_lum(hex_str):
    c = [int(hex_str.lstrip("#")[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _wc_ratio(fg, bg):
    a, b = _wc_lum(fg), _wc_lum(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _wx_label(win):
    from PyQt6.QtWidgets import QLabel
    lbl = win._titlebar.findChild(QLabel, "titleBarWechat")
    assert lbl is not None, "标题栏里没有认领 #titleBarWechat"
    return lbl


def _wx_ink(win):
    """#titleBarWechat **解析后**的墨色(QSS 的 color 落在 WindowText 上)"""
    from PyQt6.QtGui import QColor, QPalette
    return QColor(_wx_label(win).palette().color(QPalette.ColorRole.WindowText)).name()


def test_wechat_status_ink_follows_the_token_layer(main_window):
    """条上**每一条** [wxState=...] 规则的墨色逐档等于令牌, 且**状态标签身上零内联表** —— 两档主题都断

    驱动清单**从条上的规则集推导**(不是手抄的状态列表), 并且断言规则集 == 测试里
    写下的期望表的键 —— 于是"新加一档而没写下期望"先红, 而不是默默用一份过期的
    手抄清单放它过去(E1)。`idle` 无专属规则, 单独登记。

    这是 P4-3 留的那半边的门禁: 当时只能断"构造期条上那几件零内联表", 运行期
    WeChatController 一接管就挂上内联表(9 处硬编码), 那条门禁看不见。

    ⚠️ **判据边界(2026-09-21 追认登记, spec §6.2 同步)**: `idle` 的三处调用点都是
    `setText("")` —— 屏幕上没有字, 给它断的对比度是**空断**(判据在、读数无对象)。
    语义追认: expired=error 墨 + `⚠` 字形(沿旧约定) / idle=text_hint。
    """
    from src.gui import styles

    from src.gui.styles import get_titlebar_style
    from src.gui.wechat_controller import WeChatController

    ctrl = main_window._wechat_ctrl
    # qr_ready 会弹模态框(exec_ 挂死离屏会话), 本用例只关心标签 → 换掉
    ctrl._show_qr_dialog = lambda url: None

    # 规则集 —— **驱动清单由它推导, 不再手抄**(手抄的那份会过期, 见 _WX_INK_EXPECT
    # 上面的 E1)。`assert rules == 期望表的键` 是"加了一档必须把期望写下来"的钉子。
    rules = set(re.findall(r'\[wxState="([a-z_]+)"\]',
                           _strip_comments(get_titlebar_style(), "qss")))
    assert rules == set(_WX_INK_EXPECT), (
        f"条上的 wxState 规则与测试写下的期望对不上 ——\n"
        f"  有规则但没写期望(新加的档? 它的墨色无人守): "
        f"{sorted(rules - set(_WX_INK_EXPECT))}\n"
        f"  写了期望但规则没了(被删了?): {sorted(set(_WX_INK_EXPECT) - rules)}")

    # 哪个 wxState 能由 bot 状态经 `_update_ui` 走上(其余只能直接 `_set_state`)
    via = {}
    for _status, (_text, _st) in WeChatController._STATUS.items():
        via.setdefault(_st, _status)

    def fire(state):
        if state in via:
            ctrl._update_ui(via[state], "boomed-detail")
        else:
            ctrl._set_state(state)

    drives = [(st, k) for st, k in sorted(_WX_INK_EXPECT.items())] + [_WX_IDLE]

    bad, seen_bg, seen_ink, low = [], {}, {}, set()
    for idx, mode in ((0, "night"), (1, "day")):
        main_window.settings_panel._theme_combo.setCurrentIndex(idx)
        _pump(main_window)
        tk = styles.resolved_tokens()
        # P5-A: 条底**就是**令牌容器色压在窗口渐变上, 不再是旧 Theme 的 header_bg ——
        # 于是原来那两条口径("对令牌底" / "对当下条底")合而为一: 直接算这一格。
        # 用推导值而不是采样像素, 是因为本用例要跑 7 档 × 2 档, 每档都得是同一块底。
        bar_bg = _bar_fill(main_window, TITLE_PT[1])
        seen_bg[mode] = bar_bg
        for state, key in drives:
            fire(state)
            lbl = _wx_label(main_window)
            sheet = lbl.styleSheet()
            if sheet:
                bad.append(f"{mode}/{state}: 状态标签自带内联表 {sheet!r} —— "
                           f"它会压过条下发的规则(就近级联覆盖)")
            got_state = lbl.property("wxState")
            if got_state != state:
                bad.append(f"{mode}/{state}: wxState={got_state!r}, 该是 {state!r}")
            ink = _wx_ink(main_window)
            want = tk[key]
            if ink != want:
                bad.append(f"{mode}/{state}: 墨色 {ink} != 令牌 {key}={want} "
                           f"(属性选择器没生效? unpolish/polish 漏了?)")
            seen_ink[(mode, state)] = ink
            r_now = _wc_ratio(ink, bar_bg)
            if r_now < 3.0:
                low.add((mode, state, round(r_now, 2)))
        ctrl._update_ui("disconnected", "")      # 每档收尾回 idle

    assert seen_bg["night"] != seen_bg["day"], \
        f"前置: 两档条底相同({seen_bg}), 浅色那一档等于没测"
    assert len(set(seen_ink.values())) >= 2, \
        f"前置: 这些档位的墨色全一样({set(seen_ink.values())}), 判据没有区分度"
    main_window.settings_panel._theme_combo.setCurrentIndex(0)     # 归位
    _pump(main_window)
    assert not bad, "; ".join(bad)

    # 登记残值表 **P5-A 起是空集** —— 这就是它当初写下的那个"会变空"的承诺:
    # 条底迁到令牌 bg_container(#f7f8fc)之后, 浅色档那三格 (#3fd08a / #e8b34b
    # 压 #f7f8fc) 从 2.80:1 变成 3.23:1, 根因(条底还是旧 Theme 的 #ede4ff)消失。
    # 空集 ≠ 放行: 谁的改色让某一格掉回 3:1 以下, 下面这条立刻红。
    REGISTERED_LOW = set()
    assert low == REGISTERED_LOW, (
        f"条底上低于 3:1 的档位变了: {sorted(low)} != 登记 {sorted(REGISTERED_LOW)}\n"
        f"  多了   → 新引入的不可读档位, 不能就这么放行\n"
        f"  少了/变了 → 条底或色已变, 请核后更新这份登记(登记表为空时, 只有'全是空的'"
        f"才算通过)")


def test_wxstate_vocabulary_matches_the_bar_rules(main_window):
    """控制器能设的 wxState 取值域 == 条里 [wxState=...] 的规则域 —— 集合相等

    为什么单来一条(**规格 / 质量两轮复核各自独立点到这同一个洞**): 门禁 2 穷尽的
    是"bot 发出的 status", 而 wxState 是"**控制器的取值域**" —— 两个集合不是一回事。
    `connecting` 由 `start()` 直接 `_set_state("connecting")` 设, 不进 `_STATUS`,
    于是两头都够不着它: 把条上那条规则**整条删掉**, 12 条门禁全绿 —— 而它是用户
    在微信启动时**最先看到**的一档。老毛病: 条上 7 档规则只锁了 6 档。

    `idle` 是**唯一**登记例外(故意不列规则, 取条的基础 text_hint), 所以断
    `(可设取值 - {idle}) == 规则集`; 并**反向**断 idle 不在规则里 —— 谁哪天"顺手"
    给 idle 补一条规则, 静息色就悄悄变了, 这条要拦住。
    """
    from src.gui.styles import get_titlebar_style
    from src.gui.wechat_controller import WeChatController

    wx_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "src", "gui", "wechat_controller.py")
    src = _strip_comments(open(wx_py, encoding="utf-8").read(), "py")
    settable = set(re.findall(r'_set_state\(\s*"([a-z_]+)"', src))
    settable |= {v[1] for v in WeChatController._STATUS.values()}
    rules = set(re.findall(r'\[wxState="([a-z_]+)"\]',
                           _strip_comments(get_titlebar_style(), "qss")))

    IDLE = "idle"
    assert len(rules) >= 6 and len(settable) >= 6, \
        f"前置: 取值域/规则域有一边太小(取值 {sorted(settable)}, 规则 {sorted(rules)}), " \
        f"判据没有区分度"
    # 两侧都先摘掉登记的 idle: 否则"给 idle 补了规则"会先在这里以"规则多了一档"报红,
    # 下面那条**专门为它写的**提示永远打不出来(复核实测 A6b: 它曾是死代码)。
    assert (settable - {IDLE}) == (rules - {IDLE}), (
        f"控制器能设的 wxState 与条上的规则对不上 ——\n"
        f"  设了但没规则(会静默落回基础 text_hint): "
        f"{sorted((settable - {IDLE}) - (rules - {IDLE}))}\n"
        f"  有规则但没人设(死规则): {sorted((rules - {IDLE}) - (settable - {IDLE}))}")
    assert IDLE not in rules, (
        "idle 被补了规则 —— 它的口径是'无专属规则, 取基础 text_hint', "
        "补规则等于改了静息色, 请核后更新这条登记")


def test_wechat_lifecycle_methods_do_not_reattach_inline_sheets(main_window, monkeypatch):
    """start / stop / revoke 三条路径也不许往状态标签上挂内联表

    改前那 9 处硬编码里, 这 3 处正好落在这三条路径上。源码级那条门禁只认
    `#rrggbb` 字面量, **拦不住"取值改走令牌但仍挂内联表"的回归**(质量复核实测:
    把 stop() 改回挂表、取值用令牌, 5 条门禁全绿)。而内联表落在更近一层, 会压过
    条下发的同名属性(复核实测: connected 的 #3fd08a 被压回 text_hint #8b949e)。
    """
    import types
    import src.gui.wechat_controller as wc
    from src.gui import styles

    # start() 会起真线程去连微信 —— 换空壳, 只留"设文案 + 设状态"那两行
    monkeypatch.setattr(wc.threading, "Thread",
                        lambda *a, **k: types.SimpleNamespace(start=lambda: None))
    ctrl = main_window._wechat_ctrl
    tk = styles.resolved_tokens()
    # 方法 → (该跑到的 wxState, 令牌键, 该不该有文案)
    EXPECT = {"start":  ("connecting", "warning",   True),
              "stop":   ("idle",       "text_hint", False),
              "revoke": ("idle",       "text_hint", False)}
    for name, call in (("start", lambda: ctrl.start("银狼")),
                       ("stop", ctrl.stop),
                       ("revoke", ctrl.revoke)):
        call()
        lbl = _wx_label(main_window)
        state, key, has_text = EXPECT[name]
        assert lbl.styleSheet() == "", \
            f"{name}() 往状态标签挂了内联表: {lbl.styleSheet()!r} —— 就近级联覆盖"
        assert lbl.property("wxState") == state, \
            f"{name}() 之后 wxState={lbl.property('wxState')!r}, 该是 {state!r}"
        # 断**墨色**, 不只断"表是空的": 复核实测 B1b/B5 —— 在 start() 里 setPalette
        # (取合法令牌值)照样压过契约色(connecting #e8b34b → #ff5f72), 而 styleSheet
        # 仍为空; 门禁 1 读的**就是**这个调色板量, 所以这不是纸面花样。
        # 顺带兜住 B2b(在 start() 里给条**追加**一条 QLabel#titleBarWechat 规则):
        # connecting 有属性规则会赢, 但 stop() 的 idle 没有 → 它一被改就红在这里。
        ink = _wx_ink(main_window)
        assert ink == tk[key], (
            f"{name}() 之后墨色 {ink} != 令牌 {key}={tk[key]} —— 有东西在更近一层"
            f"覆写了它(setPalette? 给祖先追加了规则?)")
        if has_text:
            # 复核实测 A11: 把 start() 里 "⏳ 连接中..." 整句删掉, 14 条门禁全绿
            assert lbl.text().strip(), f"{name}() 之后文案是空的(用户看不到任何提示)"
        else:
            assert lbl.text() == "", f"{name}() 之后该清空文案, 现在是 {lbl.text()!r}"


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


def _bare_selectors(sheet):
    """表里**逐段**没被 `#objectName` 锚住的选择器(裸类型 / 裸声明)

    与 `tests/test_toast_pet_surfaces.py::_is_scoped` 同一口径, 刻意在本文件里
    再写一份小的: 两个文件各自独立可跑, 不互相 import(测试模块之间耦合会让
    "跑单文件"这件事突然失效)。

    ⚠️ 两个方向都踩过: **过严** = 要求"整串以 # 开头", 于是合规的 `QLabel#ToastMsg`
    (类型 + objectName, 比裸 `#ToastMsg` 还窄)被判违规; **过松** = 只看整串含不含
    `#`, 于是 `#Dlg QLabel` 里那个裸类型被放过。
    """
    out = []
    sheet = _strip_comments(sheet, "qss")
    if not sheet.strip():
        return out
    # 花括号**之外**的裸声明也要报 —— 它与花括号**里面**那种作用域完全一样
    # (本控件 + 全部子孙, 等价 `*{...}`), 只是写法不同。漏掉这一半的话,
    # `title.setStyleSheet("color: X; font-weight: bold;")` 这种整张表就是裸
    # 声明的写法一个字符都扫不到(实测量过: 改前它确实全绿)。
    if "{" not in sheet:
        return [sheet.strip()[:60]]
    tail = sheet.rsplit("}", 1)[-1].strip()
    if tail:
        out.append(f"<花括号之后的裸声明> {tail[:60]!r}")
    for chunk in re.findall(r"([^{}]+)\{", sheet):
        for sel in (s.strip() for s in chunk.split(",")):
            if not sel:
                continue
            parts = [p for p in re.split(r"[\s>+~]+", sel) if p]
            if not parts or not all("#" in p for p in parts):
                out.append(sel)
    return out


def test_qr_dialog_uses_tokens_and_qualified_selectors(main_window, monkeypatch):
    """扫码弹窗: 每个颜色都得是令牌取值、按钮表必须 #objectName 限定

    exec_ 换成空实现 —— 模态框在离屏会话里会挂死(同 _dispose_window 的注记)。
    """
    import re
    from PyQt6.QtWidgets import QDialog, QPushButton, QWidget
    from src.gui import styles

    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    main_window._wechat_ctrl._show_qr_dialog("https://example.invalid/qr")

    dialogs = [d for d in main_window.findChildren(QDialog)
               if d.windowTitle() == "微信扫码登录"]
    assert dialogs, "弹窗没建出来(或被 exec_ 的替身吃掉了)"
    dlg = dialogs[-1]
    tk = styles.resolved_tokens()
    r = tk["radius"]["button"]

    bad = []
    # 每项 = (谁, 样式表, 文本)。两样都不能只看一边:
    #   · **文本必须一起查** —— 链接那行的色写在 `<a href=... style="color: ...">`
    #     里, 只看 styleSheet() 会整个漏掉它(复核实测: 标题改成非令牌色, 门禁全绿)。
    #   · **子控件要枚举全** —— 改前只扫 QLabel 和两只点名的按钮, 复核往弹窗里塞
    #     一个别的类型的子控件(自带硬编码色)就完全看不见(实测 D3/D6)。
    # 于是这里把弹窗自己和**每一个**子控件都收进来, 不再点名类型。
    sheets = [(dlg, "弹窗", dlg.styleSheet(), "")]
    for i, w in enumerate(dlg.findChildren(QWidget)):
        who = w.objectName() or f"{type(w).__name__}#{i}"
        sheets.append((w, who, w.styleSheet(),
                       w.text() if hasattr(w, "text") else ""))
    for name in ("wxQrCopy", "wxQrClose"):
        if dlg.findChild(QPushButton, name) is None:
            bad.append(f"弹窗里没有认领 #{name} 的按钮")
    # 令牌**取值**的词表 —— 表里每个颜色都得是其中一员。
    # 不能断"表里没有 #rrggbb": 令牌本身就是 #rrggbb 字符串, 插值进 f-string 之后
    # 当然是字面量, 这种断法**永远不可能绿**(本用例改前就是这么写的, 从没跑过 ——
    # 被 -k 过滤静默 deselect 了)。真正的判据是"这个色**来自**令牌": 于是写死
    # #00e5ff 会因为不在词表里而红, 令牌插值照样绿。
    vocab = set()

    def _collect(o):
        if isinstance(o, str):
            vocab.add(o)
        elif isinstance(o, dict):
            for v in o.values():
                _collect(v)

    _collect(tk)

    # 还没被令牌"吃掉"的色值写法 = 硬编码。三种写法都要抓: #hex / rgb()·hsv()
    # 这类函数写法 / 命名色(red 这种)。命名色只看**声明的值**, 不看选择器 ——
    # 混扫会把 QLabel 之类当色(这里恰好没有这种词, 但值/选择器混扫本身就是错口径)。
    LIT = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|\bhs[vla]a?\([^)]*\)")
    KW = re.compile(r"^(?:red|green|blue|white|black|gray|grey|orange|yellow|purple|"
                    r"pink|cyan|magenta|silver|navy|teal|lime|aqua|fuchsia|maroon|olive)$")

    for w, who, sheet, text in sheets:
        # **认领的名字必须真的用上**: 自带表里至少要有一条规则点名这个控件自己。
        # 否则"把 #wxQrTitle 写成 #wxQrHint"这种错配(色是令牌、选择器也都限定了)
        # 全绿 —— 而它渲染出来是**根本没有样式**(QLabel 回落调色板黑), 正是
        # 这个仓"字符串层全绿、渲染层全错"的老病。认领名字这件事必须闭到环上。
        own = w.objectName()
        if sheet and own:
            sels = [s.strip()
                    for chunk in re.findall(r"([^{}]+)\{", _strip_comments(sheet, "qss"))
                    for s in chunk.split(",")]
            if not any(re.search(r"#%s(?![A-Za-z0-9_])" % re.escape(own), s)
                       for s in sels):
                bad.append(f"{who} 自带表里没有一条规则点名它自己 —— "
                           f"认了名字却没接上: {sels}")
        sheet = _strip_comments(sheet, "qss")   # 注释里的色号能满足子串断言(D8)
        blob = sheet + text
        residual = blob
        for v in sorted(vocab, key=len, reverse=True):
            residual = residual.replace(v, "")
        for lit in LIT.findall(residual):
            bad.append(f"{who} 里有非令牌取色 {lit}: {blob!r}")
        for prop, val in re.findall(r"([\w-]+)\s*:\s*([^;{}]*)", sheet):
            for part in val.replace(",", " ").split():
                if KW.match(part.lower()):
                    bad.append(f"{who} 的 {prop} 用了命名色 {part}(不是令牌): {val!r}")
        # 裸选择器检查**不再豁免弹窗表**: 弹窗自己那两条裸 QDialog{}/QLabel{}
        # 是有意留的(它自成一棵树), 但裸 QPushButton 会连按钮一起匹配 —— 改前
        # 的豁免让"弹窗表里塞一条裸 QPushButton 规则"完全看不见(复核实测 NC3)。
        # `[,{:[` 要含 `:` —— 否则 `QPushButton:hover {` 这种形态漏掉(实测 NC2,
        # 而改前 hover 规则**正是这个写法**)。
        #
        # ⚠️ 2026-09-14 再收一档("关类不关档"): 原来是**点名 QPushButton**, 于是
        # 同一个洞里换个类型(QLabel / QDialog / QFrame...)照样瞎; 而当时弹窗表里
        # 就有两条裸 QDialog{}/QLabel{}(那条豁免注释自己都写着"是有意留的")。
        # 现在改成**逐段**要求 `#objectName`: 只要有一段是裸类型就判违规。
        # 判据与 `tests/test_toast_pet_surfaces.py::_is_scoped` 同一口径(过严的
        # 那一半 —— "整串以 # 开头" —— 见那边的 `test_scoped_selector_criterion_itself`)。
        for sel in _bare_selectors(sheet):
            bad.append(f"{who} 用了裸选择器 {sel!r}(会匹配本控件子树), "
                       f"必须逐段 #objectName 限定")

    def _hv_block(sh, sel):
        """取出 `sel:hover { ... }` 那**一块**的内容 —— 不是"从 :hover 往后全要"

        改前用 `sh.split(":hover", 1)[-1]`, 把 hover **之后**的所有规则都算进来:
        复核在末尾追一条 `#wxQrCopy:disabled { color: <token primary>; }` 就能喂饱
        断言(实测 D9)。
        """
        m = re.search(re.escape(sel) + r":hover\s*\{([^}]*)\}", sh)
        return m.group(1) if m else None

    # 墨色语义: 复制 → primary; 关闭 → error(与标题栏 ✕ 同一语义)
    for name, want, why in (("wxQrCopy", tk["primary"], "primary"),
                            ("wxQrClose", tk["error"], "error(与标题栏 ✕ 同一语义)")):
        b = dlg.findChild(QPushButton, name)
        if b is None:
            continue                       # 上面已经记过"没认领"
        sh = _strip_comments(b.styleSheet(), "qss")
        if f"border-radius: {r}px" not in sh:
            bad.append(f"「{name}」的圆角不是 radius 目录的 button={r}: {sh!r}")
        hv = _hv_block(sh, f"QPushButton#{name}")
        if hv is None:
            bad.append(f"「{name}」没有 `QPushButton#{name}:hover` 规则: {sh!r}")
            continue
        # 断到**字段**: 只在 hover 里找令牌的话, "边框换了、字色没换"这种半改法
        # 看不见(复核实测 NC4)。且必须正则锚 `color` 左边界 —— 子串写法下
        # `border-color: X` 会把 `color: X` 那条也喂绿, 只改一半照样过。
        for prop in ("color", "border-color"):
            if not re.search(r"(?<![\w-])" + prop + r"\s*:\s*" + re.escape(want), hv):
                bad.append(f"「{name}」hover 的 {prop} 没取令牌 {why}: {hv!r}")

    dlg.deleteLater()
    assert not bad, "; ".join(bad)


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
      ① **硬判据**(对**全部**样本, 两个平台都成立): 墨迹 ≤ **盒子高** —— 越过盒子就是
         真的被切, 与"回退到哪支字体"无关(离屏 19 ≤ 22, windows 16 ≤ 22)。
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

    def _boxes(w):
        """(盒子高, 可用高) —— 可用 = 盒 − 2×边框 − 2×上下 padding, 从**它自己的表**解析"""
        qss = w.styleSheet()
        mb = re.search(r"border:\s*(\d+)px", qss)
        mp = re.search(r"padding:\s*(\d+)px\s+(\d+)px", qss)
        assert mb and mp, f"徽章自带表里没有边框/padding(表被改了?): {qss!r}"
        bw, pad_v = int(mb.group(1)), int(mp.group(1))
        assert pad_v > 0, "自检: 上下 padding 解析成 0 ⇒ 设计判据退化成硬判据, 白守一层"
        return w.height(), w.height() - 2 * bw - 2 * pad_v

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
                    assert bh <= box, (
                        f"base={base}: 徽章文字 {t!r} 墨迹 {bw_}x{bh} **越过盒子** {box}px "
                        f"⇒ 文字真的被切了(设计值 px={b.font().pixelSize()})")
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
                assert bh <= box, (
                    f"base={base}: 真窗口徽章 {b.objectName() or type(b).__name__} 的"
                    f"{b.text()!r} 墨迹 {bw_}x{bh} 越过盒子 {box}px(调用点改过高度/字号?)")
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


def test_window_base_follows_the_persona_override(main_window):
    """窗口底/渐变既跟主题、也跟**角色**(普瑞赛斯的紫底例外)—— 逐角色像素

    为什么单来一条(P5-A 落地时当场撞出来的真缺陷): 令牌层把"角色例外"揉进了
    `bg_start`/`bg_end` —— 普瑞赛斯的 `PersonaAccent.bg_override`(**仅深色档**)会在
    `resolve()` 里换掉这两个值, 于是窗口底**不只是主题面**。而窗口底原先只烘在
    `apply_theme()` 一个出口上, 切角色没人重发: 实测启动后(角色=普瑞赛斯)窗口底仍是
    **银狼的蓝灰** `#101622`(y=400, 正好是 base 渐变在 0.533 处的插值), 而同一刻
    令牌层已是普瑞赛斯的紫 `#120c2b` —— 要手动切一次主题才变。P5-A 之前不露馅,
    是因为旧 `Theme` 的底色与角色无关。

    两半都断: ①深色档逐角色的像素 == 该角色令牌渐变的插值, 且三个角色**不全同**
    (前置: 判据有区分度) ②浅色档**不**吃这个例外(三个角色全同 == base 渐变)。
    切主题那一半由 `_surfaces` 的"聊天区底"逐主题守着, 本用例不重复。
    """
    from src.gui import styles
    from src.gui.design_tokens import resolve, resolve_accent

    def base_px():
        # 批 N7: 聊天区像素来自氛围底(不随 persona 变), 改从标题栏取
        # （标题栏 still 透出窗口渐变 via bg_container）
        return _px(main_window, *TITLE_PT)

    def assert_is_current(ctx):
        # 批 N7: persona bg_override 从标题栏验证（标题栏透出窗口渐变
        # via bg_container; 氛围底画布盖住了聊天区的窗口渐变）
        got, want = base_px(), _bar_fill(main_window, TITLE_PT[1])
        assert _max_channel_delta(got, want) <= 4, (
            f"{ctx}: 标题栏底 {got} != 当前令牌渐变 {want}"
            f"(当前角色 {styles.get_persona_accent()})")

    # 前置(纯令牌层, 不含 Qt): 深色档普瑞赛斯的底与别人不同; 浅色档相同 ——
    # 这正是 spec "bg_override 仅深色生效" 的口径, 也是下面两段像素断言的依据。
    p_key = resolve_accent("普瑞赛斯").key
    dark_p = resolve(p_key, "dark")
    dark_w = resolve("silver_wolf", "dark")
    light_p = resolve(p_key, "light")
    light_w = resolve("silver_wolf", "light")
    assert dark_p["bg_start"] != dark_w["bg_start"], \
        "令牌层里普瑞赛斯没有深色底例外了 —— 本用例失去意义"
    assert light_p["bg_start"] == light_w["bg_start"], \
        "令牌层把普瑞赛斯的底例外漏进浅色档了"

    personas = ("银狼", "普瑞赛斯", "流萤")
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
            assert_is_current(f"{mode}/切到{persona}后")
            seen[persona] = base_px()
        if mode == "dark":
            assert len(set(seen.values())) >= 2, (
                f"前置: 深色档三个角色的窗口底像素全一样({seen})"
                f" —— 判据没有区分度, 这条门禁等于没测")
        else:
            assert len(set(seen.values())) == 1, (
                f"浅色档三个角色的窗口底应当同色(例外仅深色生效), 实测 {seen}")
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


def test_window_base_pixels_turn_with_the_token(main_window, monkeypatch):
    """BG_ANGLE 拨到 90°(水平) ⇒ **画出来的那层**必须跟着转轴

    上一条只证明"表里写了", 不证明"画的就是那层" —— 本仓栽过这种跟头(规则全绿、
    渲染全错)。所以落在像素上: 同一 y 上取左右两个 x, 竖直档它们应当**同色**、
    水平档必须**不同色**。两档都量, 才不至于被"某处像素恰好不动"骗过。

    变异: 坐标改回硬写 ⇒ 水平档那一半红(两个 x 仍然同色)。
    """
    from src.gui import design_tokens as dt

    # 批 N7: 氛围底(QPainter 不透明)盖住 content 区的窗口渐变 —— 窗口渐变
    # 改从标题栏行采样（标题栏 42px 内, y=20 是条的中线, x=500/900 在
    # 品牌字与设置键之间的空白区, 无文字/控件）; 竖直档同 y 同色 /
    # 水平档不同色的判据照旧成立
    xs = (500, 900)
    y = 20

    def gap():
        _pump(main_window)
        img = main_window.grab().toImage()
        assert 0 <= xs[0] < xs[1] < img.width() and 0 <= y < img.height(), \
            f"前置: 采样点越界(窗口 {img.width()}x{img.height()}, 采样 x={xs}@{y})"
        a, b = img.pixelColor(xs[0], y), img.pixelColor(xs[1], y)
        return (max(abs(a.red() - b.red()), abs(a.green() - b.green()),
                    abs(a.blue() - b.blue())), a.name(), b.name())

    d0, a0, b0 = gap()
    assert d0 <= 2, (
        f"前置: 竖直档下同一 y 的 x={xs[0]}/{xs[1]} 本该同色, 却差 {d0}({a0}/{b0})"
        f" —— 采样点压到别的东西上了(气泡?), 换个点再来")

    orig = dt.BG_ANGLE
    monkeypatch.setattr(dt, "BG_ANGLE", 90)
    try:
        main_window._apply_window_base()
        d1, a1, b1 = gap()
        assert d1 > 2, (
            f"BG_ANGLE 拨到 90°(水平)了, 同一 y 上 x={xs[0]} 与 x={xs[1]} 仍同色"
            f"({a1}/{b1}) —— 画的不是那张表, 像素没跟着常量转轴")
    finally:
        monkeypatch.setattr(dt, "BG_ANGLE", orig)
        main_window._apply_window_base()


def test_qr_dialog_sits_on_an_opaque_overlay_base(main_window, monkeypatch):
    """扫码弹窗的底 = 令牌 `overlay_bg`, 且**不透明** —— 顶层窗口底下没有可透的层

    为什么是 overlay 而不是 bg_card(P5-A): 深色档 `bg_card`/`bg_container` 都是
    `rgba(255,255,255,0.06)` 的**纱**, 语义是"压在别的东西上"; 而弹窗是**顶层窗口**,
    底下什么都没有。实测(改前, 现场探针): 弹窗底渲染成 `#1d1d1d`, 而同一次采样里
    调色板 Window 还是 `#ffffff` —— 说明那不是"纱压在某层上"的结果, 就是纱退化的样子
    (浅色档恰好没事, 因为浅色 bg_card 是不透明的 #ffffff —— 所以这个洞只在深色档露)。
    spec §5 抽屉那行的理由("必须不透明, 否则下层内容透上来")对顶层弹窗**逐字适用**;
    §3.1 的 `overlay_bg`(#0d1117)本来就是为它准备的格子。

    断三层: ①令牌本身不透明(解析出的第 4 位满) ②弹窗**真身**的像素 == 它
    ③它是顶层窗口("底下没有层"才是本用例成立的前提, 别哪天把它塞进某个容器里)。
    """
    from PyQt6.QtWidgets import QDialog

    from src.gui import styles

    tok = styles.resolved_tokens()
    assert _parse_color(tok["overlay_bg"])[3] == 255, \
        f"overlay_bg 不是不透明色: {tok['overlay_bg']!r} —— 顶层弹窗要的就是不透明底"

    ctrl = main_window._wechat_ctrl
    real = ctrl._show_qr_dialog
    # 模态框在无人值守时会挂死 —— monkeypatch 会自动还原, 别手写 try/finally 改 Qt 类
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    try:
        real("https://example.invalid/qr")
    finally:
        ctrl._show_qr_dialog = real
    dlg = [d for d in main_window.findChildren(QDialog)
           if d.windowTitle() == "微信扫码登录"]
    assert dlg, "没找到扫码弹窗"
    dlg = dlg[-1]
    assert dlg.isWindow(), f"扫码弹窗不是顶层窗口({dlg.parentWidget()}) —— 本用例的前提没了"
    dlg.show()
    _pump(main_window)
    from PyQt6.QtGui import QColor
    img = dlg.grab().toImage()
    # 弹窗底**不透明**, 所以 grab() 单独渲染它就是最终像素(半透明底才会退化, 见下)
    got = QColor(img.pixel(img.width() // 2, 8)).name()   # 上边距里, 避开任何子控件
    assert _max_channel_delta(got, tok["overlay_bg"]) <= 2, (
        f"扫码弹窗底 {got} != 令牌 overlay_bg {tok['overlay_bg']}"
        f"(模式 {tok['mode']})—— 半透明白纱当顶层底会退化(实测 #1d1d1d)")
    dlg.close()
    _pump(main_window)


def test_neon_divider_takes_the_persona_accent_at_low_alpha(main_window):
    """条下沿那道 3px = **角色色低透明度**, 且切角色会重画 —— 像素级

    P5-A 之前它读旧 `Theme` 的 `neon_cyan`/`neon_pink`: 与角色无关(切角色纹丝不动),
    而且那两件是**霓虹常量**, 不是任何令牌 —— 这条 chrome 上第三个取色出口。
    现在两行都取 `resolved_tokens()["primary"]`(已按模式折叠), 只差 alpha。

    ⚠️ 它是自绘件 + **没有定时器**(与 NeonRing 不同): 只在 resize/曝光时重画, 所以
    切主题/切角色必须有人显式 `update()`。本用例断的就是这个 —— 只断"色对"会漏掉
    "切了角色但没人重画"那一半(那正是改前"不跟角色"的机制)。

    判据(不用猜抗锯齿的覆盖率): 把实测像素对"角色色 ↔ 它身后的中央渐变"做**最小二乘
    拟合**, 解出 alpha 与逐通道残差 —— 残差小 ⇒ 这个像素**就是**那个角色色按某个
    alpha 压出来的(换回青色/品红/任何别的色相残差立刻变大); alpha 落在低透明度区间
    ⇒ 它是一条"看得见但不刺眼"的线。实测拟合值记在下面两条断言里。
    """
    from PyQt6.QtCore import QPoint

    from src.gui import styles

    d = main_window._neon_divider
    assert d is not None and d.height() == 3, \
        "分隔线高度必须是 3px —— glass_drawer 的实测锚点 (48,123) 钉在它上面"

    def band(x_off, y_off):
        p = d.mapTo(main_window, QPoint(x_off, y_off))
        return _px(main_window, p.x(), p.y()), _central_gradient_at(main_window, p.y())

    def fit(measured, primary, backdrop):
        t, b, m = _parse_color(primary), _parse_color(backdrop), _parse_color(measured)
        den = sum((t[i] - b[i]) ** 2 for i in range(3))
        num = sum((m[i] - b[i]) * (t[i] - b[i]) for i in range(3))
        a = num / den if den else 0.0
        resid = max(abs(b[i] + a * (t[i] - b[i]) - m[i]) for i in range(3))
        return a, resid

    mid = d.width() // 2                      # 渐变中段 = 该行 alpha 的峰值
    row = {}
    # 绝对区间只管"看得见 / 不刺眼"; 精确到小数的那条留给下面的**两线之比** ——
    # 1px 线画在整数 y 上时, 抗锯齿把它按**半格覆盖**摊到相邻两行(实测: 上线的
    # 拟合 alpha = 0.295, 正好是 150/255 的一半), 所以绝对值随渲染细节走, 而两行
    # 被摊掉的比例相同 ⇒ 比值稳定(150/80 = 1.875)。
    for y_off, lo, hi, label in ((0, 0.15, 0.75, "上线"), (2, 0.05, 0.45, "下线")):
        tk = styles.resolved_tokens()
        got, backdrop = band(mid, y_off)
        a, resid = fit(got, tk["primary"], backdrop)
        row[label] = (got, a, resid)
        assert resid <= 3, (
            f"{label} 不是角色色 {tk['primary']} 压出来的(残差 {resid}, alpha {a:.3f}, "
            f"像素 {got}, 底 {backdrop}, 角色 {styles.get_persona_accent()}) —— "
            f"换回旧霓虹青/品红就会这样")
        assert lo <= a <= hi, (
            f"{label} 的 alpha {a:.3f} 不在低透明度区间 [{lo}, {hi}](像素 {got}, "
            f"底 {backdrop}) —— 太低=看不见, 太高=一根荧光棒")

    ratio = row["上线"][1] / row["下线"][1]
    assert 1.875 * 0.8 <= ratio <= 1.875 * 1.2, (
        f"上下两线的 alpha 之比 {ratio:.2f} 偏离设计的 150/80=1.875(实测 "
        f"上线 {row['上线'][1]:.3f} / 下线 {row['下线'][1]:.3f})"
        f" —— 两行被画成同一个浓度了?")

    # ⚠️ 下面这半**像素断不了**(变异实测 M33): `_pump()/_px()` 走 `grab()`, 它会
    # **强制整树重画** —— 把 `_refresh_titlebar()` 里那行 `update()` 删掉, 17 条门禁
    # 全绿(连下面"切角色像素必须变"都照样过)。而真实路径上没有 grab(): 自绘件 +
    # 无定时器 ⇒ 没人踢它就可能停在旧色上。所以这一格换口径断**接线本身** ——
    # 拿替身记一笔, 看两条刷新漏斗到底有没有踢它(主题那条与角色那条都要)。
    kicked = []
    real_update = d.update                       # 先留真身: 替身照样要把脏标记打上
    d.update = lambda *a, **k: (kicked.append(a), real_update(*a, **k))
    try:
        main_window._refresh_titlebar()          # 角色漏斗
        assert kicked, (
            "切角色的刷新漏斗(_refresh_titlebar)没有踢分隔线 update() —— "
            "它自绘且无定时器, 会停在旧角色的色上")
        kicked.clear()
        main_window._refresh_theme_surfaces()    # 主题漏斗
        assert kicked, (
            "切主题的刷新漏斗(_refresh_theme_surfaces → _refresh_titlebar)"
            "没有踢分隔线 update()")
    finally:
        d.update = real_update

    # 切角色必须**重画**(自绘件 + 无定时器 ⇒ 靠 _refresh_titlebar 里那一脚 update)
    before = row["上线"][0]
    main_window._update_persona_ui("流萤")
    _pump(main_window)
    assert styles.get_persona_accent() == "flare", "切角色没进令牌层, 本用例失去意义"
    after, backdrop = band(mid, 0)
    assert after != before, (
        f"切角色后分隔线像素没变(仍 {before}) —— 没人 update(), 它停在旧角色的色上")
    a2, resid2 = fit(after, styles.resolved_tokens()["primary"], backdrop)
    assert resid2 <= 3 and a2 > 0.05, (
        f"切角色后分隔线不是新角色色压出来的(残差 {resid2}, alpha {a2:.3f}, 像素 {after})")
    main_window._update_persona_ui("银狼")      # 归位(与本文件其它用例同一习惯)
    _pump(main_window)


def test_neon_divider_follows_the_theme_axis_too(main_window):
    """条下沿那道 3px 在**两档主题**下都得是**当档**的 primary —— 只跑深色档不算数

    它取的是 `resolved_tokens()["primary"]`, 而这个键**已按模式折叠**
    (`design_tokens.py:278`: `light_primary if is_light else primary`)。这正是"迁到
    令牌层"比旧 `Theme` 霓虹常量多出来的那一半: 旧实现两档下都是同一根青→品红的线,
    与模式无关、也与角色无关。

    它比上面那条 `..._takes_the_persona_accent_at_low_alpha` 多管一条轴: 那条 fit 的
    是**当时活着**的 token(深浅两档它都对, 但它从没切过档), 且切角色那半只切到流萤。
    **两条合起来**: 那条管**角色**轴, 本条管**模式**轴。

    ⚠️ 本条的 `resid` 抓的是**取色来源**, 不是"重画没重画" —— `_pump()` 走 `grab()`,
    它会强制整树重画, 于是"漏了刷新钩子"在像素上根本看不见(仓里那条已知的洞)。
    刷新钩子由上面那条的 **spy** 覆盖(`_refresh_titlebar` 两条漏斗各踢一次
    `update()` 的替身断言), 本条不重复它, 也不假装覆盖了它。

    变异: 把 `accent_color()` 改成构造期烘一次、缓存起来 —— fixture 在深色档构造,
    缓存值正好等于深色档的 primary ⇒ 上面那条与全量都照样绿, **只有本条红**。
    """
    from PyQt6.QtCore import QPoint

    from src.gui import styles
    from src.gui.design_tokens import resolve

    d = main_window._neon_divider
    assert d is not None and d.height() == 3, "前置: 那不是标题栏下沿的 3px 分隔线"

    persona = styles.get_persona_accent()
    want_dark = resolve(persona, "dark")["primary"]
    want_light = resolve(persona, "light")["primary"]
    assert want_dark != want_light, (
        f"前置: 角色 {persona} 两档主色相同({want_dark}), 本条没有区分度")

    def fit(measured, primary, backdrop):
        t, b, m = _parse_color(primary), _parse_color(backdrop), _parse_color(measured)
        den = sum((t[i] - b[i]) ** 2 for i in range(3))
        num = sum((m[i] - b[i]) * (t[i] - b[i]) for i in range(3))
        a = num / den if den else 0.0
        resid = max(abs(b[i] + a * (t[i] - b[i]) - m[i]) for i in range(3))
        return a, resid

    mid = d.width() // 2                      # 渐变中段 = 该行 alpha 的峰值

    def band():
        p = d.mapTo(main_window, QPoint(mid, 0))
        return _px(main_window, p.x(), p.y()), _central_gradient_at(main_window, p.y())

    try:
        main_window._on_theme_switch("night")
        _pump(main_window)
        assert styles.resolved_tokens()["mode"] == "dark", "前置: 没切到深色档"
        got_dark, back_dark = band()
        a_d, r_d = fit(got_dark, want_dark, back_dark)
        assert r_d <= 3, (
            f"深色档的分隔线不是当档 primary {want_dark} 压出来的(残差 {r_d}, "
            f"alpha {a_d:.3f}, 像素 {got_dark}, 底 {back_dark})")

        main_window._on_theme_switch("day")
        _pump(main_window)
        assert styles.resolved_tokens()["mode"] == "light", "前置: 没切到浅色档"
        got_light, back_light = band()
        a_l, r_l = fit(got_light, want_light, back_light)
        assert r_l <= 3, (
            f"浅色档的分隔线不是**当档** primary {want_light} 压出来的(残差 {r_l}, "
            f"alpha {a_l:.3f}, 像素 {got_light}, 底 {back_light}) —— 把色在构造期烘死、"
            f"或写死深色档那个 {want_dark} 就会这样")
        assert a_l > 0.05, (
            f"浅色档的分隔线 alpha {a_l:.3f} 太低(像素 {got_light}, 底 {back_light})"
            f" —— 可见性没了")
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")           # 归位(与本文件其它用例同一习惯)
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


class _StubEff:
    """只为 _pet_is_drawing 造一个数字 —— Qt 对象一个都不碰"""

    def __init__(self, op):
        self._op = op

    def opacity(self):
        return self._op


def test_the_sample_points_stay_clear_of_the_input_row_chibi(main_window):
    """采样点不得落在**桌宠**身上 —— 正控 + 负控 + 活矩形自检(D6 加固, 2026-09-16)

    那条间歇红(9 跑红 2 次、44 连跑不复现)的证据指向: 失败帧里桌宠左移了约 8px,
    正好压住 CONTAINER_PT ⇒ 量到的是桌宠的抗锯齿边缘(#3f2a63 vs 期望 #201a37)。
    桌宠鼠标穿透 ⇒ childAt() 看不见它 ⇒ 那条护栏拦不住, 症状长成"颜色莫名其妙不对"。

    本条**不消除**那条间歇红(它是环境/时序敏感的, 我复现不出来), 只把下一次出现时
    的那句话从"颜色不对"换成"你量到桌宠了"。**采样点今天一个都不在桌宠上**也是判据
    —— 否则这条护栏自己会变成假红制造机。
    """
    from PyQt6.QtCore import QPoint

    main_window._update_persona_ui("银狼")
    _pump(main_window)
    pet = main_window.chat_view.chibi_label
    rect = _pet_rect(main_window)
    assert rect is not None, (
        "前提变了: 此刻量不到桌宠矩形(不可见/全透明) —— 那条护栏正在**静默空跑**")

    # 活矩形自检: 换一种算法(全局坐标相减)再算一遍, 两种算法必须一致,
    # 否则下面那几条正控验的是一块**想象中**的矩形
    tl = pet.mapToGlobal(QPoint(0, 0))
    org = main_window.mapToGlobal(QPoint(0, 0))
    assert rect == (tl.x() - org.x(), tl.y() - org.y(), pet.width(), pet.height()), (
        f"mapTo(win) 与全局坐标相减对不上: {rect} vs "
        f"{(tl.x() - org.x(), tl.y() - org.y(), pet.width(), pet.height())}")

    cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
    # ① 判据会响: 桌宠正中那个点必须当场判"压在桌宠上"
    with pytest.raises(AssertionError, match="桌宠"):
        _assert_points_clear_of_the_pet("planted", [("植入点", (cx, cy))], rect)
    # ② 判据不空响: 同一批点, 没有桌宠(rect=None)时必须过
    _assert_points_clear_of_the_pet("planted", [("植入点", (cx, cy))], None)
    # ③ 边界是半开区间: 左边界外 1px / 下边界外 1px 都不算压住
    _assert_points_clear_of_the_pet(
        "planted", [("左外", (rect[0] - 1, cy)), ("下外", (cx, rect[1] + rect[3]))],
        rect)
    # ④ "画不画"那一条(淡出停在 0 **不** hide() ⇒ 矩形还在但不画): 判据必须跟着哑,
    #    而"没有效果器"是**全亮**(不是"没量到"), 必须算在画
    assert not _pet_is_drawing(_StubEff(0.0)), "全透明时还判在画 ⇒ 会给主用例制造假红"
    assert _pet_is_drawing(None), "没有效果器 = 全亮, 必须算在画"
    assert _pet_is_drawing(_StubEff(0.3)), "淡入途中(0.3)是在画的, 不能当成透明"
    # ⑤ 今天这张采样点表**一个都不在桌宠上** —— 上面几条只证明判据会响, 这条证明它
    #    今天是哑的
    _assert_points_clear_of_the_pet(
        "今天", [(n, pt) for n, pt, _, _, _ in _surfaces(main_window)], rect)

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
