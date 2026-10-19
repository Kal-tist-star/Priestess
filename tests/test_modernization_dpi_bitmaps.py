"""高 DPI 位图出口的牙口（Qt6 迁移时新建）

Qt6 起高 DPI 缩放默认开，而 QPixmap 的 devicePixelRatio 默认 1.0。逻辑 100px 的
位图在 125% 屏上只占 100 个物理像素，Qt 只能插值放大 —— 边缘发虚。`src/gui/dpi.py`
的 `scale_pixmap` 是唯一出口：按 `逻辑尺寸 * dpr` 铺足物理像素再声明 dpr。

本文件钉两件事：
1. `scale_pixmap` 真的按 dpr 铺像素（物理尺寸 = 逻辑 * dpr），且逻辑尺寸不变；
2. 所有"从文件加载并缩放位图"的 GUI 出口都走它，不再有裸 `QPixmap(...).scaled(逻辑值)`
   —— 那种写法在 125% 屏上必然发虚，而它在 dpr=1.0 的测试环境里**看起来完全正常**，
   所以只能靠源码扫描兜住。

⚠️ offscreen 下 dpr=1.0，第 1 类断言会退化成恒等 —— 所以显式传 dpr 的那几条才是
真正有牙口的部分（`test_scale_pixmap_honours_an_explicit_dpr`）。
"""

import ast
import os
import re

import pytest

pytest.importorskip("PyQt6")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def test_scale_pixmap_honours_an_explicit_dpr(qapp):
    """物理像素 = 逻辑 * dpr，逻辑尺寸不变（这条与运行环境无关，永远有牙口）

    反例（迁移前的写法）：`QPixmap(path).scaled(100, 100)` 在 dpr=2 的屏上仍只有
    100 个物理像素，Qt 放大两倍 ⇒ 糊。
    """
    from PyQt6.QtGui import QColor, QPixmap
    from src.gui.dpi import scale_pixmap

    src = QPixmap(400, 400)
    src.fill(QColor("#ff0000"))

    one = scale_pixmap(src, 100, 100, dpr=1.0)
    two = scale_pixmap(src, 100, 100, dpr=2.0)
    assert (one.width(), one.devicePixelRatio()) == (100, 1.0)
    assert (two.width(), two.devicePixelRatio()) == (200, 2.0), (
        "dpr=2 应当铺 200 个物理像素再声明 dpr=2 —— 否则 Retina/200% 下会糊")
    assert two.deviceIndependentSize().width() == pytest.approx(100.0), (
        "逻辑宽度变了 —— 布局会跟着一起放大")


def test_scale_pixmap_keeps_null_pixmaps_null(qapp):
    """空图原样返回（含 None）：上游 `isNull()` 判"缺图"的路径不能变味

    `desktop_overlay._refresh_image` 与 `chibi_pet.set_persona` 都靠 `isNull()`
    决定"清空标签 / 回落到占位图"，这里要是把空图变成 1x1 的黑图，缺图就变成
    "显示一张黑方块"，比缺图更难查。
    """
    from PyQt6.QtGui import QPixmap
    from src.gui.dpi import scale_pixmap

    assert scale_pixmap(QPixmap(), 50, 50).isNull()
    assert scale_pixmap(None, 50, 50).isNull()


def test_scale_pixmap_uses_current_dpr_by_default(qapp, monkeypatch):
    """不传 dpr 时取屏幕 dpr（offscreen 下是 1.0，改用 monkeypatch 造出非 1 的情形）"""
    from PyQt6.QtGui import QColor, QPixmap
    from src.gui import dpi as dpi_mod

    monkeypatch.setattr(dpi_mod, "current_dpr", lambda: 3.0)
    src = QPixmap(400, 400)
    src.fill(QColor("#00ff00"))
    out = dpi_mod.scale_pixmap(src, 10, 10)
    assert (out.width(), out.devicePixelRatio()) == (30, 3.0)


