"""门禁: scripts/probe_bubble_clip.py 的装配方式与判据回归

覆盖路径:
  1. 用真 manager(ChatManager.__new__ + 临时库)构造 ChatView 并渲染 assistant 消息,
     不抛异常 —— 防止 ChatView(None, None) 那种坏装配悄悄回来。
  2. 探针的两条判据在正常气泡上成立:
     AI 气泡: 视口高 ≥ 文档高 - 0.5  且  视口高 ≤ 文档高 + 2
     用户气泡: 可用宽 ≥ min(文本宽, 可用宽)  且  内容区高 ≥ 文本需要高
  3. 变异自检: 临时把 manager 换回 None, 确认上面的断言真的变红;
     还原后绿 —— 证明门禁有效。

夹具风格对齐 tests/test_chat_glass.py(离屏 QApplication, ChatManager.__new__,
临时 StorageService, start/stop_screen_monitoring no-op)。
"""
import json
import os
import re
import sys
import tempfile

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QTextBrowser

# ── 夹具 ────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def chat_view(qapp, tmp_path):
    """最小 ChatView(离屏) —— 与 test_chat_glass.py chat fixture 同款装配"""
    from src.core import chat_manager as _cm
    from src.gui import styles
    from src.gui.chat_view import ChatView
    from src.gui.glass_decor import apply_glass
    from src.models.config import ConfigManager as _Cfg
    from src.services.storage_service import StorageService as _SS

    (tmp_path / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    cfg = _Cfg(str(tmp_path / "settings.json"))
    manager = _cm.ChatManager.__new__(_cm.ChatManager)
    manager.api_client = None
    manager.persona_manager = None
    manager.config_manager = cfg
    manager.storage = _SS(str(tmp_path / "chats.db"))
    manager.current_session = None
    manager.start_screen_monitoring = lambda: None
    manager.stop_screen_monitoring = lambda: None

    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    view = ChatView(manager, cfg)
    view.resize(1200, 750)
    apply_glass(view)
    view.show()
    qapp.processEvents()
    view.refresh_theme()
    qapp.processEvents()

    yield view

    view.close()
    view.deleteLater()
    from PyQt6.QtCore import QEvent
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


# ── 辅助 ─────────────────────────────────────────────────────────────────────

def _check_ai(b):
    """探针 check_ai 的同款判据: 两条都成立才返回 True"""
    doc_h = b.document().size().height()
    vp_h = b.viewport().height()
    return (vp_h >= doc_h - 0.5) and (vp_h <= doc_h + 2)


def _check_user(lab, text, sheet):
    """探针 check_user 的同款判据(从契约读 vpad, 不硬写)"""
    fm = lab.fontMetrics()
    avail = lab.width() - 24
    need_w = fm.horizontalAdvance(text)
    wrap_w = max(avail, 1)
    need_h = fm.boundingRect(
        0, 0, wrap_w, 10000, Qt.TextFlag.TextWordWrap, text).height()
    m = re.search(r"#GlassUserBubble\s*\{[^}]*padding:\s*(\d+)px", sheet, re.S)
    vpad = int(m.group(1)) if m else 10
    return avail >= min(need_w, wrap_w) and lab.height() - 2 * vpad >= need_h


# ── 测试 1: 装配不抛异常 ─────────────────────────────────────────────────────

def test_chatview_with_real_manager_renders_without_exception(chat_view, qapp):
    """用真 manager 构造 ChatView 并渲染一条 assistant 消息, 不抛异常

    这条防止 ChatView(None, None) 悄悄回来 —— 那会让
    _view_scope()(chat_history.py:18-20)在渲染第一条消息时立即
    AttributeError: 'NoneType' object has no attribute 'current_session'。
    """
    chat_view._add_message("assistant", "（盯着屏幕发呆）", persona_name="银狼")
    qapp.processEvents()
    bubbles = chat_view.findChildren(QTextBrowser)
    assert bubbles, "渲染后应至少存在一个 QTextBrowser AI 气泡"


# ── 测试 2: AI 气泡两条判据 ───────────────────────────────────────────────────

AI_CASES = [
    "（盯着屏幕发呆）",
    "？忙去了？",
    "嗯 你好 你是复读机卡带了吗 半夜搁这儿刷屏呢",
    "哟 又上线了？这个点还不睡 又熬夜呢？我刚打完一把 你呢 "
    "别告诉我你又是打了一宿然后现在才想起来找我说话",
]


def test_ai_bubble_clip_criteria(chat_view, qapp):
    """探针判据①②在正常 AI 气泡上成立: 视口高 ≥ 文档高-0.5 且 ≤ 文档高+2"""
    chat_view.clear_messages()
    qapp.processEvents()
    for text in AI_CASES:
        chat_view._add_message("assistant", text, persona_name="银狼")
        qapp.processEvents()
        b = chat_view.findChildren(QTextBrowser)[-1]
        doc_h = b.document().size().height()
        vp_h = b.viewport().height()
        assert vp_h >= doc_h - 0.5, (
            f"AI 气泡末行被裁: 视口高 {vp_h} < 文档高 {doc_h:.1f} - 0.5  ({text[:20]!r})")
        assert vp_h <= doc_h + 2, (
            f"AI 气泡高度不贴内容: 视口高 {vp_h} > 文档高 {doc_h:.1f} + 2  ({text[:20]!r})")


# ── 测试 3: 用户气泡判据 ──────────────────────────────────────────────────────

USER_CASES = [
    "你好",
    "今天真的是累死了 一整天都在改这个破气泡的渲染逻辑 改了八百遍还是差那么一点点",
]


def test_user_bubble_clip_criteria(chat_view, qapp):
    """探针用户判据在正常气泡上成立: 可用宽/高够放文本"""
    chat_view.clear_messages()
    qapp.processEvents()
    sheet = chat_view.msg_container.styleSheet() or chat_view.styleSheet()
    for text in USER_CASES:
        chat_view._add_message("user", text, persona_name="银狼")
        qapp.processEvents()
        chat_view.grab()
        qapp.processEvents()
        lab = [w for w in chat_view.findChildren(QLabel)
               if w.objectName() == "GlassUserBubble"][-1]
        fm = lab.fontMetrics()
        avail = lab.width() - 24
        need_w = fm.horizontalAdvance(text)
        wrap_w = max(avail, 1)
        need_h = fm.boundingRect(
            0, 0, wrap_w, 10000, Qt.TextFlag.TextWordWrap, text).height()
        m = re.search(
            r"#GlassUserBubble\s*\{[^}]*padding:\s*(\d+)px", sheet, re.S)
        vpad = int(m.group(1)) if m else 10
        assert avail >= min(need_w, wrap_w), (
            f"用户气泡宽度不足: 可用 {avail}px < 文本需要 {need_w}px ({text[:20]!r})")
        assert lab.height() - 2 * vpad >= need_h, (
            f"用户气泡高度不足: 内容区 {lab.height() - 2*vpad}px < 文本需要 {need_h}px ({text[:20]!r})")


# ── 测试 4: 变异自检 ──────────────────────────────────────────────────────────

def test_mutation_none_manager_breaks_rendering(qapp, tmp_path):
    """变异自检: manager=None 时渲染第一条消息必须抛 AttributeError

    这条确认门禁有效 —— 如果 None 不抛，说明没测到点子上。
    修复: 把 manager 换回真对象后，渲染不再抛异常。
    """
    from src.gui.chat_view import ChatView
    from src.gui.glass_decor import apply_glass

    # ── 变异: 传 None, 期望抛 ────────────────────────────────────────────────
    bad_view = ChatView(None, None)
    bad_view.resize(1200, 750)
    apply_glass(bad_view)
    bad_view.show()
    qapp.processEvents()

    with pytest.raises((AttributeError, TypeError)):
        bad_view._add_message("assistant", "（盯着屏幕发呆）", persona_name="银狼")
        qapp.processEvents()

    bad_view.close()
    bad_view.deleteLater()
    qapp.processEvents()

    # ── 还原: 真 manager, 不抛 ───────────────────────────────────────────────
    import json
    from src.core import chat_manager as _cm
    from src.gui import styles
    from src.models.config import ConfigManager as _Cfg
    from src.services.storage_service import StorageService as _SS

    (tmp_path / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    cfg = _Cfg(str(tmp_path / "settings.json"))
    manager = _cm.ChatManager.__new__(_cm.ChatManager)
    manager.api_client = None
    manager.persona_manager = None
    manager.config_manager = cfg
    manager.storage = _SS(str(tmp_path / "chats.db"))
    manager.current_session = None
    manager.start_screen_monitoring = lambda: None
    manager.stop_screen_monitoring = lambda: None

    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    good_view = ChatView(manager, cfg)
    good_view.resize(1200, 750)
    apply_glass(good_view)
    good_view.show()
    qapp.processEvents()
    good_view.refresh_theme()
    qapp.processEvents()

    # 不抛
    good_view._add_message("assistant", "（盯着屏幕发呆）", persona_name="银狼")
    qapp.processEvents()

    good_view.close()
    good_view.deleteLater()
    from PyQt6.QtCore import QEvent
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None
