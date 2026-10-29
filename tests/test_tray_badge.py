# -*- coding: utf-8 -*-
"""托盘未读徽章门禁（2026-10-29）

由来：`update_tray_icon_badge()` 之前只有一个 `# TODO ... pass` ——
未读数算出来了，但托盘上什么也不显示，用户永远不知道有新通知。
这条门禁钉住「真画上去」与「清空时真擦掉」，而不是钉住函数被调用过。

为什么直接测 `_badged_pixmap` 而不是 `QSystemTrayIcon.setIcon`：
offscreen 宿主里托盘图标不渲染，拿不到像素；纯 pixmap 函数才是可判据的部分。
"""
import pytest
from PyQt6.QtGui import QColor, QPixmap


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _base():
    pm = QPixmap(64, 64)
    pm.fill(QColor("#404040"))
    return pm


def test_zero_count_returns_base_untouched(qapp):
    """未读为 0 时必须原样返回 —— 别把基础图标也叠一层透明像素。"""
    from src.services.notification_service import _badged_pixmap
    base = _base()
    assert _badged_pixmap(base, 0) is base


def test_badge_paints_top_right_corner(qapp):
    """徽章画在右上角，且不许污染左下角（原图要能认得出来）。"""
    from src.services.notification_service import _badged_pixmap

    out = _badged_pixmap(_base(), 5)
    assert out.width() == 64
    img = out.toImage()
    d = max(16, int(64 * 0.55))
    # 直接扫圆所在的那块：红色是底、白色是字，两者都得有（只数某一点会
    # 撞上字形笔画 —— 第一次就撞了，取到的是白字而不是红底）。
    red = white = 0
    for y in range(0, d):
        for x in range(64 - d, 64):
            c = img.pixelColor(x, y)
            if c.red() > 200 and c.green() < 130:
                red += 1
            elif c.red() > 240 and c.green() > 240 and c.blue() > 240:
                white += 1
    assert red > 50, f"右上角没画出红底(只数到 {red} 个红像素)"
    assert white > 5, f"未读数没画成白字(只数到 {white} 个白像素)"
    corner = img.pixelColor(4, 60)
    assert corner.name().lower() == "#404040", (
        f"左下角被污染了: {corner.name()}")


def test_large_count_uses_99_plus_and_does_not_crash(qapp):
    """三位数不能把圆撑破 —— 走 99+ 分支，尺寸保持不变。"""
    from src.services.notification_service import _badged_pixmap
    out = _badged_pixmap(_base(), 600)
    assert out.width() == 64


def test_null_base_still_produces_icon(qapp):
    """托盘还没拿到图标时也不许抛：通知先到、图标后设是正常时序。"""
    from src.services.notification_service import _badged_pixmap
    out = _badged_pixmap(QPixmap(), 3)
    assert not out.isNull() and out.width() > 0
