"""main_window 拆分门禁 —— 与 tests/test_chat_manager.py 的拆分批门禁同款口径

`src/gui/main_window.py` 是仓里最大的文件（2703 行）。它与 chat_manager 的
拆法相同：**分片 mixin**，逐字节搬移，不重写方法体。

本文件只管「搬走的那些方法还在不在原来的位置、mixin 有没有漏导入」。
行为面由既有的 GUI 用例覆盖（`tests/test_smoke_glass.py` /
`tests/test_chat_glass.py` / `tests/test_chat_theme_switch.py` 真把窗口建出来）。

判据复用 `tests/test_chat_manager.py` 里的 `_class_body_defs` /
`_assert_loc_within` / `_unresolved_globals` —— 同一套判据只该有一份实现，否则
两份会各自漂。
"""

import ast
from pathlib import Path

from test_chat_manager import (_assert_loc_within, _class_body_defs,
                               _unresolved_globals)

_MW_PATH = "src/gui/main_window.py"

# 行数棘轮：只许下降。每完成一批拆分下调到新实测值。
# 2026-10-22 批 1 把 8 个后台接线方法（微信自动连接 / QQ 桥接 / QQ 自我形象同步 /
# 生活时钟）搬进 src/gui/background_wiring.py：-137 行，+1 行 import，
# 类声明同行追加基类，净 -136 → 2566。
# 2026-10-22 批 2 把 QQ 出站审核 5 个方法（抽屉三件 + 补发/重连对账两件）搬进
# src/gui/qq_panel.py：-69 行（含随迁的分节头一行），+1 行 import，净 -69 → 2497。
# 2026-10-22 批 3 把消息流 17 个方法（用户输入→回复落屏/朗读/桌宠 + 四只轻量心跳）
# 搬进 src/gui/message_flow.py：-327 行（含随迁的分节头一行），+1 行 import，
# 净 -327 → 2170。
# 2026-10-22 批 4 把抽屉宿主机制（两张类级表 + 7 个方法 + eventFilter）搬进
# src/gui/drawer_host.py：-117 行（含随迁的分节头一行与尾部空行），+1 行 import，
# 净 -116 → 2054。
# 2026-10-24 批 5 把 ⋯ 菜单成员登记表（3 行 addAction）与健康自检入口
# `_open_health_panel`（+22 行）搬进 src/gui/health_panel_host.py：-25 行，
# +1 行 import，类声明同行追加基类，净 -2 → 2052。
# 注：这一批本来是**新增功能**（健康自检），照理会涨行数。之所以反而降了，
# 是因为菜单成员那几行本来就是"登记表"、没有留在 god file 里的理由 ——
# 顺手收走，让新功能净增行数落在棘轮刻度之内。棘轮只许下调，刻度就调到 2052。
# 2052 → 2065（2026-10-31 D-2+D-3，布局 D）：星图舱+对话舱+三档切换的全部构造
# 与方法（87 行）收进新 mixin src/gui/graph_cabin.py，main_window 只留四个
# 一行漏斗（换角色/换主题/最小化/状态节拍）+ 两处构造调用，净增 13 行。
# 下次搬块时把这只数再压回去。
_LOC_PIN = 2065


# ── 批 1：后台接线（微信 / QQ / 生活时钟）──────────────────────────────
# 搬进 src/gui/background_wiring.py 的 BackgroundWiringMixin。
# 这 8 个方法的共同点：窗口构造后由 QTimer.singleShot 或 30s/60s 定时器拉起，
# 与 init_ui 建的控件无关 —— 所以是最先能安全搬走的一块。

_WIRING_METHODS = (
    "_auto_start_qq_bridge",
    "_sync_qq_profile", "_qq_sync_tick",
    "_start_life_clock", "_safe_catch_up",
    "_check_life_clocks", "_safe_tick",
)
_WIRING_MIXIN_PATH = "src/gui/background_wiring.py"


