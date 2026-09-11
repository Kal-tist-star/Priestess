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
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication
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
    for name in ("_auto_start_wechat", "_check_api_health", "_update_realtime_info",
                 "_db_health_check"):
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
    from PyQt5.QtCore import QEvent
    from src.gui import styles as _styles
    from PyQt5.QtCore import QTimer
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
        qapp.sendPostedEvents(None, QEvent.DeferredDelete)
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
    from PyQt5.QtCore import QTimer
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
    from PyQt5.QtGui import QColor
    return QColor(win.grab().toImage().pixel(x, y)).name()


def _pump(win):
    """让一次主题切换真的画出来(改样式表只是脏了, 不重绘就量不到)"""
    from PyQt5.QtWidgets import QApplication
    QApplication.processEvents()
    win.grab()
    QApplication.processEvents()


def _center(win, widget):
    """控件在窗口坐标系里的**活**几何中心(布局一动它就跟着走)"""
    c = widget.mapTo(win, widget.rect().center())
    return (c.x(), c.y())


# 固定采样点(1200x750 的默认窗口几何下量得, 见 main_window.init_ui 的 setGeometry)。
# 三个按钮类控件不用固定坐标 —— 用 _center() 取活几何中心, 布局变了自己会跟。
CHAT_PT = (600, 400)        # 聊天区底(消息滚动区)
INPUT_PT = (600, 700)       # 输入框(QTextEdit)
CONTAINER_PT = (52, 700)    # 输入行容器自己的左内边距(输入框左边那 12px)
TITLE_PT = (600, 20)        # 标题栏底(y=20 落在 42px 高的条内)
HEADER_PT = (600, 83)       # 角色头部底(45+78 之内)


def _surfaces(win):
    """采样点表: (名字, 窗口坐标, 期望色函数, 该点应落在的控件)

    期望色**一律从当前主题推导**, 不写死色号 —— 令牌将来调色不会让门禁变红:

    | 面 | 样式来源 | 期望色 |
    |---|---|---|
    | 聊天区底 | get_scrollable_style() 的 QScrollArea background | bg_gradient_start |
    | 输入框 | ChatView.refresh_theme() 里 QTextEdit 的 background | bg_card **或** bg_hover |
    | ⋯菜单键 / 图片键 | 同上(QPushButton background) | bg_card |
    | 输入行底 | get_input_area_style() 的 #inputContainer | header_bg |
    | 标题栏 | get_titlebar_style() 的 #titleBar | header_bg |
    | 角色头部 | get_persona_header_style() 的 #personaHeader | header_bg |

    输入框为什么收两个色(P3C-1e): 它的 QSS 有 `QTextEdit:focus { background:
    bg_hover }` 分支, 而 _on_nav_chat() 会 setFocus() —— 现在这条用例没人碰焦点
    所以量到 bg_card, 但**将来任何"先回聊天再断言"的用例(Task 4/6 要动导航)会
    量到 bg_hover 而假红**。收两色比在 fixture 里 clearFocus() 稳: 后者只在构造
    那一刻有效, 代码里任何一次 setFocus 都能把它推翻, 而这里对两种焦点态都成立
    (删掉输入框那行样式表时两色都不满足 → 仍然杀红, 覆盖没丢)。

    发送键期望色是 **None** —— 它是 primary→primary_dim 的水平渐变, 单点像素只是
    其中一个混合值, 由 _assert_surfaces 单独按"落在两令牌张成的色盒内"判定。
    """
    cv = win.chat_view
    return [
        ("聊天区底", CHAT_PT, lambda t: t.bg_gradient_start, cv.scroll),
        ("输入框", INPUT_PT, lambda t: (t.bg_card, t.bg_hover), cv.input_field),
        ("⋯菜单键", _center(win, cv.tool_menu_btn), lambda t: t.bg_card,
         cv.tool_menu_btn),
        ("图片键", _center(win, cv.image_btn), lambda t: t.bg_card, cv.image_btn),
        ("输入行底", CONTAINER_PT, lambda t: t.header_bg, cv.input_container),
        ("标题栏", TITLE_PT, lambda t: t.header_bg, win._titlebar),
        ("角色头部", HEADER_PT, lambda t: t.header_bg, win._persona_header),
        ("发送键", _center(win, cv.send_btn), None, cv.send_btn),
    ]


# 头部三处 + 字数统计: **像素断不了**的面, 改核对样式表字符串(P3C-1e)
# —— 头部是文字色(离屏平台没有字体 → 画不出来), 字数统计自身 background:
# transparent 且同样只有文字色。期望值仍是主题推导(不是写死色号)。
_TEXT_SURFACES = (
    ("_header_name", "text_primary", "角色名"),
    ("_header_desc", "text_secondary", "角色描述"),
    ("_header_tagline", "text_hint", "口头禅"),
    ("char_count", "text_hint", "字数统计(在 chat_view 上)"),
)


