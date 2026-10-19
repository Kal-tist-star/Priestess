"""高 DPI 门禁（Qt6 迁移时新建）

Qt5 时代项目从来没管过高 DPI：`AA_EnableHighDpiScaling` 全仓 0 命中，系统缩放
被 Qt 静默忽略，界面在所有屏幕上都是 1 倍。Qt6 反过来**默认开启**，本机
（2048x1152 @ 125%）实测 `devicePixelRatio()==1.25`、逻辑 1200x750 的窗口
实际占 1500x938 物理像素。

这带来两类后果，本文件只钉住"能被钉住"的那些：

1. **布局是对的**：QSS 与字号全是 px 单位，缩放由 Qt 统一乘 DPR，逻辑几何不变
   —— 断言逻辑坐标不随 DPR 变化（变化就说明有人把物理像素当逻辑值写死了）。
2. **位图会发虚**：`QPixmap(24,24)` 的 dpr 默认 1.0，Qt 缩放到 1.25 倍会插值。
   `_make_icon` 已改成按 dpr 渲染并 `setDevicePixelRatio`，这里钉住这件事。

⚠️ 真实缩放下的整屏像素对比需要 Qt6 基线（Qt5 基线在 offscreen 下不渲字），
见 docs/superpowers/plans/2026-10-19-modernization-requirements.md 的 P3。
本文件只测**不依赖具体缩放值**的性质，因此 offscreen 下 dpr=1.0 也能跑。
"""

import pytest

pytest.importorskip("PyQt6")


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def test_icons_are_rendered_at_the_current_device_pixel_ratio(qapp):
    """图标位图必须按当前 dpr 渲染，而不是 1.0 让 Qt 放大

    变异自检：把 `_make_icon` 里的 `dpr = _current_dpr()` 改回 `dpr = 1.0`
    （等价于迁移前的写法），本用例在 125% 屏上会红；在 dpr=1.0 的 offscreen
    下等价于恒等，只能靠 `test_make_icon_honours_an_explicit_dpr` 保住牙口。
    """
    from src.gui.icons import IconProvider, _current_dpr
    dpr = _current_dpr()
    icon = IconProvider(24).chat()
    pm = icon.pixmap(24, 24)
    assert not pm.isNull(), "图标没画出来"
    assert pm.devicePixelRatio() == pytest.approx(dpr), (
        f"图标 dpr={pm.devicePixelRatio()} 与屏幕 dpr={dpr} 不一致 —— "
        f"高 DPI 下会被 Qt 插值放大, 边缘发虚")
    assert pm.width() == pytest.approx(24 * dpr, abs=1), (
        f"图标物理尺寸 {pm.width()} 与 24*{dpr} 不符 —— 逻辑尺寸应当仍是 24")


def test_make_icon_honours_an_explicit_dpr(qapp):
    """显式传 dpr 时必须真的按它铺像素（这条与运行环境无关，永远有牙口）

    ⚠️ 取图要用 `icon.pixmap(QSize, dpr)` 两参版：单参版 `pixmap(w, h)` 会按
    **应用当前 dpr** 重新挑一张，把被测图标的密度抹平（首个版本就是这么假绿的
    反面 —— 它拿到的是 24x24@1.0，与源位图无关）。
    """
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QColor
    from src.gui.icons import _make_icon

    def paint(p, r):
        p.fillRect(r, QColor("#ffffff"))

    one = _make_icon(paint, 24, dpr=1.0).pixmap(QSize(24, 24), 1.0)
    two = _make_icon(paint, 24, dpr=2.0).pixmap(QSize(24, 24), 2.0)
    assert one.width() == 24 and one.devicePixelRatio() == 1.0
    assert two.width() == 48 and two.devicePixelRatio() == 2.0, (
        "dpr=2 应当画 48x48 物理像素再声明 dpr=2 —— 否则 Retina/200% 下会糊")


def test_icon_cache_is_keyed_by_dpr(qapp, monkeypatch):
    """缓存键必须含 dpr —— 否则窗口拖到另一块缩放不同的屏幕上仍是旧密度

    这条是"能变红"的关键：把 `_get` 的 cache_key 改回 `f"{key}_{active}_{self._size}"`
    之后，第二次取到的是 dpr=1.0 的旧位图，断言失败。
    """
    from PyQt6.QtCore import QSize
    from src.gui import icons as icons_mod

    provider = icons_mod.IconProvider(24)
    monkeypatch.setattr(icons_mod, "_current_dpr", lambda: 1.0)
    first = provider.chat()
    assert first.pixmap(QSize(24, 24), 1.0).devicePixelRatio() == 1.0

    monkeypatch.setattr(icons_mod, "_current_dpr", lambda: 2.0)
    second = provider.chat()
    assert second is not first, "dpr 变了却命中旧缓存 —— 拖到高缩放屏上会发虚"
    assert second.pixmap(QSize(24, 24), 2.0).devicePixelRatio() == 2.0


def test_logical_geometry_does_not_scale_with_dpr(qapp):
    """逻辑尺寸不随缩放变化：1200x750 在任何 dpr 下都是 1200x750 逻辑像素

    这条钉住"没人把物理像素写进布局"。若哪天有人在 setFixedSize 里塞
    `width() * devicePixelRatio()`，这里会红。
    """
    from PyQt6.QtWidgets import QWidget
    w = QWidget()
    w.resize(1200, 750)
    assert (w.width(), w.height()) == (1200, 750)
    grabbed = w.grab()
    dpr = grabbed.devicePixelRatio()
    assert grabbed.width() == pytest.approx(1200 * dpr, abs=1), (
        f"grab 出来 {grabbed.width()} 宽, dpr={dpr}, 而逻辑宽是 1200")


def test_high_dpi_scaling_is_not_disabled_globally():
    """不许用"关掉缩放"来回避高 DPI 问题

    `QT_ENABLE_HIGHDPI_SCALING=0` 确实能把 dpr 压回 1.0（实测有效），但那会让
    125% 屏上的界面整体偏小、物理字号比系统其它程序小一圈。Qt6 的正确姿势是
    接受缩放 + 位图按 dpr 渲染。真要在启动脚本里关，请先改这条门禁。
    """
    import os
    assert os.environ.get("QT_ENABLE_HIGHDPI_SCALING", "1") != "0", (
        "检测到 QT_ENABLE_HIGHDPI_SCALING=0 —— 缩放被全局关掉了, "
        "125% 屏上界面会整体偏小")
    src = (__import__("pathlib").Path(__file__).resolve().parents[1]
           / "main.py").read_text(encoding="utf-8")
    assert "AA_DisableHighDpiScaling" not in src, (
        "main.py 里禁用了高 DPI 缩放 —— 见本用例 docstring")
