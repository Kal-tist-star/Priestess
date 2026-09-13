# -*- coding: utf-8 -*-
"""现场探针: **换装子菜单在真机上到底透不透明**

计划 §4 那句 ⚠️「子菜单弹出是一个独立顶层窗口, `bg_card` 是半透明纱、在顶层会退化
—— 必须真机看一眼」。本探针把"看一眼"变成数。判据分两条**互不替代**的路(仓里那条
规矩: alpha 子句与 RGB 子句各管一条路, 都不能删):

  A. **子菜单自己画出来的那张图**(`menu.grab()`): 底上的像素 alpha 必须全是 255
     —— "它画的到底是不是实底", 与桌面上有什么、谁压着谁 **无关**。
     半透明确实会露在这里: `bg_card` 深色档是 `rgba(255,255,255,0.06)` ⇒ alpha 15。
  B. 同一张图上的众数色必须等于令牌 `overlay_bg`、且占比过半。
  C. **真屏幕**抓图的众数色同样必须等于令牌 —— 合成到屏幕上没走样(没有"退化")。

⚠️ 两条 Qt 陷阱, 都踩过:
  · `QColor(QRgb)`(即 `QColor(img.pixel(x,y))`)**会把 alpha 抹成 255** —— 用它量
    半透明, 量出来永远"不透明"。alpha 必须走 `img.pixelColor(x,y).alpha()`
    (`qAlpha()` 同效); RGB 走 `pixel()` 没问题。
  · 逐点取样会被"落在字上"骗到(第一版把中心那点打在标签文字上, 量到 #e6edf3 =
    text_primary, 报了个假红) ⇒ 取**整片内区**的众数色。

⚠️ 曾经还有一条"纯白背板取样"当对照(证明抓图可信), **删了** —— 它量的是**桌面**,
不是被测对象。2026-09-14 复核时用户正开着全屏游戏(三角洲行动, `UnrealWindow`
2048×1152): 探针的 WhiteBoard 是普通窗口(非置顶) ⇒ 一直押在游戏底下, 抓图里
0.0% 白像素, 判据假红; 而桌宠/子菜单带 `WindowStaysOnTopHint` ⇒ 照样在前。
删掉它还有个好处: 探针不再往用户屏幕上糊一张全屏白窗。

退出码 != 0 就是有缺陷。用法:
  python scripts/probe_pet_menu.py              # 真机(A+B+C)
  python scripts/probe_pet_menu.py --headless   # 只跑 A+B, **不碰桌面**
        —— 改样式时做变异自检用(改坏 _menu_qss 的底, A 必须变红)。
        **验收不许用它**: C 那条"真机合成"是计划点名要的。
"""
import os
import sys
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)          # 明确要真屏幕(C 那条)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt5.QtCore import QEventLoop, QPoint, Qt, QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QApplication

INS = 6          # 内区取样边距: 躲开 1px 边框、4px padding 与 8px 圆角(圆角外没画东西)
TOL = 24         # 众数色到令牌的容差(预乘格式回转有 ±1 的舍入)