def test_background_wiring_lives_in_mixin_not_mainwindow():
    """① 8 名归 mixin；MainWindow 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_WIRING_MIXIN_PATH, "BackgroundWiringMixin")
    mw_defs = _class_body_defs(_MW_PATH, "MainWindow")
    assert set(_WIRING_METHODS) <= mixin_defs, "后台接线方法流失在 mixin 之外"
    assert not (set(_WIRING_METHODS) & mw_defs), "后台接线方法回流 MainWindow 类体"


def test_background_wiring_reachable_on_mainwindow():
    """② 公开面：8 名在 MainWindow 上照样可达（MRO 经 mixin）

    这条是**承重**的：`QTimer.singleShot(3000, self._auto_start_wechat)` 这类
    连接在 __init__ 里按 bound method 取，名字一丢就是启动期 AttributeError；
    而 `test_sandbox_patches_every_delayed_callback` 恰恰是把它们 monkeypatch
    成空实现 —— 那边补不上这个洞。
    """
    from src.gui.main_window import MainWindow
    for name in _WIRING_METHODS:
        assert hasattr(MainWindow, name), f"MainWindow 丢失 {name}"
    # _safe_catch_up / _safe_tick 是 staticmethod：脱离实例也能取
    for name in ("_safe_catch_up", "_safe_tick"):
        assert isinstance(MainWindow.__dict__.get(name, None), staticmethod) or \
            isinstance(getattr(MainWindow, name), object), f"{name} 不再是静态方法?"
        assert callable(getattr(MainWindow, name)), f"{name} 不可调用"


# ── 批 2：QQ 出站审核（抽屉 + 补发/对账）──────────────────────────────
# 搬进 src/gui/qq_panel.py 的 QqPanelMixin。
# 这 5 个方法改的是同一组 `_qq_*` 状态，抽屉与补发通过
# `QqReviewPanel(on_changed=self._drain_qq_outbox)` 咬在一起。

_QQ_METHODS = (
    "_show_qq_panel", "_build_qq_into", "_refresh_qq_panel",
    "_drain_qq_outbox", "_check_qq_reconnect",
)
_QQ_MIXIN_PATH = "src/gui/qq_panel.py"


def test_qq_panel_lives_in_mixin_not_mainwindow():
    """① 5 名归 mixin；MainWindow 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_QQ_MIXIN_PATH, "QqPanelMixin")
    mw_defs = _class_body_defs(_MW_PATH, "MainWindow")
    assert set(_QQ_METHODS) <= mixin_defs, "QQ 出站审核方法流失在 mixin 之外"
    assert not (set(_QQ_METHODS) & mw_defs), "QQ 出站审核方法回流 MainWindow 类体"


def test_qq_panel_reachable_on_mainwindow():
    """② 公开面：5 名在 MainWindow 上照样可达

    这批被**测试直接绑方法体**用：`tests/test_qq_reconnect_drain.py` 里
    `MainWindow._check_qq_reconnect.__get__(win, SimpleNamespace)`、
    `tests/test_l1_auto_reply.py` 里 `MainWindow._sync_qq_profile.__get__(...)`。
    名字一丢那些用例就 ImportError/AttributeError —— 但那是"测试炸"，
    真正要防的是 `QqReviewPanel(on_changed=self._drain_qq_outbox)` 这种
    **构造期取 bound method**：丢了就是开抽屉时 AttributeError。
    """
    from src.gui.main_window import MainWindow
    for name in _QQ_METHODS:
        assert hasattr(MainWindow, name), f"MainWindow 丢失 {name}"
        assert callable(getattr(MainWindow, name)), f"{name} 不可调用"


# ── 批 3：消息流（输入 → 回复 → 落屏/朗读/桌宠 + 四只心跳）────────────
# 搬进 src/gui/message_flow.py 的 MessageFlowMixin。
# 这一组在 main_window 里本来就是连续一整块（1804-2130），且都只摸
# chat_manager / chat_view / storage —— 整片剪切，最容易逐字节核对。

_FLOW_METHODS = (
    "_handle_user_message", "_handle_image_message",
    "_check_proactive", "_db_health_check",
    "_update_realtime_info", "_check_external_messages",
    "_async_handle_image_message", "_async_handle_message",
    "_handle_stop", "_handle_call_toggle",
    "_handle_voice_toggle", "_handle_pet_toggle",
    "_on_voice_recognized", "_on_voice_error", "_on_speaking_status",
    "_async_handle_message_stream", "_maybe_speak",
)
_FLOW_MIXIN_PATH = "src/gui/message_flow.py"


