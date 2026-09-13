"""桌宠动画预览 —— 把真窗口在真屏幕上跑起来, 抓成一格一格的图

用法:
    python scripts/preview_pet.py                       # 凯尔希, 2.5 秒
    python scripts/preview_pet.py 银狼 1.5
    python scripts/preview_pet.py 凯尔希 3 out.png

为什么要"真屏幕"而不是离屏: 这个窗走 Windows 的 layered window 路径
(FramelessWindowHint|Tool|StaysOnTop|SubWindow + WA_TranslucentBackground),
离屏平台下那条路径根本不跑。**离屏绿 ≠ 真机上动得起来**, 这个仓吃过这个亏。

抓的是**图片标签**的 grab(), 不是整窗 —— 整窗带透明和阴影, 拼出来看不清;
标签就是帧本身。注意 grab() 会强制重绘(见 memory「grab() 会强制整树重绘」),
所以这里能证明的是"帧确实在按序换", 不能用来证"漏了刷新钩子"那类问题。

顺带打一份**角色像素尺寸对照**: 站立批和躺坐批是**分两批渲的**(共用缩放、各自
居中), 站姿和坐姿的高度本来就不同, 但**同一个角色不该因为换了个画框就整体缩放**。
这份数只有看着对得上, "两批一样大"才算真验过。
"""
import os
import sys
import time
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)          # 明确要真屏幕
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt5.QtCore import QEventLoop, QTimer
from PyQt5.QtGui import QColor, QImage, QPainter
from PyQt5.QtWidgets import QApplication


def pump(app, ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def ink_box(img):
    """一张抓帧里非透明像素的包围盒 (w, h); 全透明返回 (0, 0)"""
    import numpy as np
    im = img.convertToFormat(QImage.Format_ARGB32)
    h, w = im.height(), im.width()
    px = np.frombuffer(im.constBits().asarray(h * w * 4), dtype=np.uint8)
    ys, xs = np.nonzero(px.reshape(h, w, 4)[:, :, 3] > 0)
    if not len(xs):
        return 0, 0
    return int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)


def states(pet):
    """依次摆出闲置状态机的每一档。**走的是真代码路径** —— 拨 _last_activity
    再敲 _on_idle_tick, 跟真跑时 QTimer 每秒敲的是同一个函数。"""
    def age(sec):
        pet._last_activity = time.time() - sec

    # 每项 = (说明, 摆姿势, 摆完等多少毫秒再开抓)
    # Interact 那一档后要**等它演完**(2.667s) —— 闲置检查有意不抢正在演的互动动作,
    # 不等的话下一档"31s→Sit"会被它挡住, 抓出来还是 Interact(第一次跑就撞上了)。
    # Interact 放**最后**: 它是唯一"演一遍就完"的动作, 排中间的话要么抓不到它
    # (等它演完才轮到下一档), 要么下一档被它挡着(闲置检查有意不抢正在演的互动)。
    return [
        ("待机 Relax",   lambda: pet.set_emotion("idle"), 0),
        ("闲置31s Sit",  lambda: (age(pet.SIT_AFTER + 1), pet._on_idle_tick()), 0),
        ("闲置91s Sleep", lambda: (age(pet.SLEEP_AFTER + 1), pet._on_idle_tick()), 0),
        ("拎起来 Move",  lambda: (age(0), setattr(pet, "_dragging", True),
                                 pet._on_idle_tick()), 0),
        ("互动 Interact", lambda: (setattr(pet, "_dragging", False),
                                  pet.set_emotion("happy")), 0),
    ]


def main():
    persona = sys.argv[1] if len(sys.argv) > 1 else "凯尔希"
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 2.5
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else (
        Path(__file__).resolve().parents[1] / ".superpowers" / "preview" / "pet_anim.png")

    app = QApplication(sys.argv)

    from src.gui.desktop_overlay import DesktopOverlay
    pet = DesktopOverlay(persona=persona)
    pet.show()
    pump(app, 300)                                 # 让窗口真上屏、首帧铺好

    # 量尺寸前先把发光关掉: QGraphicsDropShadowEffect(模糊半径 20)会被 grab() 一起
    # 画进来, 而且**在标签边界上被裁掉** —— 实测高度一律顶到 120(标签边长), 于是
    # "两批一样大吗"这张表根本量不出东西。关掉它, 这里要看的是帧本身。
    pet._image_label.setGraphicsEffect(None)

    plan = states(pet)
    shots = []
    order = []
    per = seconds / len(plan)
    for label, setup, settle in plan:
        setup()
        pump(app, settle + 150)
        got = []
        for _ in range(8):
            pump(app, int(per * 1000 / 8))
            got.append(pet._image_label.grab().toImage())
        shots.extend(got)
        order.append((label, pet._player.name, got[-1]))

    pet.hide()

    # ── 拼总览: 每格下方标 动画名/帧序号 ──
    # ⚠️ CELL 必须**等于** pet_size: 取 132 会把 120px 的抓帧**放大**, 看着发虚,
    # 让人误以为是帧本身糊 —— 那是拼图的假象, 不是素材的问题。
    CELL, PAD, HDR = 120, 6, 16
    cols = 8
    rows = (len(shots) + cols - 1) // cols
    sheet = QImage(cols * (CELL + PAD) + PAD, rows * (CELL + PAD + HDR) + PAD,
                   QImage.Format_ARGB32)
    sheet.fill(QColor("#2b2b33"))
    pt = QPainter(sheet)
    pt.setPen(QColor("#ffffff"))
    for i, img in enumerate(shots):
        x = PAD + (i % cols) * (CELL + PAD)
        y = PAD + (i // cols) * (CELL + PAD + HDR)
        pt.drawImage(x, y, img.scaled(CELL, CELL, aspectRatioMode=1, transformMode=1))
        pt.drawText(x + 2, y + CELL + 12, f"#{i}")
    pt.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(str(out))

    # ── 摘要: 抓到的图有多少是不同的(全同 = 没动) ──
    def sig(im):
        return im.scaled(16, 16).pixel(8, 8)
    distinct = len({sig(s) for s in shots})
    print(f"角色   : {persona}")
    print(f"闲置档 : 坐 {pet.SIT_AFTER:.0f}s / 睡 {pet.SLEEP_AFTER:.0f}s")
    print(f"  {'档位':<14}{'实播':<10}{'画面里的角色 px':>16}")
    for label, playing, last in order:
        w, h = ink_box(last)
        print(f"  {label:<14}{playing:<10}{f'{w}×{h}':>14}")
    # ⚠️ 全用 ASCII: 这个仓在 GBK 控制台上跑(实测 UnicodeEncodeError: 'gbk' codec
    # can't encode '✔'), 打勾/警告符号会让脚本在**打摘要那一行**炸掉 —— 而那时
    # 总览图其实已经存好了, 看着像"脚本整个失败"。
    print(f"抓帧   : {len(shots)} 格, 其中**互不相同** {distinct} 格", end="")
    print("  <- 只有 1 格不同 = 根本没动 [BAD]" if distinct <= 1 else "  [OK]")
    print(f"总览图 : {out}")
    return 0 if distinct > 1 else 1


if __name__ == "__main__":
    sys.exit(main())