# ── 源码扫描：位图缩放出口一律走 dpi.scale_pixmap ────────────────────────────
_ALLOWED = {
    # 文件 → 允许出现裸 scaled() 的理由。**新增必须逐条登记**（口径同
    # test_smoke_glass.py 的 _ENTRY_MODULES）。
    # 当前**空**：第一版登记过 pet_animation.py / sticker_service.py，两个都被
    # test_allowed_list_has_no_stale_entries 当场逼着删了（前者已改走 scale_pixmap，
    # 后者本来就没有字面量缩放）。留空是常态 —— 有裸 scaled 就该改代码，不是登记。
}


def _python_files():
    out = []
    for base, _dirs, files in os.walk(os.path.join(_ROOT, "src")):
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(base, f)
                out.append(os.path.relpath(p, _ROOT).replace(os.sep, "/"))
    return sorted(out)


def _bare_scaled_sites(rel):
    """找 `XXX.scaled(a, b, ...)` 且前两个实参是整数字面量的调用

    只认字面量: `scaled(w * dpr, h * dpr)` 这种自己算过 dpr 的写法放行
    （`icons._make_icon` 就是那种形态，且在 dpi.py 之外另有一套自绘逻辑）。
    """
    path = os.path.join(_ROOT, rel)
    src = open(path, encoding="utf-8-sig", errors="ignore").read()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr == "scaled"):
            continue
        if len(node.args) < 2:
            continue
        a, b = node.args[0], node.args[1]
        if isinstance(a, ast.Constant) and isinstance(b, ast.Constant):
            if isinstance(a.value, int) and isinstance(b.value, int):
                hits.append(node.lineno)
    return hits


def test_bitmap_scale_exits_go_through_dpi_module():
    """不许再有 `QPixmap(...).scaled(100, 100)` 这种"按逻辑值缩物理位图"的写法

    这条在 dpr=1.0 的环境里**看不出来**（缩放到 100 正好就是要的 100 个物理像素），
    只有 125%/200% 屏上才发虚。所以必须源码级钉住：位图缩放统一走
    `src/gui/dpi.py:scale_pixmap`（它按 `逻辑 * dpr` 铺像素再 setDevicePixelRatio）。
    """
    offenders = {}
    for rel in _python_files():
        if rel == "src/gui/dpi.py":
            continue                      # 出口本身
        hits = _bare_scaled_sites(rel)
        if hits and rel not in _ALLOWED:
            offenders[rel] = hits
    assert not offenders, (
        "这些地方还在按逻辑尺寸缩物理位图，125% 屏上会发虚；改用 "
        "`from .dpi import scale_pixmap`：\n" +
        "\n".join(f"  {k}: 行 {v}" for k, v in sorted(offenders.items())))


def test_allowed_list_has_no_stale_entries():
    """登记表里不许留已经不再需要的条目（口径同 _ENTRY_MODULES 的"登记≠无罪"）

    留着的条目会悄悄给未来的裸 scaled() 开后门 —— 每次改完都该被这条逼着删。
    """
    stale = [rel for rel in _ALLOWED if not _bare_scaled_sites(rel)]
    assert not stale, f"这些登记已经没用了，删掉：{stale}"


def test_dpi_module_is_the_only_place_calling_set_device_pixel_ratio():
    """`setDevicePixelRatio` 也收口 —— 它是"声明密度"的原始动作

    例外只有两处: `src/gui/dpi.py`（出口本身：scale_pixmap 与 circular_pixmap）
    与 `src/gui/icons.py`（图标自绘，物理像素 = size*dpr 由它自己算、且它只
    声明一次）。
    """
    allowed = {"src/gui/dpi.py", "src/gui/icons.py"}
    pattern = re.compile(r"\.setDevicePixelRatio\(")
    offenders = []
    for rel in _python_files():
        if rel in allowed:
            continue
        src = open(os.path.join(_ROOT, rel), encoding="utf-8-sig",
                   errors="ignore").read()
        for i, line in enumerate(src.splitlines(), 1):
            if pattern.search(line) and not line.lstrip().startswith("#"):
                offenders.append(f"{rel}:{i}: {line.strip()}")
    assert not offenders, (
        "setDevicePixelRatio 必须走 src/gui/dpi.py 的 scale_pixmap：\n" +
        "\n".join(offenders))
