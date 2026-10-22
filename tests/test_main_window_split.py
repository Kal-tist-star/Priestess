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

from pathlib import Path

from test_chat_manager import (_assert_loc_within, _class_body_defs,
                               _unresolved_globals)

_MW_PATH = "src/gui/main_window.py"

# 行数棘轮：只许下降。每完成一批拆分下调到新实测值。
# 2026-10-22 批 1 把 8 个后台接线方法（微信自动连接 / QQ 桥接 / QQ 自我形象同步 /
# 生活时钟）搬进 src/gui/background_wiring.py：-137 行，+1 行 import，
# 类声明同行追加基类，净 -136 → 2566。
_LOC_PIN = 2566


# ── 批 1：后台接线（微信 / QQ / 生活时钟）──────────────────────────────
# 搬进 src/gui/background_wiring.py 的 BackgroundWiringMixin。
# 这 8 个方法的共同点：窗口构造后由 QTimer.singleShot 或 30s/60s 定时器拉起，
# 与 init_ui 建的控件无关 —— 所以是最先能安全搬走的一块。

_WIRING_METHODS = (
    "_auto_start_wechat", "_auto_start_qq_bridge",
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


def test_mainwindow_loc_ratchet():
    """③ god file 只许瘦：行数 ≤ 批 1 后实测值"""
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