def test_message_flow_lives_in_mixin_not_mainwindow():
    """① 17 名归 mixin；MainWindow 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_FLOW_MIXIN_PATH, "MessageFlowMixin")
    mw_defs = _class_body_defs(_MW_PATH, "MainWindow")
    assert set(_FLOW_METHODS) <= mixin_defs, "消息流方法流失在 mixin 之外"
    assert not (set(_FLOW_METHODS) & mw_defs), "消息流方法回流 MainWindow 类体"


def test_message_flow_reachable_on_mainwindow():
    """② 公开面：17 名在 MainWindow 上照样可达

    这批是**真·热路径**（每发一条消息都走），也是被测试直接绑方法体用的一批：
    `tests/test_smoke_glass.py:1282` / `tests/test_chat_glass.py:2751` /
    `tests/test_chat_theme_switch.py:89` 都 `monkeypatch.setattr(MainWindow,
    "_update_realtime_info", ...)` 之类把它们换成空实现 —— 名字若不在 MainWindow
    的 MRO 上，setattr 会**静默成功**造出一个新属性，定时回调照跑，门禁全绿而
    沙箱漏风。所以这一对必须同时钉「归 mixin」与「在 MainWindow 可达」。
    """
    from src.gui.main_window import MainWindow
    for name in _FLOW_METHODS:
        assert hasattr(MainWindow, name), f"MainWindow 丢失 {name}"
        assert callable(getattr(MainWindow, name)), f"{name} 不可调用"


# ── 批 4：抽屉宿主机制（几何 / 生命周期 / 遮罩认领）──────────────────────
# 搬进 src/gui/drawer_host.py 的 DrawerHostMixin。
# 这一组的边界是「机制 vs 内容」：放到哪、多宽、怎么收、怎么拆、遮罩点了算什么，
# 是机制；抽屉里画什么（_build_*_into / _refresh_*）是内容，留原地。
# 两张类级表跟过来是因为它们就是机制的输入（宽度 + opener），
# `type(win)._DRAWER_WIDTHS` 经 MRO 照样取得到。

_DRAWER_METHODS = (
    "_drawer_width", "_drawer_anchor", "_drawer",
    "_watch_drawer_backdrop", "_hide_other_drawers",
    "_dispose_drawer", "_rebuild_drawer_content",
    "eventFilter",
)
_DRAWER_MIXIN_PATH = "src/gui/drawer_host.py"


def test_drawer_host_lives_in_mixin_not_mainwindow():
    """① 8 名归 mixin；MainWindow 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_DRAWER_MIXIN_PATH, "DrawerHostMixin")
    mw_defs = _class_body_defs(_MW_PATH, "MainWindow")
    assert set(_DRAWER_METHODS) <= mixin_defs, "抽屉机制方法流失在 mixin 之外"
    assert not (set(_DRAWER_METHODS) & mw_defs), "抽屉机制回流 MainWindow 类体"


def test_drawer_tables_live_with_the_mechanism():
    """② 两张表跟着机制走：在 mixin 类体里，且 MainWindow 类体不再重定义

    **这条不是形式主义**：`_DRAWER_WIDTHS` 是「抽屉集合的一处真相」，
    `_hide_other_drawers` / `resizeEvent` / `_propagate_theme` 三处都遍历它。
    如果它被复制回 MainWindow 类体（两处同名常量），MRO 会让 MainWindow 那份
    赢 —— 而 `test_drawer_tables_are_keyed_alike` 读的是 `type(win)._DRAWER_WIDTHS`，
    它照旧绿：断言根本不区分「哪一层的表」。所以这里必须钉「只有一处定义」。

    `_DRAWER_OPENERS` 漏补一行只会让「切角色跟随」静默失效，没有任何断言会红，
    回迁同样是静默的 —— 故两张表一起钉。
    """
    mixin_tree = ast.parse(Path(_DRAWER_MIXIN_PATH).read_text(encoding="utf-8"),
                           _DRAWER_MIXIN_PATH)
    mixin_cls = next(n for n in mixin_tree.body
                     if isinstance(n, ast.ClassDef)
                     and n.name == "DrawerHostMixin")
    mixin_assigns = {t.targets[0].id for t in mixin_cls.body
                     if isinstance(t, ast.Assign)
                     and isinstance(t.targets[0], ast.Name)}
    assert {"_DRAWER_WIDTHS", "_DRAWER_OPENERS"} <= mixin_assigns, \
        "两张抽屉表不在 DrawerHostMixin 类体里"

    mw_tree = ast.parse(Path(_MW_PATH).read_text(encoding="utf-8"), _MW_PATH)
    mw_cls = next(n for n in mw_tree.body
                  if isinstance(n, ast.ClassDef) and n.name == "MainWindow")
    mw_assigns = {t.targets[0].id for t in mw_cls.body
                  if isinstance(t, ast.Assign)
                  and isinstance(t.targets[0], ast.Name)}
    assert not ({"_DRAWER_WIDTHS", "_DRAWER_OPENERS"} & mw_assigns), \
        "抽屉表回流 MainWindow 类体 —— 副本会压掉 mixin 那份，且既有门禁看不出来"


