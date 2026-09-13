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
"""
import os
import sys
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)          # 明确要真屏幕
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt5.QtCore import QEventLoop, QTimer
from PyQt5.QtGui import QColor, QImage, QPainter
from PyQt5.QtWidgets import QApplication

COLORS = ["Relax", "Interact"]                    # 依次演示的动画


def pump(app, ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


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

    shots = []
    order = []
    per = seconds / len(COLORS)
    for name in COLORS:
        pet.set_emotion("happy" if name != pet.ANIM_IDLE else "idle")
        pump(app, 150)
        got = []
        t0 = QTimer()
        steps = 8
        for i in range(steps):
            pump(app, int(per * 1000 / steps))
            got.append(pet._image_label.grab().toImage())
        shots.extend(got)
        order.append((name, pet._player.name, len(got)))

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
    print(f"动画   : {pet.ANIM_FOR_EMOTION}")
    for name, playing, n in order:
        print(f"  请求 {name:<9} 实播 {playing:<9} 抓 {n} 格")
    print(f"抓帧   : {len(shots)} 格, 其中**互不相同** {distinct} 格", end="")
    print("  ← 只有 1 格不同 = 根本没动 ⚠️" if distinct <= 1 else "  ✔")
    print(f"总览图 : {out}")
    return 0 if distinct > 1 else 1


if __name__ == "__main__":
    sys.exit(main())