def _covered_by_bubble(widget, win):
    """该点是否落在消息气泡上(气泡不透明, 会盖掉它在量的那块底)"""
    cur = widget
    while cur is not None and cur is not win:
        if hasattr(cur, "_msg_content"):
            return True
        cur = cur.parentWidget()
    return False


def _channel_box(color_a, color_b):
    """两色张成的逐通道区间 —— 用于渐变上的单点断言"""
    from PyQt5.QtGui import QColor
    a, b = QColor(color_a), QColor(color_b)
    return [(min(a.red(), b.red()), max(a.red(), b.red())),
            (min(a.green(), b.green()), max(a.green(), b.green())),
            (min(a.blue(), b.blue()), max(a.blue(), b.blue()))]


def _sample_all(win):
    """所有采样点的像素快照 —— 启动值 vs 参照值的比对单元"""
    return tuple(_px(win, x, y) for _, (x, y), _, _ in _surfaces(win))


def _assert_surfaces_match_theme(win, ctx):
    """每个采样点: ①真的落在它要量的控件上 ②像素等于该主题下的**期望色**
    ③像素断不了的文字色面, 核对样式表字符串里出现该主题的令牌值

    ①是"点落偏了会静默变绿"的护栏(P3B 踩过: 断言像素前必须先 grab() 一帧);
    用 childAt 取该点最顶层控件 —— 只判"在不在 area 里"是拦不住的, 滚动区覆盖
    整个聊天区, 采样点落进气泡也会过。所以额外判"不被消息气泡盖住"。
    ②是 P3C-1c 的加强: 只断言"变了"时, 采样点量到的是**层叠结果** —— 删掉滚动区
    样式后它会透出中央渐变(照样随主题变), 逐行删除矩阵里那样是绿的。
    ③补的是头部三处文字色 + 字数统计(P3C-1e 前它们是零覆盖, 删掉对应那一行
    三条用例全绿): 都是"离屏无字体画不出来 / 底是 transparent"的面, 只能核对
    样式表 —— 期望值仍是主题推导, 不是写死色号。
    """
    from PyQt5.QtGui import QColor
    from src.gui.styles import theme
    t = theme()
    for name, (x, y), expect, widget in _surfaces(win):
        under = win.childAt(x, y)
        assert under is not None and (under is widget or widget.isAncestorOf(under)), \
            f"{ctx}: {name} 采样点 {x},{y} 没落在目标控件上(其上是 {under})"
        assert not _covered_by_bubble(under, win), \
            f"{ctx}: {name} 采样点 {x},{y} 被消息气泡盖住了 —— 量到的不是它自己的底"
        got = _px(win, x, y)
        if expect is None:      # 发送键: 渐变, 断在色盒内
            box = _channel_box(t.primary, t.primary_dim)
            rgb = QColor(got).red(), QColor(got).green(), QColor(got).blue()
            assert all(lo <= v <= hi for v, (lo, hi) in zip(rgb, box)), (
                f"{ctx}: {name} = {got} 不在 {t.primary}→{t.primary_dim} 的渐变内")
        else:
            want = expect(t)
            ok = got in want if isinstance(want, tuple) else got == want
            assert ok, f"{ctx}: {name} = {got}, 期望 {want}(当前主题的令牌色)"

    for attr, token_name, label in _TEXT_SURFACES:
        holder = win.chat_view if attr == "char_count" else win
        sheet = getattr(holder, attr).styleSheet()
        want = getattr(t, token_name)
        assert want in sheet, (
            f"{ctx}: {label}({attr}) 的文字色没跟着主题刷新 —— "
            f"样式表里没有当前主题的 {token_name}={want}: {sheet!r}")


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

    dark_chat = _px(main_window, *CHAT_PT)
    dark_input = _px(main_window, *INPUT_PT)
    send_pt = _center(main_window, main_window.chat_view.send_btn)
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
    _assert_surfaces_match_theme(main_window, "深色基线")
    dark = _sample_all(main_window)

    main_window.settings_panel._theme_combo.setCurrentIndex(1)
    _pump(main_window)
    light = _sample_all(main_window)
    assert light != dark, f"切浅色后所有采样点都没变: {light}"

    main_window.settings_panel._theme_combo.setCurrentIndex(0)
    _pump(main_window)
    back = _sample_all(main_window)
    assert back == dark, f"浅 → 深没回到原样: 深={dark} 浅={light} 回={back}"


def test_startup_honors_saved_light_theme(light_config_window):
    """存过浅色的用户重启 App 后不能还是半截深色皮 —— 启动路径的刷新入口

    根因(规格审查探针实测, 与"切换路径"同因同症): 进程启动时令牌层是 night
    (styles.py:212 的 `_current = THEME_NIGHT`, main.py 全程不调 set_theme), 而
    MainWindow.__init__ 的次序是 init_ui()(:93, 各面按 **night** 烘死) → 之后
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
