"""v3 截图出口 —— 为什么需要它：

`scripts/preview_main.py` 把图写进 `.superpowers/preview/`（项目目录）。本机
**子进程对项目目录只读**（ACL），`QImage.save()` 失败时不抛异常、只返回 False，
于是脚本会打印"已保存"而磁盘上还是上一次的旧图 —— 复核时看的是 11-01 的图。

这个脚本复用 preview_main 的渲染/降级工具，只把输出目录换到可写位置
（默认 `D:\\AI\\tmp\\puresis_shots`），并且**检查 save 返回值**。
它还会往聊天区塞一段样例对话 —— 空聊天区看不出气泡、分组、时间分隔对不对。

用法：
    python scripts/shot_v3.py                    # 银狼 dark + 样例对话
    python scripts/shot_v3.py puresis light
    python scripts/shot_v3.py all                # 多角色 × 深浅
    python scripts/shot_v3.py silver_wolf dark --empty   # 空态
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = Path(os.environ.get("V3_SHOT_DIR", r"D:\AI\tmp\puresis_shots"))
OUT.mkdir(parents=True, exist_ok=True)

SAMPLE = [
    ("user", "今天 code review 学到一手很妙的重构技巧：把状态机的转移表从 if/else "
             "改成查表函数，代码少了一百多行。你觉得这种手法用在我们项目里哪最合适？"),
    ("assistant", "嗯……查表函数，确实比 if/else 干净。你先说你打算用在哪个模块。"),
    ("user", "结算流程。现在那儿有七个分支，每加一个套餐就要动一次 switch。"),
    ("assistant", "那就用。那七个分支本来就是一张表，只是被写成了树。"),
]


def _load_preview():
    spec = importlib.util.spec_from_file_location(
        "puresis_preview", ROOT / "scripts" / "preview_main.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # 只定义函数，main() 受 __main__ 保护
    return mod


def _seed(win, msgs):
    """往聊天区塞样例对话（只走渲染路径，不落库）。"""
    cv = win.chat_view
    try:
        cv.clear_messages()
    except Exception as exc:              # 空态本来就清过了
        print("  clear_messages:", exc)
    base = datetime.now() - timedelta(minutes=12)
    for i, (role, text) in enumerate(msgs):
        cv._add_message(role, text, persona_name=win._header_persona,
                        timestamp=base + timedelta(minutes=i * 2))
    # `_quiesce()` 会停掉窗口里所有 QTimer（包括空态提示的自检），
    # 这里手动同步一次，否则截图上"说点什么吧"会压在对话上。
    if hasattr(win, "_sync_empty_hint"):
        win._sync_empty_hint()


def shot(app, pm, persona: str, mode: str, empty: bool = False) -> bool:
    from PyQt6.QtGui import QColor
    from src.gui import styles
    from src.gui.design_tokens import resolve_accent
    from src.gui.main_window import MainWindow

    accent = resolve_accent(persona)
    theme = "day" if mode == "light" else "night"
    tmp = Path(tempfile.mkdtemp(prefix="puresis_v3_"))
    pm._sandbox(tmp)
    (tmp / "settings.json").write_text(json.dumps(
        {"chat": {"game_mode_enabled": False},
         "ui": {"theme": "light" if mode == "light" else "dark"}}), encoding="utf-8")

    styles.set_theme(theme)
    styles.set_persona_accent(accent.key)

    win = MainWindow()
    pm._quiesce(win)
    win.resize(1200, 750)
    win.show()
    pm._pump(app, 120)
    win._on_theme_switch(theme)
    win._update_persona_ui(accent.label)
    pm._pump(app, 150)

    if not empty:
        _seed(win, SAMPLE)
        pm._pump(app, 250)

    tokens = styles.resolved_tokens()
    img = pm._flatten(win.grab(), QColor(tokens["bg_start"])).toImage()
    suffix = "_empty" if empty else ""
    path = OUT / f"v3_{accent.key}_{mode}{suffix}.png"
    ok = img.save(str(path))
    print(f"  {'OK ' if ok else 'FAIL'} {path}  ({img.width()}x{img.height()})")
    print("      " + pm._readability(img, tokens, win))

    win.hide()
    pm._quiesce(win)
    win.deleteLater()
    app.sendPostedEvents(None, __import__("PyQt6.QtCore", fromlist=["QEvent"]).QEvent.Type.DeferredDelete)
    pm._release_shared_state()
    return bool(ok)


def main(argv):
    pm = _load_preview()
    pm.OUT_DIR = OUT

    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)

    empty = "--empty" in argv
    args = [a for a in argv if not a.startswith("--")]

    if args and args[0] == "all":
        combos = [(k, m) for k in ("silver_wolf", "puresis", "flare", "kelsier",
                                   "dafeiyu") for m in ("dark", "light")]
    elif args:
        combos = [(args[0], args[1] if len(args) > 1 else "dark")]
    else:
        combos = [("silver_wolf", "dark")]

    started = time.time()
    bad = [c for c in combos if not shot(app, pm, c[0], c[1], empty)]
    print(f"输出目录: {OUT}  耗时 {time.time() - started:.1f}s")
    if bad:
        print("❌ 未写出:", bad)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
