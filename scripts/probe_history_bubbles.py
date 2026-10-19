"""回放真库会话(拷贝!)逐条量气泡: 有没有被**纵向/横向**裁掉的字。

只读 `data/chats.db` 的一份临时拷贝 —— 绝不碰真库。
用法: python scripts/probe_history_bubbles.py [session_id]
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, ROOT)

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel

TARGET = sys.argv[1] if len(sys.argv) > 1 else "d199160d-36c5-4b2a-bb56-a139f88a28ac"  # 银狼 675 条

tmp = tempfile.mkdtemp(prefix="puresis_probe_")
db = os.path.join(tmp, "chats.db")
shutil.copy(os.path.join(ROOT, "data", "chats.db"), db)

import json  # noqa: E402

from src.core import chat_manager as _cm  # noqa: E402
from src.gui import styles  # noqa: E402
from src.gui.chat_view import ChatView  # noqa: E402
from src.gui.glass_decor import apply_glass  # noqa: E402
from src.models.config import ConfigManager as _Cfg  # noqa: E402
from src.services.storage_service import StorageService as _SS  # noqa: E402

app = QApplication(sys.argv)

cfg_path = os.path.join(tmp, "settings.json")
open(cfg_path, "w", encoding="utf-8").write(json.dumps({"chat": {"game_mode_enabled": False}}))
cfg = _Cfg(cfg_path)
manager = _cm.ChatManager.__new__(_cm.ChatManager)
manager.api_client = None
manager.persona_manager = None
manager.config_manager = cfg
manager.storage = _SS(db)
manager.current_session = manager.storage.load_session(TARGET)
manager.start_screen_monitoring = lambda: None
manager.stop_screen_monitoring = lambda: None
print("会话:", TARGET, "消息数 =", len(manager.current_session.messages))

styles.set_persona_accent(manager.current_session.persona_id)
styles.set_theme_mode("dark")
view = ChatView(manager, cfg)
view.resize(1200, 750)
view.show()
app.processEvents()
view.refresh_theme()          # 主窗口在真机上就是在这一步把契约下发给聊天区
app.processEvents()

# 全部渲染(绕过"只画 30 条"的懒加载, 一次量到底)
for msg in manager.current_session.messages:
    if msg.role in ("user", "assistant"):
        view._add_message(msg.role, msg.content, manager.current_session.persona_id,
                          getattr(msg, "timestamp", None))
app.processEvents()
view.grab()
app.processEvents()

bad = []
labels = [w for w in view.findChildren(QLabel) if w.objectName() == "GlassUserBubble"]
print("用户气泡数 =", len(labels))
for lab in labels:
    text = lab._msg_content
    fm = lab.fontMetrics()
    avail_w = lab.contentsRect().width()
    avail_h = lab.contentsRect().height()
    # 关掉 wordWrap 时是**裁切**(不是省略号): 需要宽 = 整串的 advance;
    # 开了 wordWrap 时按换行后的实际需要高算(用 fm.height() 会把换行档误判成裁切)。
    if lab.wordWrap():
        need_w = min(fm.horizontalAdvance(text), avail_w)
        need_h = fm.boundingRect(0, 0, max(avail_w, 1), 10000, Qt.TextFlag.TextWordWrap, text).height()
    else:
        need_w, need_h = fm.horizontalAdvance(text), fm.height()
    if avail_w < need_w - 0.5 or avail_h < need_h - 0.5:
        bad.append((text[:28], lab.width(), lab.height(), avail_w, avail_h, need_w, need_h))

print(f"被裁的用户气泡(按度量): {len(bad)} / {len(labels)}")
for t, w, h, aw, ah, nw, nh in bad[:12]:
    print(f"  {t!r}\n     控件 {w}x{h} 可用 {aw}x{ah} 需要 {nw}x{nh}")


# ── 像素级判据: 直接看"内容区最右一列有没有墨" ──────────────────────────
# 度量能对上的前提是"量的字体 == 画的字体"; 这条绕开这个前提 —— 真被横向裁掉时,
# 字迹会一直顶到内容区右边界(那一列有墨)。
def ink_cols(lab):
    img = lab.grab().toImage()
    wc = (lab.width() - img.width()) // 2          # grab() 不含窗口边框偏移时算 0
    out = []
    for x in range(img.width()):
        n = 0
        for y in range(img.height()):
            p = img.pixel(x, y)
            if 0.3 * ((p >> 16) & 255) + 0.6 * ((p >> 8) & 255) + 0.1 * (p & 255) > 180:
                n += 1
        if n:
            out.append(x)
    return (min(out), max(out)) if out else None


clip = []
for lab in labels:
    span = ink_cols(lab)
    if span is None:
        continue
    left_pad = (lab.width() - lab.contentsRect().width()) // 2
    # 内容区右边界(= 控件宽 - padding)那一列若有墨 → 右侧被切
    right_edge = lab.width() - left_pad
    if span[1] >= right_edge - 1:
        clip.append((lab._msg_content[:26], lab.width(), left_pad, span))
print(f"像素级: 字迹顶到内容区右界的用户气泡 = {len(clip)} / {len(labels)}")
for t, w, lp, span in clip[:8]:
    print(f"  {t!r}: 控件宽 {w} padding {lp} 字迹 {span}")
print("样例度量(最后一个):", labels[-1].width(), labels[-1].height(),
      labels[-1].contentsRect().width(), labels[-1].contentsRect().height(),
      labels[-1].fontMetrics().horizontalAdvance(labels[-1]._msg_content),
      labels[-1].fontMetrics().height())
