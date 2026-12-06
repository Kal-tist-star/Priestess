"""气泡"吞字"现场探针 —— 逐行打印真值, 末行被裁就退出码 1

用法: python scripts/probe_bubble_clip.py
（离屏不需要; 这是给**真机/手工排查**用的, 门禁在 tests/test_chat_glass.py 的
  test_ai_bubble_tail_is_not_clipped / test_ai_bubble_wrapped_lines_are_all_visible）

判据只有两条, 与门禁同口径:
  ① 文档排出来的高度 ≤ 视口高度   (末行没被裁)
  ② 视口高度 ≤ 文档高度 + 2px     (高度贴着内容, 不是 QTextEdit 的默认 sizeHint)

前三个 AI 用例**原样取自 data/chats.db** 的 67535/67534/67533 三行 —— 用户截图里
它们分别显示成"（盯着屏幕发"/"？忙去"/"…刷屏"。

装配(与 scripts/probe_history_bubbles.py / tests/test_chat_glass.py 的 chat
fixture 同款): ChatView 构造后渲染第一条消息就会走 _view_scope() 读
chat_manager.current_session, 所以 manager 必须是 __new__ 出来、属性齐备的
真 ChatManager(见 chat_history.py:18-20), 而不能传 None。探针自己构造
AI_CASES/USER_CASES, 不需要真会话 —— current_session 给个空 session 即可,
storage 落在临时库, 绝不读写 data/chats.db。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, ROOT)

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QTextBrowser, QLabel

import re

from src.core import chat_manager as _cm
from src.gui import styles
from src.gui.chat_view import ChatView
from src.gui.glass_decor import apply_glass
from src.models.config import ConfigManager as _Cfg
from src.services.storage_service import StorageService as _SS

AI_CASES = [
    "（盯着屏幕发呆）",
    "？忙去了？",
    "嗯 你好 你是复读机卡带了吗 半夜搁这儿刷屏呢",
    "哟 又上线了？这个点还不睡 又熬夜呢？我刚打完一把 你呢 "
    "别告诉我你又是打了一宿然后现在才想起来找我说话",
]
USER_CASES = ["你好", "今天真的是累死了 一整天都在改这个破气泡的渲染逻辑 改了八百遍还是差那么一点点"]


def line_count(bubble):
    blk = bubble.document().begin()
    n = 0
    while blk.isValid():
        n += blk.layout().lineCount()
        blk = blk.next()
    return n


def check_ai(b):
    doc_h = b.document().size().height()
    vp_h = b.viewport().height()
    ok = (vp_h >= doc_h - 0.5) and (vp_h <= doc_h + 2)
    print(f"  AI   {b.width():>4}x{b.height():<4} 视口={b.viewport().width()}x{vp_h:<4} "
          f"文档高={doc_h:6.1f} 行数={line_count(b)} {'OK' if ok else '❌ 末行被裁/高度不贴内容'}")
    return ok


def check_user(lab, text, sheet):
    fm = lab.fontMetrics()
    avail = lab.width() - 24                      # 契约 padding 12+12(横向)
    need_w = fm.horizontalAdvance(text)
    wrap_w = max(avail, 1)
    need_h = fm.boundingRect(0, 0, wrap_w, 10000, Qt.TextFlag.TextWordWrap, text).height()
    # 纵向 padding 从契约读, 不硬写(v2=12px→20, v3=9px→18; 硬写会随契约版本假报红)
    m = re.search(r"#GlassUserBubble\s*\{[^}]*padding:\s*(\d+)px", sheet, re.S)
    vpad = int(m.group(1)) if m else 10
    ok = avail >= min(need_w, wrap_w) and lab.height() - 2 * vpad >= need_h
    print(f"  USER {lab.width():>4}x{lab.height():<4} 文本需要 {need_w}x{need_h} "
          f"(可用宽 {avail} vpad={vpad}) {'OK' if ok else '❌ 被裁'}")
    return ok


def main():
    app = QApplication(sys.argv)

    # 装配最小 manager —— 与 probe_history_bubbles.py:38-50 / test_chat_glass.py chat
    # fixture 同款。ChatView 构造后渲染第一条消息就走 _view_scope() 读
    # chat_manager.current_session(chat_history.py:18-20), 必须给真对象。
    tmp = tempfile.mkdtemp(prefix="puresis_probe_clip_")
    cfg_path = os.path.join(tmp, "settings.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"chat": {"game_mode_enabled": False}}))
    cfg = _Cfg(cfg_path)
    manager = _cm.ChatManager.__new__(_cm.ChatManager)
    manager.api_client = None
    manager.persona_manager = None
    manager.config_manager = cfg
    manager.storage = _SS(os.path.join(tmp, "chats.db"))
    manager.current_session = None
    manager.start_screen_monitoring = lambda: None
    manager.stop_screen_monitoring = lambda: None

    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    view = ChatView(manager, cfg)
    view.resize(1200, 750)          # 与默认窗口同宽
    apply_glass(view)
    view.show()
    app.processEvents()
    view.refresh_theme()
    app.processEvents()

    ok = True
    print("── AI 气泡 ──")
    for text in AI_CASES:
        view._add_message("assistant", text, persona_name="银狼")
        app.processEvents()
        ok &= check_ai(view.findChildren(QTextBrowser)[-1])

    print("── 用户气泡 ──")
    sheet = view.msg_container.styleSheet() or view.styleSheet()
    for text in USER_CASES:
        view._add_message("user", text, persona_name="银狼")
        app.processEvents()
        view.grab()                               # 触发布局稳定(与门禁 chat.grab() 同口径)
        app.processEvents()
        lab = [w for w in view.findChildren(QLabel) if w.objectName() == "GlassUserBubble"][-1]
        ok &= check_user(lab, text, sheet)

    print("消息列宽 =", view.msg_container.width(), "px / 聊天区",
          view.scroll.viewport().width(), "px")
    print("结论:", "全部无裁切" if ok else "仍有裁切 ❌")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
