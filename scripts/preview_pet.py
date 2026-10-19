"""桌宠动画预览 —— 把真窗口在真屏幕上跑起来, 抓成一格一格的图

用法:
    python scripts/preview_pet.py                       # 凯尔希, 2.5 秒
    python scripts/preview_pet.py 银狼 1.5
    python scripts/preview_pet.py 凯尔希 3 out.png
    python scripts/preview_pet.py 凯尔希 3 out.png sale14      # 指定外观 key
    python scripts/preview_pet.py --outfits [角色] [out.png]   # 三套外观同屏对照

为什么要"真屏幕"而不是离屏: 这个窗走 Windows 的 layered window 路径
(FramelessWindowHint|Tool|StaysOnTop|SubWindow + WA_TranslucentBackground),
离屏平台下那条路径根本不跑。**离屏绿 ≠ 真机上动得起来**, 这个仓吃过这个亏。

抓的是**图片标签**的 grab(), 不是整窗 —— 整窗带透明和阴影, 拼出来看不清;
标签就是帧本身。注意 grab() 会强制重绘(见 memory「grab() 会强制整树重绘」),
所以这里能证明的是"帧确实在按序换", 不能用来证"漏了刷新钩子"那类问题。

顺带打一份**角色像素尺寸对照**: 站立批和躺坐批是**分两批渲的**(共用缩放、各自
居中), 站姿和坐姿的高度本来就不同, 但**同一个角色不该因为换了个画框就整体缩放**。
这份数只有看着对得上, "两批一样大"才算真验过。

`--outfits` 是**换装**那一轮的验收口: 三套外观共用**一个**全局缩放, 换装不许跳
大小。它比上面那张表多两列 —— manifest 里的 scale(三套必须逐位相等)和墨盒中心
偏移(只对"独处一批"的动画要求贴零, 多动画共框的那几档本来就允许偏)。
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)          # 明确要真屏幕
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

# ⚠️ CELL 必须**等于** pet_size: 取 132 会把 120px 的抓帧**放大**, 看着发虚,
# 让人误以为是帧本身糊 —— 那是拼图的假象, 不是素材的问题。
CELL, PAD, HDR, GUT = 120, 6, 16, 96


def pump(app, ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def ink_center(img):
    """一张抓帧里非透明像素的包围盒 (w, h) 与中心 (cx, cy); 全透明返回全零"""
    import numpy as np
    im = img.convertToFormat(QImage.Format.Format_ARGB32)
    h, w = im.height(), im.width()
    px = np.frombuffer(im.constBits().asarray(h * w * 4), dtype=np.uint8)
    ys, xs = np.nonzero(px.reshape(h, w, 4)[:, :, 3] > 0)
    if not len(xs):
        return 0, 0, 0.0, 0.0
    return (int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1),
            (int(xs.min()) + int(xs.max())) / 2.0, (int(ys.min()) + int(ys.max())) / 2.0)


def ink_box(img):
    """一张抓帧里非透明像素的包围盒 (w, h); 全透明返回 (0, 0)"""
    w, h, _, _ = ink_center(img)
    return w, h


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


def grab_n(pet, app, n=4, gap=120):
    """连抓 n 张; 单帧的姿势差会骗人, 多抓几张取最大的那个墨盒"""
    got = []
    for _ in range(n):
        pump(app, gap)
        got.append(pet._image_label.grab().toImage())
    return got


def biggest_ink(imgs):
    """一组抓帧里**面积最大**的那个墨盒与它的中心 —— 比"最后一帧"稳

    呼吸/摆动让单帧忽高忽低, 拿一帧比"三套一样大吗"会被姿势差吃掉, 而姿势差
    本来就是设计允许的(站姿和坐姿当然不一样高)。
    """
    best = (0, 0, 0.0, 0.0)
    for im in imgs:
        w, h, cx, cy = ink_center(im)
        if w * h > best[0] * best[1]:
            best = (w, h, cx, cy)
    return best


def outfits_mode(app, persona, out):
    """三套外观的**同屏对照** —— 换装会不会跳大小/画歪, 看这张表

    口径(见 memory「取景=缩放全域统一、居中按姿势分批」):
      · 三套共用**一个**全局缩放 ⇒ manifest 的 scale 必须**逐位相等**, 不等就是
        "换个时装角色突然变大变小";
      · 居中**按批**算 ⇒ 只有"独处一批"的动画才要求墨盒贴画布中心, 站姿+躺姿
        共框的那些档, 单看某一档偏一点是**对的**。所以那一列按 manifest.batch
        有没有第二个动画决定打数还是打"—"。
    """
    from src.gui.desktop_overlay import DesktopOverlay
    pet = DesktopOverlay(persona=persona)
    pet.show()
    pump(app, 300)                                 # 让窗口真上屏、首帧铺好
    pet._image_label.setGraphicsEffect(None)       # 发光会被 grab 一起画进来(见上)

    rows, sheet_rows, scales = [], [], {}
    for key, label, _rel in pet.available_outfits():
        pet.set_outfit(key)
        cells = []
        for state in ("Relax", "Sit"):
            if state == "Relax":
                pet._poke()                        # 闲置计时归零 ⇒ 回到待机档
            else:
                pet._last_activity = time.time() - (pet.SIT_AFTER + 1)
            pet._on_idle_tick()
            # ⚠️ manifest 在**动画子目录**里(`<模型>/<动画>/manifest.json`),
            # `_animation_model()` 给的是**模型**那一层 —— 少拼一级就 silently
            # 读到空字串, 于是每一档都被当成"独处一批", 多动画共框的那几档
            # 会被判成"画歪了"(第一版就是这么误报的)。
            play = pet._player.name
            mf = pet._animation_model() / play / "manifest.json"
            man = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}
            scales[f"{label}/{state}"] = man.get("scale")
            got = grab_n(pet, app)
            w, h, cx, cy = biggest_ink(got)
            solo = len(str(man.get("batch", "")).split(",")) == 1
            off = cx - got[0].width() / 2.0 if solo else None
            rows.append((label, key, state, play, w, h, off))
            cells.extend(got[:2])
        sheet_rows.append((f"{label} {key}", cells))
    pet.hide()

    # ── 拼对照图: 每行一套外观, 列是 [Relax ×2, Sit ×2] ──
    W = GUT + 4 * (CELL + PAD) + PAD
    H = HDR + len(sheet_rows) * (CELL + PAD + HDR) + PAD
    sheet = QImage(W, H, QImage.Format.Format_ARGB32)
    sheet.fill(QColor("#2b2b33"))
    pt = QPainter(sheet)
    pt.setPen(QColor("#ffffff"))
    for j, name in enumerate(("Relax", "Relax", "Sit", "Sit")):
        pt.drawText(GUT + j * (CELL + PAD) + 2, HDR - 4, name)
    for i, (label, cells) in enumerate(sheet_rows):
        y0 = HDR + i * (CELL + PAD + HDR)
        pt.drawText(4, y0 + CELL // 2, label)
        for j, im in enumerate(cells):
            pt.drawImage(GUT + j * (CELL + PAD), y0,
                         im.scaled(CELL, CELL, aspectRatioMode=1, transformMode=1))
    pt.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(str(out))

    # ⚠️ 全用 ASCII(见下面 main 里那段注释): GBK 控制台打不出 ✔/⚠
    print(f"角色   : {persona}   (外观 {len(sheet_rows)} 套, 缩放应逐位相等)")
    print(f"  {'外观':<10}{'key':<10}{'档位':<8}{'实播':<10}{'角色 px':>10}{'中心偏':>10}")
    bad = []
    for label, key, state, play, w, h, off in rows:
        cell = "   --  " if off is None else f"{off:+7.1f}px"
        flag = ""
        if off is not None and abs(off) > 2:       # 独处一批 ⇒ 必须贴中心(帧里 ≤2px)
            flag = "  [BAD 画歪了]"
            bad.append(f"{label}/{state} 横向偏 {off:+.1f}px")
        print(f"  {label:<10}{key:<10}{state:<8}{play:<10}{f'{w}x{h}':>10}{cell:>10}{flag}")
    print("缩放   : " + ", ".join(f"{k}={v}" for k, v in scales.items()))
    miss = [k for k, v in scales.items() if v is None]
    if miss:
        bad.append("这些档读不到 manifest(缩放没验到): " + ", ".join(miss))
    uniq = {round(v, 12) for v in scales.values() if v is not None}
    if len(uniq) > 1:
        bad.append(f"三套的 scale 不等({sorted(uniq)}) ⇒ 换装会跳大小")
    print("判据   : " + ("全部通过 [OK]" if not bad else "[BAD] " + "; ".join(bad)))
    print(f"对照图 : {out}")
    return 1 if bad else 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--outfits":
        persona = sys.argv[2] if len(sys.argv) > 2 else "凯尔希"
        out = Path(sys.argv[3]) if len(sys.argv) > 3 else (
            ROOT / ".superpowers" / "preview" / "pet_outfits.png")
        return outfits_mode(QApplication(sys.argv), persona, out)

    persona = sys.argv[1] if len(sys.argv) > 1 else "凯尔希"
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 2.5
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else (
        ROOT / ".superpowers" / "preview" / "pet_anim.png")
    want_outfit = sys.argv[4] if len(sys.argv) > 4 else ""

    app = QApplication(sys.argv)

    from src.gui.desktop_overlay import DesktopOverlay
    pet = DesktopOverlay(persona=persona)
    pet.show()
    pump(app, 300)                                 # 让窗口真上屏、首帧铺好

    if want_outfit:
        # 走的是**真入口**(和菜单点击同一条路): 拒了就说清楚, 别拿默认那套的图
        # 冒充"我指定了外观" —— 这正是这个仓反复踩的"名字和画面对不上"。
        if not pet.set_outfit(want_outfit):
            print(f"[BAD] 外观 key {want_outfit!r} 不适用, 没有这套帧; "
                  f"可选: {[k for k, _l, _r in pet.available_outfits()]}")
            return 1
    print(f"外观   : {pet.outfit() or '(默认档)'}   帧目录: {pet._animation_model()}")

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
    cols = 8
    rows = (len(shots) + cols - 1) // cols
    sheet = QImage(cols * (CELL + PAD) + PAD, rows * (CELL + PAD + HDR) + PAD,
                   QImage.Format.Format_ARGB32)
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