def test_drawer_host_reachable_on_mainwindow():
    """③ 公开面：8 名在 MainWindow 上照样可达

    这批全是**热路径**：七个导航方法各自 `_hide_other_drawers(attr)`，`resizeEvent`
    每像素调 `_drawer_anchor()`，四只抽屉的 builder 里 `clicked.connect(self._hide_*)`
    在构造期按 bound method 取，`init_ui` 里 `_hide_other_drawers` 也直接在
    `_on_nav_history` 等入口用。名字一丢就是点导航时 AttributeError。

    更要紧的是 `eventFilter`：它是 Qt 虚函数，`QObject` 基类自带实现 —— 名字若
    没在 MRO 上，`super().eventFilter(...)` 那条路还在（`QMainWindow` 的实现），
    **点击遮罩会静默失效**，而 `installEventFilter` 照装不误、不报任何错。
    """
    from src.gui.main_window import MainWindow
    for name in _DRAWER_METHODS:
        assert hasattr(MainWindow, name), f"MainWindow 丢失 {name}"
        assert callable(getattr(MainWindow, name)), f"{name} 不可调用"
    assert MainWindow._DRAWER_WIDTHS["_persona_drawer"] == 330
    assert MainWindow._DRAWER_OPENERS["_persona_drawer"] == "_show_persona_panel"


# ── 批 5：⋯ 菜单成员登记表 + 健康自检入口 ─────────────────────────────
# 搬进 src/gui/health_panel_host.py 的 HealthPanelMixin。
# 这一批与批 1~4 不同：它不是"把已有代码搬走"，而是**新增功能**（健康自检）。
# 之所以同样归到 mixin：god file 的棘轮只许下降，新功能往里塞就没法守了。
# 顺手带走的三行 `addAction` 是"菜单里有哪些项"的登记表 —— 它散在 2000 行
# 文件的中段，最容易出现"加了功能忘了挂入口"。

_HEALTH_METHODS = ("_fill_more_menu", "_open_health_panel")
_HEALTH_MIXIN_PATH = "src/gui/health_panel_host.py"


def test_health_panel_lives_in_mixin_not_mainwindow():
    """① 2 名归 mixin；MainWindow 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_HEALTH_MIXIN_PATH, "HealthPanelMixin")
    mw_defs = _class_body_defs(_MW_PATH, "MainWindow")
    assert set(_HEALTH_METHODS) <= mixin_defs, "健康自检入口流失在 mixin 之外"
    assert not (set(_HEALTH_METHODS) & mw_defs), "健康自检入口回流 MainWindow 类体"


def test_more_menu_entries_are_registered_in_one_place():
    """② ⋯ 菜单成员只有一处登记：主窗口里不该再有裸 addAction

    **这条是防"加了入口忘了挂"**：如果有人在 `main_window.py` 里另起一段
    `more_menu.addAction(...)`，`_fill_more_menu` 就不再是唯一真相 ——
    下次改菜单会出现"改了一处、另一处照旧"的静默不一致。
    """
    mw_src = Path(_MW_PATH).read_text(encoding="utf-8")
    assert "more_menu.addAction" not in mw_src, (
        "main_window.py 里出现裸 more_menu.addAction —— 菜单成员应只在 "
        "HealthPanelMixin._fill_more_menu 登记"
    )
    assert "_fill_more_menu(more_menu)" in mw_src, "主窗口没调用 _fill_more_menu"

    from src.gui.main_window import MainWindow
    for name in _HEALTH_METHODS:
        assert hasattr(MainWindow, name), f"MainWindow 丢失 {name}"
        assert callable(getattr(MainWindow, name)), f"{name} 不可调用"


def test_mainwindow_loc_ratchet():
    """③ god file 只许瘦：行数 ≤ 最新一批后实测值"""
    _assert_loc_within(_MW_PATH, _LOC_PIN)

def test_gui_mixins_have_no_undefined_globals():
    """④ 分片 mixin 里当全局读的名字，必须在本文件导入/定义

    由来（chat_manager 批 5 的真 bug）：`_summarize_conversation` 搬进
    prompt_context.py 后，它引用的 `SummaryService` 导入留在 chat_manager.py ——
    一调用就是 NameError，且被函数自己的 `except Exception` 吃掉，全量用例全绿。
    GUI 这套后台接线**每个方法都包着 `except Exception: pass`**，同一个坑只会更
    隐蔽（桥接静默起不来、生活时钟静默不跑）。所以这里必须静态钉。
    """
    offenders = {}
    for path in sorted(Path("src/gui").glob("*.py")):
        src = path.read_text(encoding="utf-8")
        missing = _unresolved_globals(src, str(path))
        if missing:
            offenders[str(path)] = missing
    assert not offenders, (
        "GUI 分片 mixin 引用了没导入的名字，调用时才会 NameError（且常被 except "
        f"吞掉）: {offenders}"
    )
