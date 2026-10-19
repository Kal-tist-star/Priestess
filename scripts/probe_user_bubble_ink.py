"""用户气泡的"横向裁切"现场探针: 直接量**画出来的墨迹** vs 内容区。

用法: python scripts/probe_user_bubble_ink.py
判据: 墨迹右端顶到内容区右边界(控件宽 - padding) ⇒ 右侧被切。
（内容区右边界之外还有 padding 的留白, 正常情况墨迹到不了那儿。）
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel

from src.core import chat_manager as _cm
from src.gui import styles
from src.gui.chat_view import ChatView
from src.models.config import ConfigManager as _Cfg
from src.services.storage_service import StorageService as _SS

CASES = [
    "你好",
    "👌🏻",                       # 库里唯一一条带 emoji 的用户消息(数据里真实存在)
    "在上体育课呢，现在摸个鱼，思考一下怎么解决这个AI的问题",
    "test 123 abc",
    "今晚还打吗 我这边刚上号 你要是也想上就说一声 我们一起排 顺便把昨天那局复盘一下",
]

app = QApplication(sys.argv)
tmp = tempfile.mkdtemp(prefix="puresis_ink_")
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

bad = 0
for text in CASES:
    view._add_message("user", text, "银狼")
    app.processEvents()
    view.grab()
    app.processEvents()
    lab = [w for w in view.findChildren(QLabel) if w.objectName() == "GlassUserBubble"][-1]
    img = lab.grab().toImage()
    pad = (lab.width() - lab.contentsRect().width()) // 2
    right_edge = lab.width() - pad          # 内容区右边界(列号上界)
    cols = []
    for x in range(img.width()):
        n = 0
        for y in range(img.height()):
            p = img.pixel(x, y)
            if 0.3 * ((p >> 16) & 255) + 0.6 * ((p >> 8) & 255) + 0.1 * (p & 255) > 170:
                n += 1
        if n:
            cols.append(x)
    span = (min(cols), max(cols)) if cols else None
    fm = lab.fontMetrics()
    adv = fm.horizontalAdvance(text)
    hit = span is not None and span[1] >= right_edge
    bad += hit
    print(f"{text[:22]!r:26} 控件 {lab.width():3}x{lab.height():2} padding {pad:2} "
          f"内容区 {lab.contentsRect().width():3} advance {adv:3} 墨迹 {span} "
          f"{'❌ 顶到右界(可能被切)' if hit else 'OK'}")
print("顶到右界的气泡数 =", bad, "/", len(CASES))
