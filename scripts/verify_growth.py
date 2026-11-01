# -*- coding: utf-8 -*-
"""星图生长实机验证（定调 2：聊得越深图越长）—— 沙箱库 INSERT 一条新记忆，
驱动 grow() 增量更新，断言新节点进场 + v2 脉冲星扩散环，截图存证。

用法: python scripts/verify_growth.py
零副作用: chats.db 是拷贝（读写随意的那份），真实库不动。
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(ROOT))

# ⚠️ WebEngine 导入序纪律: main_window(→QtWebEngineWidgets) 必须先于 QApplication
from src.gui import main_window  # noqa: E402

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

OUT_DIR = ROOT / ".superpowers" / "preview"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))


def _pump(app, ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _flatten(pix, bg):
    out = QPixmap(pix.size())
    painter = QPainter(out)
    painter.fillRect(out.rect(), bg)
    painter.drawPixmap(0, 0, pix)
    painter.end()
    return out


def _shot(win, name):
    from src.gui import styles
    img = _flatten(win.grab(), QColor(styles.resolved_tokens()["bg_start"])).toImage()
    path = OUT_DIR / f"growth_{name}.png"
    img.save(str(path))
    print(f"  [shot] {path.name}")


def _js(canvas, code, timeout_ms=1500):
    """runJavaScript 的同步壳 —— 页内状态(NODES.length/spawn-ring 数)的读取口"""
    box = {}
    loop = QEventLoop()

    def done(v):
        box["v"] = v
        loop.quit()

    if canvas._view is None or canvas._bridge._run_js is None:
        return None
    canvas._view.page().runJavaScript(code, 0, done)
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    return box.get("v")


def main():
    from src.models.config import ConfigManager
    from src.core import chat_manager
    from src.services import memory_service
    from src.services.storage_service import StorageService

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp(prefix="puresis_growth_"))
    print(f"沙箱: {tmp}")

    (tmp / "settings.json").write_text(json.dumps(
        {"chat": {"game_mode_enabled": False}, "ui": {"theme": "dark"}}),
        encoding="utf-8")
    main_window.ConfigManager = lambda *a, **k: ConfigManager(str(tmp / "settings.json"))
    chat_manager.StorageService = lambda *a, **k: StorageService(str(tmp / "chats.db"))
    mem = tmp / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    memory_service._memory_dir = lambda: mem
    shutil.copy2(ROOT / "data" / "chats.db", tmp / "chats.db")
    from src.gui import graph_canvas
    graph_canvas._default_db_path = lambda: tmp / "chats.db"
    for name in ("_auto_start_wechat", "_check_api_health",
                 "_update_realtime_info", "_db_health_check"):
        setattr(main_window.MainWindow, name, lambda self: None)
    main_window.MainWindow.init_tray = lambda self: setattr(self, "tray_icon", None)

    from src.gui.main_window import MainWindow
    win = MainWindow()
    for timer in win.findChildren(QTimer):
        if timer is not win._status_timer:
            timer.stop()
    pet = getattr(win, "pet_overlay", None)
    if pet is not None:
        pet.hide()
    win.resize(1200, 750)
    win.show()
    _pump(app, 200)
    win._update_persona_ui("银狼")
    win._graph_canvas.refresh()
    _pump(app, 900)

    before_py = len(win._graph_canvas._current_keys)
    before_js = _js(win._graph_canvas, "NODES.length")
    print(f"[前] python 键集 {before_py} / 页内 NODES {before_js}")
    check("基线: 真实库节点已加载", (before_js or 0) >= 30, f"NODES={before_js}")
    _shot(win, "0_before")

    # 往沙箱库插一条高显著度新记忆(带两个新实体 → 图上长出 1 记忆节点 + 2 实体节点)
    conn = sqlite3.connect(tmp / "chats.db")
    conn.execute(
        "INSERT INTO memories (persona_id, user_msg, ai_msg, keywords, topics, "
        "emotion, significance, timestamp, category, entity_tags, used_count) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("银狼",
         "银狼你说要不要周末一起打星穹铁道的新版本，大肥鱼也想来",
         "来啊，谁怕谁。不过丑话说前头，我可是要玩新池子的那种人。",
         "游戏,约定", "游戏", "开心", 0.92, "2026-11-01T14:00:00", "日常",
         json.dumps({"人名": ["大肥鱼"], "游戏": ["星穹铁道新版本"]}, ensure_ascii=False),
         0),
    )
    conn.commit()
    conn.close()
    print("[INSERT] 新记忆已入沙箱库(显著度 0.92, 实体: 大肥鱼/星穹铁道新版本)")

    win._graph_canvas.grow()          # 定调 2 的增量路径: 新节点带 fresh + 脉冲星
    _pump(app, 500)                   # 3.2s 脉冲星窗口内抓第一帧
    _shot(win, "1_pulse_ring")
    _pump(app, 1200)
    _shot(win, "2_after")

    after_py = len(win._graph_canvas._current_keys)
    after_js = _js(win._graph_canvas, "NODES.length")
    spawn = _js(win._graph_canvas, "document.querySelectorAll('.spawn-ring').length")
    fresh = _js(win._graph_canvas,
                "NODES.filter(function(n){return n.fresh;}).length")
    print(f"[后] python 键集 {after_py} / 页内 NODES {after_js} / "
          f"fresh 节点 {fresh} / 存活脉冲环 {spawn}")
    check("图长出来了(页内 NODES 增加 ≥2)", (after_js or 0) - (before_js or 0) >= 2,
          f"{before_js} → {after_js}")
    check("新记忆带 fresh 标记(呼吸环)", (fresh or 0) >= 1, f"fresh={fresh}")
    check("v2 脉冲星扩散环在场(3.2s 窗口内)", (spawn or 0) >= 1, f"spawn={spawn}")
    check("python 侧键集同步生长", after_py > before_py, f"{before_py} → {after_py}")

    fails = [n for n, ok, _ in RESULTS if not ok]
    print("\n════════ 总结 ════════")
    print(f"通过 {len(RESULTS) - len(fails)}/{len(RESULTS)}")
    if fails:
        print("失败项: " + "; ".join(fails))
    win.hide()
    _pump(app, 200)
    win.deleteLater()
    from PyQt6.QtCore import QEvent
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
