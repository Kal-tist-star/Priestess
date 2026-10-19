# -*- coding: utf-8 -*-
"""现场探针: 微信状态标签的**渲染像** —— 七档 × 深/浅两档, 出图 + 逐档落到像素

为什么单独来一条(门禁已经断过一遍了): 门禁断的是"解析后的调色板"与"取值来源",
这里要回答的是**用户看得见的那一问** —— 这条标签在真窗口里画出来是什么色、
跟条底够不够读。P4 微信批次从"9 处硬编码色"改成"属性规则下发", 视觉验收就该
落在这种图上, 而不是再看一次字符串。

用法:
    python scripts/probe_wechat_states.py            # 银狼 × 深/浅, 七档
    python scripts/probe_wechat_states.py 流萤        # 换个角色(主色是角色相关的)

输出(.superpowers/preview/):
    wechat_states_<mode>.png   七档叠一条(左侧注状态名与实测对比度)
    wechat_qr_<mode>.png       扫码弹窗真身
退出码: 0 = 全部达标或命中**已登记残值**; 1 = 有档低于 3:1 且不在登记表里。

────────────────────────────────────────────────────────────────────────
出图的两个已实测坑(同 preview_main):
1. **QT_QPA_PLATFORM 必须是 windows** —— 离屏平台零字体, 画出来只有底色没有字形,
   这条探针就白跑了(它量的正是字形墨色)。
2. **外壳与令牌层都得在构造 MainWindow 之前定好**, 构造后再切只刷到一半。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import preview_main as P                       # noqa: E402  复用沙箱/事件循环/合成底

from PyQt6.QtCore import QPoint, QRect, Qt     # noqa: E402
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPixmap   # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog, QLabel          # noqa: E402

# 驱动顺序 = 用户实际会撞见的顺序(启动 → 扫码 → 连上 → 过期/报错 → 停止)
# (条上的 wxState, 控制器认的 status, detail)。status=None ⇒ 本地态, 直接 _set_state
# —— `connecting` 就是这一档: 它由 start() 直接设, 不进 _STATUS。
DRIVE = [
    ("connecting",   None,           None),
    ("qr",           "qr_ready",     "https://example.invalid/qr"),
    ("scanned",      "scanned",      None),
    ("connected",    "connected",    None),
    ("expired",      "token_expired", None),
    ("error",        "error",        "连接超时"),
    ("idle",         "disconnected", None),
]
# 登记残值(实测: 条底还是旧 Theme 的 #ede4ff, 迁到令牌 bg_container 后这集合必须变空)
REGISTERED = {("light", "connecting"), ("light", "scanned"), ("light", "connected")}
FLOOR = 3.0


def _lum(c):
    out = []
    for v in (c.redF(), c.greenF(), c.blueF()):
        out.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def _ratio(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _deemoji(s: str) -> str:
    """摘掉开头的符号字形 —— 量**正文**墨色时必须先摘

    状态文案都以 emoji 开头, 而 emoji 走的是**彩色字形**(Segoe UI Emoji), 不受 QSS
    的 color 管; 它的像素对比度常常压过正文。实测(本探针第一版): 深色档 `qr` 量到
    `#bebebe` 是 🔗 的灰链、`scanned` 量到 📱 的屏、`expired` 量到 ⚠ 的橙 —— 三格
    全都不是正文色, 表看着像"每档都变了", 其实只证明字形是彩色的。
    """
    import re
    return re.sub(r"^[^\w一-鿿]+", "", s)


def _sample(img: QImage, rect) -> dict:
    """在 rect 里量 '底' 与 '墨' —— 底 = 众数色, 墨 = 对底对比度最大的那个像素

    字形是抗锯齿的, 取众数会量到边缘的半透明像素; 取**对比度极值**才是笔画芯,
    也正是用户在屏幕上读到的那个色。空 rect(标签被清空)返回 None 让调用方说清楚。
    """
    if rect.width() < 4 or rect.height() < 4:
        return None
    hist = {}
    best = None
    for y in range(rect.top(), rect.bottom() + 1):
        for x in range(rect.left(), rect.right() + 1):
            c = QColor(img.pixel(x, y))
            hist[c.name()] = hist.get(c.name(), 0) + 1
    # 底: 出现过最多且横向铺满的那类像素(QSS 的纯色底), 直接取众数
    bg_hex = max(hist.items(), key=lambda kv: kv[1])[0]
    bg = QColor(bg_hex)
    for y in range(rect.top(), rect.bottom() + 1):
        for x in range(rect.left(), rect.right() + 1):
            c = QColor(img.pixel(x, y))
            r = _ratio(c, bg)
            if best is None or r > best[0]:
                best = (r, c.name(), x, y)
    return {"bg": bg_hex, "ink": best[1], "ratio": best[0], "at": (best[2], best[3]),
            "n_ink": sum(n for h, n in hist.items() if h != bg_hex)}


def _bar_shot(app, win):
    """抓整条标题栏 + 量 #titleBarWechat 的墨色"""
    P._pump(app, 60)
    bar = win._titlebar
    lbl = bar.findChild(QLabel, "titleBarWechat")
    assert lbl is not None, "标题栏里没有认领 #titleBarWechat"
    pix = bar.grab()
    img = pix.toImage()
    tl = lbl.mapTo(bar, QPoint(0, 0))
    rect = QRect(tl.x(), tl.y(), lbl.width(), lbl.height())
    return pix, img, _sample(img, rect), lbl


