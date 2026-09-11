"""主题刷新门禁(P3C-1 / P3C-1b)—— 整窗 A/B 像素

同一缺陷的两个现场, 各由一条用例守着:
- **切换路径**(P3C-1): 设置面板切"浅紫白天"后, 聊天区仍是深色 #1a1035, 白气泡
  贴在深底上; 标题栏/图标栏/角色头部/AI 气泡都跟着变了 —— 是"半截皮"而不是
  "没切主题"。修法: _propagate_theme() 里重发 chat_view 的样式表。
- **启动路径**(P3C-1b): ui.theme=light 的用户**重启 App** 后同样三处仍是深色
  (init_ui() 早于 apply_theme(), 而 apply_theme() 不重发样式表), 要手动切一次
  主题才正常。修法: apply_theme() 里也补一次 refresh_theme()。

与 test_chat_glass.py 的分工: 那个只建聊天区、手动切令牌; 这个跑**真主窗口**、
走**真信号链**(设置面板 _theme_combo → theme_changed → _on_theme_switch →
_propagate_theme), 断言的是整窗 grab() 出来的像素 —— 只有这一层能看到
"谁没被通知到"。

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

    # 令牌层是**模块级全局状态**, 必须显式归位再构造 —— 上一个用例切过主题后
    # 全局会留在那个主题, 而 ChatView 的样式表是**构造期**按当时的主题烘出来的
    # (main_window 里 apply_theme() 排在 init_ui() 之后才把主题设回配置值)。
    # 不归位的话, 后一个用例构造出来的窗口天生是上一个用例的皮, "切换"就没了
    # 可比基准 —— 实测正是这样红的(两个用例一起跑时, 第二例起始像素 = 浅色值)。
    #
    # 注意别把它误当成"掩盖启动路径缺陷": 这里归位的是**构造前**的全局状态,
    # 模拟的是生产上"进程刚起来时令牌层是 night"(styles.py:212 的初值), 而配置
    # 里的 ui.theme 是 light 时该显示浅色 —— 两者不是一回事。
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


def _hit(widget, win, x, y):
    """窗口坐标 (x, y) 是否落在 widget 内 —— 采样点必须真的压在目标控件上"""
    tl = widget.mapTo(win, widget.rect().topLeft())
    return (tl.x() <= x < tl.x() + widget.width()
            and tl.y() <= y < tl.y() + widget.height())


def _px3(win):
    """三处采样点的像素三元组 —— 各条用例比对的就是它"""
    return (_px(win, *CHAT_PT), _px(win, *INPUT_PT), _px(win, *SEND_PT))


# 整窗采样点(1200x750 的默认窗口几何下量得, 见 main_window.init_ui 的 setGeometry)
CHAT_PT = (600, 400)      # 聊天区底(消息滚动区)
INPUT_PT = (600, 700)     # 输入框(refresh_theme 里那份 QTextEdit 样式)
SEND_PT = (1160, 690)     # 发送键(get_neon_button_style)


def _assert_points_hit_the_widgets(win):
    """采样点必须真的落在三个**不同**控件上

    不这么做的话,"点落偏了"会静默变绿: 三个点全落在同一块底上时, 只要那块底
    跟随了主题, 三条断言就一起过 —— 而输入行/发送键根本没被验证。离屏渲染下
    mapTo 用陈旧坐标就会这样(P3B 踩过: 断言像素前必须先 grab() 一帧)。
    """
    cv = win.chat_view
    assert _hit(cv.scroll, win, *CHAT_PT), \
        f"{CHAT_PT} 不在消息滚动区内 —— 聊天区底采不到"
    assert _hit(cv.input_field, win, *INPUT_PT), \
        f"{INPUT_PT} 不在输入框内 —— 输入行采不到"
    assert _hit(cv.send_btn, win, *SEND_PT), \
        f"{SEND_PT} 不在发送键内 —— 发送键采不到"


def test_chat_area_follows_theme_switch(main_window):
    """切到浅色后, 聊天区底/输入行/发送键必须跟着变 —— 否则就是半截皮

    用户实测报告: 切'浅紫白天'后聊天区仍是深色 #1a1035, 白气泡贴在深底上。
    根因是这三条样式表在 chat_view 里**构造期下发一次就再也不刷新**, 而
    _propagate_theme() 从没碰过 chat_view(玻璃件跟得上是因为 apply_theme()
    会重排消息, 气泡是那时重建的)。
    """
    _assert_points_hit_the_widgets(main_window)

    dark_chat = _px(main_window, *CHAT_PT)
    dark_input = _px(main_window, *INPUT_PT)
    dark_send = _px(main_window, *SEND_PT)
    # 三个采样点在深色下必须是三种不同的像素, 否则"三条断言"其实只测了一件事
    assert len({dark_chat, dark_input, dark_send}) == 3, \
        f"三个采样点落在同一块底上: {dark_chat}/{dark_input}/{dark_send}"

    main_window.settings_panel._theme_combo.setCurrentIndex(1)   # 走真实信号链
    _pump(main_window)

    assert _px(main_window, *CHAT_PT) != dark_chat, \
        f"聊天区底没跟随主题(仍是 {dark_chat})"
    assert _px(main_window, *INPUT_PT) != dark_input, \
        f"输入行没跟随主题(仍是 {dark_input})"
    assert _px(main_window, *SEND_PT) != dark_send, \
        f"发送键没跟随主题(仍是 {dark_send})"


def test_theme_switch_round_trips(main_window):
    """浅 → 深必须完整回去 —— 修的是"切换时重发", 不是"单向写死"

    用户报的是深→浅半截皮; 反向如果也坏就是另一条 bug(值被单向覆盖)。
    这条同时钉住"每次切换都按**当前**令牌重新出图", 而不只是"变过一次颜色"。
    """
    _assert_points_hit_the_widgets(main_window)

    dark = _px3(main_window)

    main_window.settings_panel._theme_combo.setCurrentIndex(1)
    _pump(main_window)
    light = _px3(main_window)
    assert light != dark, f"切浅色后三个采样点都没变: {light}"

    main_window.settings_panel._theme_combo.setCurrentIndex(0)
    _pump(main_window)
    back = _px3(main_window)
    assert back == dark, f"浅 → 深没回到原样: 深={dark} 浅={light} 回={back}"


def test_startup_honors_saved_light_theme(light_config_window):
    """存过浅色的用户重启 App 后不能还是半截深色皮 —— 启动路径的刷新入口

    根因(规格审查探针实测, 与"切换路径"同因同症): 进程启动时令牌层是 night
    (styles.py:212 的 `_current = THEME_NIGHT`, main.py 全程不调 set_theme), 而
    MainWindow.__init__ 的次序是 init_ui()(:93, ChatView 按 **night** 把七处样式
    烘死) → 之后 :105 才 apply_theme() → set_theme("day")。apply_theme() 只
    clear/load 消息, **不重发样式表** —— 于是 ui.theme=light 的用户启动后聊天区底
    仍是 #1a1035、输入行 #221840、发送键 #00d0e7, 要手动切一次主题才正常。

    断言口径: **自校准**, 不写死色号 —— 同一用例里把主题切到 night 取一次深色
    参照、再切回 light 取一次浅色参照(手动路径是已知能修好的那条), 然后断言
    "启动值 == 浅色参照"。令牌将来调色也不会让这条变红; 三条断言各带一个防空洞
    的护栏(参照必须真的随主题变、启动值必须不等于深色参照)。
    """
    _assert_points_hit_the_widgets(light_config_window)

    startup = _px3(light_config_window)

    light_config_window.settings_panel._theme_combo.setCurrentIndex(0)   # → night
    _pump(light_config_window)
    dark_ref = _px3(light_config_window)

    light_config_window.settings_panel._theme_combo.setCurrentIndex(1)   # → light
    _pump(light_config_window)
    light_ref = _px3(light_config_window)

    assert light_ref != dark_ref, \
        f"参照没跟着主题变, 这条用例失去意义: {light_ref}"
    assert startup != dark_ref, (
        f"启动后拿到的是深色: {startup} —— settings.json 里写着 ui.theme=light, "
        f"说明启动路径没刷新 chat_view(init_ui 早于 apply_theme)")
    assert startup == light_ref, (
        f"启动值与手动切到浅色后的参照不一致: 启动={startup} 参照={light_ref} "
        f"—— 重启后要手动切一次主题才正常, 正是用户报的那个半截皮")
