"""桌宠逐帧刷新探针 —— 退掉 desktop_overlay.py:114 那条"不能做动画"的风险

用法:
    python scripts/probe_pet_framerate.py                 # 用默认帧目录
    python scripts/probe_pet_framerate.py <帧目录> [fps]

背景
----
DesktopOverlay 的窗口标志(FramelessWindowHint|Tool|WindowStaysOnTopHint|SubWindow
+ WA_TranslucentBackground)让 Qt 走 Windows 的 UpdateLayeredWindow 路径。那条注释
写的是"逐帧**移动/缩放**会触发 UpdateLayeredWindowIndirect 报错并刷屏日志"。

注意它说的是**移动/缩放**, 不是"换图": `_update_image()` 只调 `setPixmap()`, 窗口
几何纹丝不动。所以"能不能做动画"和"能不能逐帧动窗口"是两个不同的问题, 注释里那句
话**没有**回答前者。本探针就是去实测前者。

判据(三条一起看, 缺一条结论就不成立)
------------------------------------
  A. 换图路: 逐帧 setPixmap 跑完一整轮, 无 Qt 告警 → 动画可以走换图这条路
  B. 像素路: 每帧内容真的换了(cacheKey 变 + 窗口抓帧内容变) —— 防"没报错但也没画"
  C. 对照路: 逐帧 move() **必须**报错。对照组不红 ⇒ 本探针没有区分度, A 的"干净"
     是假通过, 退出码 2 如实报"无结论"。

退出码: 0=换图路干净且对照有效 / 1=换图路有缺陷 / 2=出不了结论(探针无区分度)

⚠️ 需要**真显示器**(不是离屏): layered window 的更新路径只有在窗口真上屏时才跑。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt5.QtCore import QTimer, QtMsgType, qInstallMessageHandler, QEventLoop, qWarning
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QApplication

DEFAULT_FRAME_DIR = ROOT.parent / "ark_models_out" / "frames" / "kalts_default" / "Relax"

# ── Qt 消息捕获: 告警走 qInstallMessageHandler, 不去猜 stderr(Windows 上不可靠) ──
MESSAGES = []
_LEVEL = {QtMsgType.QtDebugMsg: "debug", QtMsgType.QtInfoMsg: "info",
          QtMsgType.QtWarningMsg: "warn", QtMsgType.QtCriticalMsg: "crit",
          QtMsgType.QtFatalMsg: "fatal"}


def _handler(mode, ctx, msg):
    MESSAGES.append((_LEVEL.get(mode, "?"), msg))


def layered_errors():
    """挑出与 layered window 更新有关的告警"""
    keys = ("UpdateLayeredWindow", "setGeometry", "layered", "Layered")
    return [(lv, m) for lv, m in MESSAGES if any(k in m for k in keys)]


def run_phase(widget, frames, fps, mode):
    """跑一轮: mode='swap' 换图 / 'move' 逐帧移动窗口(对照)"""
    MESSAGES.clear()
    label = widget._image_label
    keys, shots = [], []
    got = []

    loop = QEventLoop()
    i = [0]

    def tick():
        if i[0] >= len(frames):
            loop.quit()
            return
        pm = frames[i[0]]
        if mode == "swap":
            label.setPixmap(pm)
        elif mode == "move":
            widget.move(widget.x() + (2 if i[0] % 2 == 0 else -2), widget.y())
        elif mode == "resize":
            # 注释里"移动/**缩放**"的另一半: 逐帧改窗口几何, layered 表面每帧重建
            widget.resize(widget.width() + (1 if i[0] % 2 == 0 else -1), widget.height())
        keys.append(label.pixmap().cacheKey() if not label.pixmap().isNull() else 0)
        if i[0] in (0, len(frames) // 2, len(frames) - 1):
            img = label.grab().toImage()
            shots.append(img.constBits().asstring(img.byteCount()))
        i[0] += 1
        QTimer.singleShot(int(1000 / fps), tick)

    QTimer.singleShot(0, tick)
    loop.exec_()
    return keys, shots, list(MESSAGES)


def main():
    frame_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_FRAME_DIR
    fps = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0

    files = sorted(frame_dir.glob("frame_*.png"))
    if not files:
        print(f"❌ 帧目录里没有 frame_*.png: {frame_dir}")
        return 2

    qInstallMessageHandler(_handler)
    app = QApplication(sys.argv)          # ⚠️ 必须在任何 QPixmap **之前**:
                                          # Qt 的 QPixmap 依赖 QGuiApplication 已存在,
                                          # 先建 pixmap 是未定义行为 —— 实测直接硬崩,
                                          # 没有 traceback、没有输出, 只有退出码(像"文件没跑")

    frames = [QPixmap(str(f)) for f in files]
    bad = [f.name for f, p in zip(files, frames) if p.isNull()]
    if bad:
        print(f"❌ 有帧加载失败: {bad[:5]}")
        return 2

    from src.gui.desktop_overlay import DesktopOverlay
    pet = DesktopOverlay(persona="凯尔希")
    pet.show()
    app.processEvents()

    print(f"帧目录: {frame_dir}")
    print(f"帧数: {len(frames)}  尺寸: {frames[0].width()}x{frames[0].height()}  fps: {fps}")
    print(f"窗口: {pet.width()}x{pet.height()}  flags=0x{int(pet.windowFlags()):x}")

    x0, y0, w0, h0 = pet.x(), pet.y(), pet.width(), pet.height()

    def reset():
        pet.resize(w0, h0)
        pet.move(x0, y0)
        app.processEvents()

    try:
        # ── [0] 区分度前置 ──
        # 先证明"捕获管道是活的"再谈结论: 合成一条告警, 它必须被 layered_errors()
        # 挑出来。这一步不红, 下面所有的"0 条告警"都可能是管道哑了, 全绿也不足信。
        MESSAGES.clear()
        qWarning("synthetic probe: UpdateLayeredWindowIndirect self-test")
        plumbing_ok = bool(layered_errors())
        print(f"\n[0] 捕获管道自检: {'OK (合成告警被捕获)' if plumbing_ok else '❌ 合成告警未捕获 -> 下面全绿不足信'}")

        # ── [A] 换图路 ──
        keys, shots, msgs = run_phase(pet, frames, fps, "swap")
        distinct = len(set(keys))
        pix_changed = len(set(shots)) == len(shots)
        errs = layered_errors()
        print(f"[A] 换图路 {len(keys)} 帧, Qt 消息 {len(msgs)} 条, layered 告警 {len(errs)} 条")
        for lv, m in msgs[:5]:
            print(f"      [{lv}] {m[:110]}")
        # ── [B] 像素路: 防"没报错但也没画" ──
        print(f"[B] cacheKey 不同值 {distinct}/{len(keys)}  抓帧内容 "
              f"{'有变化' if pix_changed else '**完全没变**'}")
        swap_ok = not errs and distinct > 1 and pix_changed

        # ── [C] 对照组: 注释说"逐帧移动/缩放"会报错, 两半都试 ──
        controls = {}
        for mode in ("move", "resize"):
            reset()
            _, _, cm = run_phase(pet, frames[: min(len(frames), 20)], fps, mode)
            cerrs = layered_errors()
            controls[mode] = bool(cerrs)
            print(f"[C/{mode}] Qt 消息 {len(cm)} 条, layered 告警 {len(cerrs)} 条"
                  f"{'  ← 复现了' if cerrs else ''}")
            for lv, m in cm[:3]:
                print(f"      [{lv}] {m[:110]}")
        reset()
        control_ok = any(controls.values())

        print("\n" + "=" * 62)
        if not plumbing_ok:
            print("结论: **无结论** —— 捕获管道自检没过, 本探针测不了这件事。")
            return 2
        if not control_ok:
            print("结论: **无结论** —— 管道是活的, 但对照组(逐帧 move/resize)一个都没复现,")
            print("      说明注释那条风险在本机这个 Qt 版本上重现不出来。此时 A 的'干净'")
            print("      只能说'没测出问题', 不能说'证明了安全' —— 如实记下, 别当已证。")
            return 2
        if swap_ok:
            print("结论: **换图路干净** —— 逐帧 setPixmap 全程无告警, 且帧真的换了(B)。")
            print("      对照组能报错 ⇒ 探针有区分度。注释那条约束的是逐帧移动/缩放,")
            print("      不是逐帧换图 —— 桌宠走换图这条路做动画是安全的。")
            return 0
        print("结论: **换图路有缺陷** —— 逐帧 setPixmap 会触发 layered 告警, 见上。")
        return 1
    finally:
        pet.hide()
        pet.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    sys.exit(main())