def run_mode(app, persona_key, mode, tmp):
    from src.gui import styles
    from src.gui.design_tokens import resolve_accent
    from src.gui.main_window import MainWindow

    accent = resolve_accent(persona_key)
    theme_name = "day" if mode == "light" else "night"
    (tmp / "settings.json").write_text(json.dumps(
        {"chat": {"game_mode_enabled": False},
         "ui": {"theme": "light" if mode == "light" else "dark"}}), encoding="utf-8")
    styles.set_theme(theme_name)
    styles.set_persona_accent(accent.key)

    win = MainWindow()
    P._quiesce(win)
    win.resize(1200, 750)
    win.show()                                   # 坑 1: 真平台上先 show 才有字形
    P._pump(app, 120)
    win._on_theme_switch(theme_name)
    win._update_persona_ui(accent.label)
    P._pump(app, 150)

    ctrl = win._wechat_ctrl
    real_dialog = ctrl._show_qr_dialog            # 出图期间不许弹模态框
    ctrl._show_qr_dialog = lambda url: None
    QDialog.exec = lambda self: 0                # 双保险: 模态框在无人值守时会挂死

    rows, table = [], []
    for state, status, detail in DRIVE:
        if status is None:
            win._titlebar.findChild(QLabel, "titleBarWechat").setText("⏳ 连接中...")
            ctrl._set_state(state)
        else:
            ctrl._update_ui(status, detail or "")
        pix, img, m, lbl = _bar_shot(app, win)      # 图里保留真文案(带字形)
        rows.append((state, pix))
        bare = _deemoji(lbl.text())
        if bare and bare != lbl.text():
            lbl.setText(bare)                       # 只量正文那一遍
            P._pump(app, 50)
            _, _, m2, _ = _bar_shot(app, win)
            m["bare"] = m2
        table.append((state, lbl.text(), m))

    # 七档叠一条, 左侧留白写状态名 + 实测对比度
    w, h = rows[0][1].width(), rows[0][1].height()
    pad = 250
    strip = QPixmap(w + pad, h * len(rows))
    base = QColor(styles.resolved_tokens()["bg_start"])
    p = QPainter(strip)
    p.fillRect(strip.rect(), base)
    # px 口径, 与全仓同一把尺子(P6 收口): 这是**画在 QPixmap 上的 QPainter 字体**,
    # 没有控件可登记、也就无所谓"跟不跟字号设置", 但裸 QFont(家族, pt) 是那种
    # 最容易被复制进真实 UI 代码的形状 —— scripts/ 也在 G1 的扫描面里。
    p.setFont(styles.px_mono_font(9))
    p.setPen(QColor("#ffffff") if mode == "dark" else QColor("#111111"))
    for i, (state, pix) in enumerate(rows):
        p.drawPixmap(pad, i * h, pix)
        m = table[i][2]
        e = (m or {}).get("bare") or m
        txt = "%s\nno-ink(空断)" % state if not e else \
              "%s  %.2f:1\nink %s" % (state, e["ratio"], e["ink"])
        p.drawText(4, i * h + 14, pad - 8, h - 4,
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignVCenter, txt)
    p.end()
    out = P.OUT_DIR / f"wechat_states_{mode}.png"
    strip.save(str(out))
    print("  %s" % out)

    # 扫码弹窗真身(exec_ 已替身)
    ctrl._show_qr_dialog = real_dialog
    real_dialog("https://example.invalid/qr")
    dlg = [d for d in win.findChildren(QDialog) if d.windowTitle() == "微信扫码登录"][-1]
    dlg.show()
    P._pump(app, 120)
    shot = dlg.grab().toImage()
    win_pal = dlg.palette().window().color()
    out2 = P.OUT_DIR / f"wechat_qr_{mode}.png"
    P._flatten(dlg.grab(), win_pal).toImage().save(str(out2))
    center = QColor(shot.pixel(shot.width() // 2, 8)).name()
    print("  %s   底(调解后取中心像素)= %s   调色板 Window=%s"
          % (out2, center, win_pal.name()))
    dlg.close()
    ctrl._show_qr_dialog = lambda url: None

    for state, text, m in table:
        if m is None:
            print("    %-14s 文案空 -> 无墨可量(空断)" % state)
            continue
        e = m.get("bare") or m                 # 正文那遍(摘掉彩色字形)
        flag = "" if e["ratio"] >= FLOOR else "  <<< 低于 %g:1" % FLOOR
        note = ""
        if m.get("bare") and m["ink"] != e["ink"]:
            note = "   [含字形那遍量到 %s %.2f:1 —— 那是字形不是正文]" \
                   % (m["ink"], m["ratio"])
        print("    %-14s %-16s ink %s  bg %s  %.2f:1%s%s"
              % (state, _deemoji(text) or "(空)", e["ink"], e["bg"], e["ratio"],
                 flag, note))

    win.close()
    win.deleteLater()
    P._pump(app, 80)
    return table


def main():
    # 本机控制台是 GBK, 而状态文案里有 ⏳/✅ 这类字符 —— 不设 replace 会在**打印**
    # 时崩(实测: 出图都好了, 死在最后那张表上, 控制台里只剩一条"未捕获异常")。
    sys.stdout.reconfigure(errors="replace")
    persona = sys.argv[1] if len(sys.argv) > 1 else "银狼"
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    P.OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="puresis_wxprobe_"))
    P._sandbox(tmp)
    print("沙箱: %s" % tmp)
    app = QApplication.instance() or QApplication(sys.argv)

    offenders = []
    for mode in ("dark", "light"):
        print("[%s]" % mode)
        for state, text, m in run_mode(app, persona, mode, tmp):
            if m is None:
                continue
            e = m.get("bare") or m
            if e["ratio"] < FLOOR and (mode, state) not in REGISTERED:
                offenders.append("%s/%s = %.2f:1" % (mode, state, e["ratio"]))

    if offenders:
        print("\n!! 低于 %g:1 且不在登记表里: %s" % (FLOOR, "; ".join(offenders)))
        return 1
    print("\n全部达标, 或命中已登记残值(条底迁到令牌 bg_container 后那 3 格应变空)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
