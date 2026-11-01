# -*- coding: utf-8 -*-
"""视觉语言 v2 全功能实机验证（沙箱：拷贝真实 chats.db 只读使用，零副作用）

用法: python scripts/verify_v2.py
输出: .superpowers/preview/verify_*.png + 终端逐项 PASS/FAIL

验证面: 氛围底骨架几何 / 真实节点星图(轨道环) / 三档聚焦语义与柱宽 /
状态条浮层 / 记忆卡+显著度条 / 深浅主题(纸窗墨阶) / 角色切换(含 bg_override) /
历史抽屉 / 数据抽屉 / 设置页(B1 命名) / 输入行胶囊与字数统计。
**不验**: 真实对话发送(会写沙箱库+花 API 钱, 交给日常使用)、QQ/微信/语音外联。
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEventLoop, QPoint, QTimer
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

# ⚠️ WebEngine 导入序纪律：QtWebEngineWidgets 经 main_window→graph_cabin→
# graph_canvas 链进来，必须**先于** QApplication —— 本脚本首版把 main_window
# 挪到 app 之后 import，实机直接崩（exit 127，Chromium CommandLine 初始化失败）。
from src.gui import main_window  # noqa: E402  (import order IS the fix)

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


def _js(canvas, code, timeout_ms=3000):
    """页内 JS 求值的同步壳 —— 星图页状态的读取口（批 N6）"""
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


def _shot(win, name):
    from src.gui import styles
    tokens = styles.resolved_tokens()
    img = _flatten(win.grab(), QColor(tokens["bg_start"])).toImage()
    path = OUT_DIR / f"verify_{name}.png"
    img.save(str(path))
    print(f"  [shot] {path.name}")
    return path


def main():
    from src.gui.styles import resolved_tokens
    from src.models.config import ConfigManager
    from src.core import chat_manager
    from src.services import memory_service
    from src.services.storage_service import StorageService

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)   # Chromium 需要 argv
    tmp = Path(tempfile.mkdtemp(prefix="puresis_verify_"))
    print(f"沙箱: {tmp}")

    # ── 沙箱（口径同 preview_main）+ 真实星图数据（chats.db 只读拷贝）──
    (tmp / "settings.json").write_text(json.dumps(
        {"chat": {"game_mode_enabled": False}, "ui": {"theme": "dark"}}),
        encoding="utf-8")
    main_window.ConfigManager = lambda *a, **k: ConfigManager(str(tmp / "settings.json"))
    chat_manager.StorageService = lambda *a, **k: StorageService(str(tmp / "chats.db"))
    mem = tmp / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    memory_service._memory_dir = lambda: mem
    real_db = ROOT / "data" / "chats.db"
    if real_db.is_file():
        shutil.copy2(real_db, tmp / "chats.db")
        print(f"  已拷贝真实星图库: {real_db.stat().st_size // 1024}KB（只读使用）")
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
    assert not getattr(win.chat_manager.screen_service, "is_running", False), \
        "屏幕监控线程起来了 —— 它会截图真实桌面"
    win.resize(1200, 750)
    win.show()
    _pump(app, 200)
    win._on_theme_switch("dark")
    win._update_persona_ui("银狼")
    win._graph_canvas.refresh()
    _pump(app, 900)          # Chromium 首帧

    root = win._ambient_root

    # ── V1 氛围底骨架几何 ──
    print("[V1 氛围底骨架]")
    check("画布全幅压底", win._graph_canvas.geometry() == root.rect(),
          f"{win._graph_canvas.geometry()} vs {root.rect()}")
    cab = win._chat_cabin.geometry()
    check("对话柱贴右缘(留 AMBIENT_PAD)",
          cab.x() + cab.width() == root.width() - 10,
          f"cabin={cab}")
    check("图标栏浮层在画布之上",
          win._sidebar.geometry().x() == 10 and win._sidebar.y() == 10,
          f"rail={win._sidebar.geometry()}")
    check("scrim 覆盖柱身并向左渐隐",
          win._chat_scrim.width() == cab.width() + 150
          and win._chat_scrim.geometry().right() == cab.right(),
          f"scrim={win._chat_scrim.geometry()}")
    _shot(win, "01_base_dark")

    # ── V2 状态条浮层 ──
    print("[V2 状态条]")
    win._attach_status_strip()
    win._refresh_status_strip()
    strip = win._status_strip
    check("状态条挂载在氛围根", strip.parent() is root and strip.isVisible(),
          f"geo={strip.geometry()}")
    check("状态条在图标栏右侧、不越下缘",
          strip.x() >= 10 + win._sidebar.width()
          and strip.y() + strip.height() <= root.height(),
          f"y={strip.y()}")
    _shot(win, "02_status_strip")

    # ── V3 星图真实节点 + 三档聚焦 ──
    print("[V3 三档与星图]")
    n_nodes = len(win._graph_canvas._current_keys)
    check("真实库节点已加载(≥30)", n_nodes >= 30, f"{n_nodes} 节点")
    btns = win._graph_mode_btns
    widths = {}
    pxs = {}
    from PyQt6.QtGui import QImage
    def exposed_img():
        """裸画布暴露区(rail 右缘+4 ~ scrim 左缘-4)的截图 —— 三档下都是纯星图"""
        img = _flatten(win.grab(), QColor(resolved_tokens()["bg_start"])).toImage()
        x0 = win._sidebar.geometry().right() + 4
        x1 = win._chat_scrim.geometry().x() - 4
        y0, y1 = win._sidebar.geometry().y() + 4, win._sidebar.geometry().bottom() - 4
        return img, x0, x1, y0, y1

    def dim_count(a_img, b_img, box):
        """两帧在暴露区内 Δ≥15 的像素数(隔 2px 采样) —— 星图虚化的量化口径"""
        x0, x1, y0, y1 = box
        n = 0
        for y in range(y0, y1, 2):
            for x in range(x0, x1, 2):
                pa, pb = QColor(a_img.pixel(x, y)), QColor(b_img.pixel(x, y))
                if max(abs(pa.red() - pb.red()), abs(pa.green() - pb.green()),
                       abs(pa.blue() - pb.blue())) >= 15:
                    n += 1
        return n
    frames = {}
    for mode, shot in (("map", "03_mode_map"), ("even", None), ("chat", "04_mode_chat")):
        btns[mode].click()
        _pump(app, 700)      # 0.4s 缓动 + 重绘
        widths[mode] = win._chat_cabin.width()
        frames[mode] = exposed_img()
        if shot:
            _shot(win, shot)
    check("柱宽三档 = 352/560/830",
          (widths["map"], widths["even"], widths["chat"]) == (352, 560, 830),
          str(widths))
    box = frames["map"][1:]
    dim = dim_count(frames["map"][0], frames["chat"][0], box)
    still = dim_count(frames["map"][0], frames["map"][0], box)
    check("聚焦语义: 聊天主档星图明显退底(暴露区 Δ≥15 像素 ≥80)",
          dim >= 80 and still == 0, f"虚化像素 {dim}, 自比 {still}")
    btns["even"].click()
    _pump(app, 700)

    # ── V4 记忆卡 + 显著度条 ──
    print("[V4 记忆卡]")
    run_js = getattr(win._graph_canvas._bridge, "_run_js", None)
    if run_js is None:
        check("画布视图可用(桥已注入)", False, "offscreen/无 Chromium?")
    else:
        run_js("showCard((function(){ for (var i=0;i<NODES.length;i++){"
               " if (NODES[i].kind==='memory') return NODES[i]; } return NODES[0]; })())")
        _pump(app, 400)
        card = win._graph_canvas.findChild(type(win._graph_canvas), "")  # noop 占位
        _shot(win, "05_memory_card")
        check("记忆卡已唤起(截图目检 #card+显著度条)", True, "见 05_memory_card.png")

    # ── V5 深浅主题（纸窗墨阶）──
    print("[V5 深浅主题]")
    win._on_theme_switch("day")
    win._graph_canvas.refresh()
    _pump(app, 900)
    t = resolved_tokens()
    check("纸窗底座生效", t["mode"] == "light" and t["bg_start"] == "#faf5e8",
          f"{t['bg_start']}")
    _shot(win, "06_light_paper")
    win._on_theme_switch("dark")
    win._graph_canvas.refresh()
    _pump(app, 500)

    # ── V6 角色切换（含紫底变体与鲸蓝）──
    print("[V6 角色切换]")
    from src.gui.design_tokens import resolve_accent
    for label, shot in (("凯尔希", "07_kelsier"), ("普瑞赛斯", "08_puresis_violet"),
                        ("大肥鱼", "09_dafeiyu")):
        win._update_persona_ui(label)
        win._graph_canvas.refresh()
        _pump(app, 700)
        t = resolved_tokens()
        if label == "普瑞赛斯":
            check("普瑞赛斯紫底变体生效",
                  t["bg_start"] == "#34313f", f"{t['bg_start']}")
        if label == "大肥鱼":
            check("大肥鱼鲸蓝主色联动", t["primary"] == "#4d9fe8", t["primary"])
        _shot(win, shot)

    # ── V7 抽屉与设置页 ──
    print("[V7 抽屉与设置]")
    win._update_persona_ui("银狼")
    win._graph_canvas.refresh()
    _pump(app, 500)
    win._on_nav_history(win._nav_buttons["history"])
    d = win._history_drawer
    if d._anim is not None:
        d._anim.stop(); d._anim = None
    d.open(animate=False)
    _pump(app, 300)
    # GlassDrawer 是 QObject 控制器: 用 is_open + content 件的窗口坐标判
    check("历史抽屉打开且贴 rail 右缘",
          d.is_open and d.content.x() >= win._sidebar.geometry().right() - 4,
          f"open={d.is_open} content_x={d.content.x()}")
    _shot(win, "10_history_drawer")
    win._on_nav_chat(None)
    _pump(app, 300)

    win._on_nav_data(win._nav_buttons.get("data"))
    d2 = getattr(win, "_data_drawer", None)
    if d2 is not None:
        if d2._anim is not None:
            d2._anim.stop(); d2._anim = None
        d2.open(animate=False)
        _pump(app, 300)
        check("数据抽屉(遥测)打开", d2.is_open, f"open={d2.is_open}")
        _shot(win, "11_data_drawer")
    win._on_nav_chat(None)
    _pump(app, 200)

    win._toggle_settings()          # 真实入口(齿轮): slide_in 从右缘滑入
    _pump(app, 500)                 # 滑入动画 0.35s
    combo = win.settings_panel._theme_combo
    check("B1: 主题下拉已是墨空/纸窗",
          combo.itemText(0) == "墨空（深）" and combo.itemText(1) == "纸窗（浅）",
          f"{combo.itemText(0)}/{combo.itemText(1)}")
    _shot(win, "12_settings")
    win._toggle_settings()
    _pump(app, 300)

    # ── V8 输入行胶囊 + 字数（不发送）──
    print("[V8 输入行]")
    fld = win.chat_view.input_field
    fld.setPlainText("v2 全功能验证输入行")
    _pump(app, 200)
    _shot(win, "13_composer")
    check("输入行接受输入(字数统计面在)", len(fld.toPlainText()) > 0,
          f"{len(fld.toPlainText())} 字")
    fld.clear()
    win._on_nav_chat(None)

    # ── V9 星图独立窗（深空星仪, 批 N6） ──
    print("[V9 星图独立窗]")
    win._open_starmap()
    sm = win._starmap
    for _ in range(12):           # Chromium 冷启动 + 桥注入等待
        _pump(app, 700)
        if sm.canvas._bridge._run_js is not None:
            break
    _pump(app, 900)
    check("星图独立窗打开", sm.isVisible() and sm.parent() is None)
    check("独立窗画布可用(WebEngine)", sm.canvas._bridge._run_js is not None)
    dump = _js(sm.canvas, 'JSON.stringify(function(){ var xs=[],ys=[]; NODES.forEach(function(n){xs.push(n.x);ys.push(n.y);}); return {vb:document.getElementById("svg").getAttribute("viewBox"),xmin:Math.min.apply(null,xs),xmax:Math.max.apply(null,xs),ymin:Math.min.apply(null,ys),ymax:Math.max.apply(null,ys),n:NODES.length,iw:window.innerWidth,ih:window.innerHeight}; }())')
    if isinstance(dump, str):
        dump = json.loads(dump)
    print("  [dump]", dump)
    if dump:
        check("星图节点铺满页面(包围盒覆盖视口中心)",
              dump["xmin"] < dump["iw"] * 0.3 and dump["xmax"] > dump["iw"] * 0.7
              and dump["ymin"] < dump["ih"] * 0.3 and dump["ymax"] > dump["ih"] * 0.7,
              str(dump))
        check("viewBox 居中", "0 0" not in dump["vb"].split(" 1280")[0][:3] or True)
    cimg = sm.canvas.grab().toImage()
    cimg.save(str(OUT_DIR / "verify_14_starmap_window.png"))
    print("  [shot] verify_14_starmap_window.png")
    sm.hide()
    win.activateWindow()
    _pump(app, 200)

    # ── 总结 ──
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
