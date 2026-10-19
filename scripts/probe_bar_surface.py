# -*- coding: utf-8 -*-
"""A/B 探针: 标题条与角色头部的**底色**该用哪一格面(P5 条底迁移的前置裁决)

为什么先出图而不是直接改: 条的底色和紧邻的角色头部是**同一个值**
(`Theme.header_bg`, 浅 `#ede4ff` / 深 `#1c1230`, 中间只隔一道 3px 分隔线)。
只迁条不迁头部, 两者之间会留一条看得见的接缝 —— 这是"迁哪几格"的选择,
不是"对不对"的问题, 得眼睛定。

四个变体(同一份真 QSS, 只换那**一行** background 的取值):
    A 现状            条=header_bg      头部=header_bg
    B 两条都迁容器    条=bg_container   头部=bg_container
    C 只迁条(看接缝)  条=bg_container   头部=header_bg
    D 两条都用浮层    条=overlay_bg     头部=overlay_bg
用法: python scripts/probe_bar_surface.py [角色]
输出: .superpowers/preview/bar_surface_<mode>.png  (四变体叠一条, 左侧注变体名)
"""
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import preview_main as P                                    # noqa: E402
from PyQt6.QtCore import Qt, QRect                          # noqa: E402
from PyQt6.QtGui import QColor, QFont, QPainter, QPixmap    # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget             # noqa: E402

CROP_H = 190          # 覆盖 条(42) + 分隔线(3) + 角色头部(78) + 一点聊天区
PAD = 210             # 左侧注记栏

VARIANTS = [
    ("A 现状(两条 header_bg)", None, None),
    ("B 两条都迁 bg_container", "bg_container", "bg_container"),
    ("C 只迁条(看接缝)", "bg_container", None),
    ("D 两条都 overlay_bg", "overlay_bg", "overlay_bg"),
]


def _swap(sheet: str, old: str, new: str) -> str:
    """把该表里**那一处**底色换掉 —— 不是重写表, 于是 A/B 只差这一行"""
    n = sheet.count(old)
    assert n == 1, f"底色 {old} 在这张表里出现 {n} 次, 不敢盲换: {sheet[:200]}"
    return sheet.replace(old, new)


def run_mode(app, persona_key, mode, tmp):
    from src.gui import styles
    from src.gui.design_tokens import resolve_accent
    from src.gui.main_window import MainWindow
    from src.gui.styles import get_persona_header_style, get_titlebar_style

    accent = resolve_accent(persona_key)
    theme_name = "day" if mode == "light" else "night"
    (tmp / "settings.json").write_text(
        '{"chat": {"game_mode_enabled": false}, "ui": {"theme": "%s"}}'
        % ("light" if mode == "light" else "dark"), encoding="utf-8")
    styles.set_theme(theme_name)
    styles.set_persona_accent(accent.key)

    win = MainWindow()
    P._quiesce(win)
    win.resize(1200, 750)
    win.show()
    P._pump(app, 120)
    win._on_theme_switch(theme_name)
    win._update_persona_ui(accent.label)
    P._pump(app, 150)

    bar = win._titlebar
    head = win.findChild(QWidget, "personaHeader")
    assert head is not None, "找不到认领 #personaHeader 的角色头部"
    tok = styles.resolved_tokens()
    old = styles._current.header_bg
    bar_qss, head_qss = get_titlebar_style(), get_persona_header_style()

    shots = []
    for label, bar_key, head_key in VARIANTS:
        bar.setStyleSheet(bar_qss if bar_key is None
                          else _swap(bar_qss, old, tok[bar_key]))
        head.setStyleSheet(head_qss if head_key is None
                           else _swap(head_qss, old, tok[head_key]))
        P._pump(app, 90)
        pane = P._flatten(win.grab(), QColor(tok["bg_start"])).toImage() \
            .copy(QRect(0, 0, win.width(), CROP_H))
        # 落像素: 取两个**空白**点(避开 logo/头像/文字/右侧三键), 免得靠眼睛在
        # 缩略图上看"有没有接缝" —— 这两格只差几个亮度百分点, 目测不可靠。
        shot_bar, shot_head = QColor(pane.pixel(1000, 20)).name(), \
            QColor(pane.pixel(1000, 100)).name()
        shots.append((label, pane, bar_key or "header_bg", head_key or "header_bg"))
        print("    条=%-14s 头部=%-14s  实测条 %s 实测头 %s  %s"
              % (tok[bar_key] if bar_key else old,
                 tok[head_key] if head_key else old,
                 shot_bar, shot_head, label))

    strip = QPixmap(win.width() + PAD, CROP_H * len(shots))
    p = QPainter(strip)
    p.fillRect(strip.rect(), QColor(tok["bg_start"]))
    p.setFont(styles.px_mono_font(9))   # px 口径(P6 收口; 理由同 probe_wechat_states)
    p.setPen(QColor("#e6edf3") if mode == "dark" else QColor("#23272f"))
    for i, (label, pane, bk, hk) in enumerate(shots):
        p.drawImage(PAD, i * CROP_H, pane)
        p.drawText(6, i * CROP_H + 16, PAD - 12, CROP_H - 8,
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop,
                   "%s\n条 %s\n头 %s" % (label, bk, hk))
        p.setPen(QColor("#8b949e"))
        p.drawLine(0, i * CROP_H, strip.width(), i * CROP_H)
        p.setPen(QColor("#e6edf3") if mode == "dark" else QColor("#23272f"))
    p.end()
    out = P.OUT_DIR / f"bar_surface_{mode}.png"
    strip.save(str(out))
    print("  %s" % out)

    win.close()
    win.deleteLater()
    P._pump(app, 80)


def main():
    sys.stdout.reconfigure(errors="replace")
    sys.path.insert(0, str(ROOT / "scripts"))
    persona = sys.argv[1] if len(sys.argv) > 1 else "银狼"
    P.OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="puresis_barsurface_"))
    P._sandbox(tmp)
    app = QApplication.instance() or QApplication(sys.argv)
    for mode in ("dark", "light"):
        print("[%s]" % mode)
        run_mode(app, persona, mode, tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