def pump(app, ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def hex_rgb(s):
    """'#rrggbb' / 'rgba(r,g,b,a)' → (r,g,b)；认不出来就抛(不许静默当黑)"""
    s = str(s).strip()
    if s.startswith("#"):
        return tuple(int(s[i:i + 2], 16) for i in (1, 3, 5))
    if s.startswith("rgba(") or s.startswith("rgb("):
        parts = s[s.index("(") + 1:s.rindex(")")].split(",")
        return tuple(int(float(p)) for p in parts[:3])
    raise ValueError("认不出的颜色写法: %r" % s)


def scan(img, dpr, box):
    """整片取样的摘要: box=(x0,y0,x1,y1) 逻辑坐标 → (众数, 占比%, 最小alpha, 全不透明占比%)

    最小 alpha 用 `pixelColor()` —— `QColor(img.pixel(...))` 会把 alpha 抹成 255,
    那样这一栏永远报"不透明", 等于没量。
    """
    x0, y0, x1, y1 = (int(round(v * dpr)) for v in box)
    hist, n, amin, opaque = {}, 0, 255, 0
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            c = img.pixelColor(x, y)
            key = (c.red(), c.green(), c.blue())
            hist[key] = hist.get(key, 0) + 1
            a = c.alpha()
            amin = min(amin, a)
            opaque += 1 if a == 255 else 0
            n += 1
    if not n:
        return (0, 0, 0), 0.0, 0, 0.0
    modal, hits = max(hist.items(), key=lambda kv: kv[1])
    return modal, 100.0 * hits / n, amin, 100.0 * opaque / n


def main():
    headless = "--headless" in sys.argv[1:]
    app = QApplication(sys.argv)
    from src.gui.styles import resolved_tokens, set_theme_mode
    from src.gui.desktop_overlay import DesktopOverlay

    set_theme_mode("dark")                       # 固定档位, 不然量出来的数跟着配置跑
    want = hex_rgb(resolved_tokens()["overlay_bg"])
    print("深色档 overlay_bg = #%02x%02x%02x (菜单底应当是它)" % want)

    scr = QApplication.primaryScreen()
    geo = scr.geometry()

    pet = DesktopOverlay(persona="凯尔希")
    pet.move(geo.left(), geo.top())
    pet.show()
    pump(app, 400)

    menu = pet._outfit_menu
    if menu is None:
        print("[BAD] 没有换装子菜单(可用外观 < 2?)")
        return 1

    menu.popup(QPoint(geo.left() + 320, geo.top() + 320))
    pump(app, 400)

    rect = menu.geometry()                       # 全局坐标
    print("子菜单   : objectName=%r  条目 %d 条  几何 %s" % (
        menu.objectName(), len(menu.actions()), rect.getRect()))

    bad = []
    if menu.objectName() != "PetMenu":
        bad.append("objectName=%r ≠ 'PetMenu' ⇒ 那份 QSS 根本不匹配" % menu.objectName())

    # ---- A + B: 它自己画出来的那张图(与桌面无关) ----
    own = menu.grab().toImage()
    odpr = own.devicePixelRatio()
    ow, oh = own.width() / odpr, own.height() / odpr
    modal, share, amin, oshare = scan(own, odpr, (INS, INS, ow - INS - 1, oh - INS - 1))
    print("自身 grab: %dx%d dpr=%s" % (own.width(), own.height(), odpr))
    print("  A alpha  : 最小 alpha=%d  全不透明 %.1f%%  (底色众数 #%02x%02x%02x 占 %.0f%%)"
          % (amin, oshare, modal[0], modal[1], modal[2], share))
    d = max(abs(a - b) for a, b in zip(modal, want))
    print("  B 底色   : 众数 #%02x%02x%02x 占 %.0f%%  偏离令牌 %d"
          % (modal[0], modal[1], modal[2], share, d))
    if amin != 255:
        bad.append("自身渲染里有 alpha=%d 的像素 ⇒ 底是**半透明**的(顶层弹窗底下没有可"
                   "叠的层, 会透出桌面)" % amin)
    if d > TOL:
        bad.append("自身底色的众数偏离令牌 %d ⇒ 底不是 %s" % (d, want))
    if share < 50:
        bad.append("自身底色众数只占 %.0f%% ⇒ 这片底不统一" % share)

    # ---- C: 真屏幕抓图(合成后有没有走样) ----
    if headless:
        print("屏幕抓图 : 跳过(--headless)")
    else:
        img = scr.grabWindow(0).toImage()
        sdpr = scr.grabWindow(0).devicePixelRatio()
        m2, s2, _, _ = scan(img, sdpr, (rect.left() + INS, rect.top() + INS,
                                       rect.right() - INS, rect.bottom() - INS))
        under = img.pixelColor(int(round(rect.center().x() * sdpr)),
                              int(round((rect.bottom() + 8) * sdpr)))
        print("屏幕抓图 : %dx%d dpr=%s" % (img.width(), img.height(), sdpr))
        d2 = max(abs(a - b) for a, b in zip(m2, want))
        print("  C 合成色 : 众数 #%02x%02x%02x 占 %.0f%%  偏离令牌 %d"
              % (m2[0], m2[1], m2[2], s2, d2))
        # 菜单**底下**垫着什么 —— 只报不判: 它量的是桌面(本机可能正跑着全屏游戏)
        print("  菜单下沿外 8px = #%02x%02x%02x  ← 桌面, 只报不判" % (
            under.red(), under.green(), under.blue()))
        if d2 > TOL:
            bad.append("合成到屏幕上的众数偏离令牌 %d ⇒ 底走样了(退化)" % d2)
        if s2 < 50:
            bad.append("屏幕合成色众数只占 %.0f%% ⇒ 这片底不统一" % s2)

    pet.hide()
    print("判据     : " + ("子菜单底不透明、上对了色、没有透光 [OK]" if not bad
                           else "[BAD] " + "; ".join(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
