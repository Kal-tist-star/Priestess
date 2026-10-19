"""在 125% 缩放下渲染一颗用户气泡, 存成 PNG —— 与用户截图逐像素对照。

用法: QT_SCALE_FACTOR=1.25 python scripts/probe_bubble_render_125.py
（本机 Qt 的 logicalDotsPerInch=120, 真机就是 1.25 倍; 用户截图也是这个缩放。）
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt6.QtWidgets import QApplication, QLabel

from src.core import chat_manager as _cm
from src.gui import styles
from src.gui.chat_view import ChatView
from src.models.config import ConfigManager as _Cfg
from src.services.storage_service import StorageService as _SS

TEXT = sys.argv[1] if len(sys.argv) > 1 else "你好"
OUT = os.path.join(os.environ["TEMP"], "vision_probe", "ref_bubble_125.png")

app = QApplication(sys.argv)
tmp = tempfile.mkdtemp(prefix="puresis_ref_")
open(os.path.join(tmp, "settings.json"), "w", encoding="utf-8").write(
    json.dumps({"chat": {"game_mode_enabled": False}}))
cfg = _Cfg(os.path.join(tmp, "settings.json"))
m = _cm.ChatManager.__new__(_cm.ChatManager)
m.api_client = None
m.persona_manager = None
m.config_manager = cfg
m.storage = _SS(os.path.join(tmp, "chats.db"))
m.current_session = None
m.start_screen_monitoring = lambda: None
m.stop_screen_monitoring = lambda: None
styles.set_persona_accent("silver_wolf")
styles.set_theme_mode("dark")

view = ChatView(m, cfg)
view.resize(1200, 750)
view.show()
app.processEvents()
view.refresh_theme()
app.processEvents()
view._add_message("user", TEXT, "银狼")
app.processEvents()
view.grab()
app.processEvents()

lab = [w for w in view.findChildren(QLabel) if w.objectName() == "GlassUserBubble"][-1]
print(f"控件 {lab.width()}x{lab.height()} (逻辑)  内容区 {lab.contentsRect().width()}")
print(f"字体 {lab.font().family()} pixelSize={lab.font().pixelSize()} "
      f"devicePixelRatio={lab.devicePixelRatioF()}")
fm = lab.fontMetrics()
print(f"advance={fm.horizontalAdvance(TEXT)}  bounding={fm.boundingRect(TEXT).width()}")

pm = lab.grab()
print("grab 像素尺寸 =", pm.width(), "x", pm.height(), " dpr =", pm.devicePixelRatio())
pm.save(OUT)
print("已存", OUT)
