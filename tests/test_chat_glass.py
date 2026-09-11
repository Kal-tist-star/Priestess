"""聊天区渲染门禁(P3B)

与 test_smoke_glass.py 的分工: 那个测玻璃组件的通用契约, 这个专测聊天区
(气泡/时间戳/分隔线/加载更多)的**渲染结果**。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def chat(qapp, tmp_path, monkeypatch):
    """真实 ChatView(离屏) —— 只建聊天区, 不建整个主窗口

    ChatView 构造需要 chat_manager(取会话/人设), 这里给一个最小替身:
    气泡渲染只用到 current_session.persona_id 与 storage, 不需要真数据库。
    """
    import json
    from src.gui import styles
    from src.gui.chat_view import ChatView
    from src.core import chat_manager as _cm
    from src.models.config import ConfigManager as _Cfg
    from src.services.storage_service import StorageService as _SS

    (tmp_path / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    cfg = _Cfg(str(tmp_path / "settings.json"))
    manager = _cm.ChatManager.__new__(_cm.ChatManager)      # 不走 __init__(免连库)
    manager.api_client = None
    manager.persona_manager = None
    manager.config_manager = cfg
    manager.storage = _SS(str(tmp_path / "chats.db"))
    manager.current_session = None

    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    view = ChatView(manager, cfg)          # 签名是 (chat_manager, config_manager)
    view.resize(900, 600)
    yield view
    view.close()
    view.deleteLater()
    from PyQt5.QtCore import QEvent
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
    # 类级共享状态不挂在窗口上: 照 test_smoke_glass 的口径清掉, 否则 100ms 定时器
    # 会握着历史头像活过整个测试会话(实例表是强引用, __del__ 永不触发)
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


def test_streaming_block_is_gone(chat):
    """流式渲染整块已删除 —— 它是死代码(唯一入口零调用者)

    `display_stream_end` 被 main_window 两处错误路径调用, 但它首行就
    `if not self._stream_bubble: return`, 而 `_stream_bubble` 只在
    `display_stream_start` 里设置(零调用者) → 必然早退。删掉整块后,
    那两处调用也必须一并删掉, 否则 AttributeError。
    """
    from src.gui.chat_view import ChatView
    for name in ("display_stream_start", "display_stream_chunk",
                 "_flush_stream_chunk", "display_stream_end"):
        assert not hasattr(ChatView, name), f"{name} 还在(应为死代码已删)"

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "src", "gui", "main_window.py"),
               encoding="utf-8").read()
    assert "display_stream" not in src, "main_window 还在调已删除的方法"


def test_at_top_renders_stickers(chat, tmp_path, monkeypatch):
    """顶部插入的历史消息必须渲染贴纸 —— 原来解析了 sticker_paths 却从不使用

    `_add_message_at_top` 调了 parse_stickers 拿到路径, 但下面没有任何渲染
    代码 → 向上滚动加载的历史消息贴纸全部丢失。
    """
    from PyQt5.QtGui import QColor, QPixmap
    from PyQt5.QtWidgets import QLabel
    from src.services import sticker_service

    # 造一张真贴纸, 并让 parse_stickers 返回它
    sticker = tmp_path / "sticker.png"
    px = QPixmap(32, 32)
    px.fill(QColor(255, 0, 255))          # fill() 不收 int, 必须给 QColor
    assert px.save(str(sticker))

    # ⚠️ 必须 patch **源模块**: chat_view 里是函数内 `from ..services.sticker_service
    # import parse_stickers`(局部 import), 模块上根本没有这个名字 ——
    # patch `chat_view.parse_stickers` 会 AttributeError。
    monkeypatch.setattr(sticker_service, "parse_stickers",
                        lambda text, persona: (text, [str(sticker)]))

    chat._add_message_at_top("assistant", "[贴纸]", "银狼")
    chat.grab()

    with_pixmap = [w for w in chat.findChildren(QLabel)
                   if w.pixmap() is not None and not w.pixmap().isNull()]
    assert with_pixmap, "顶部插入的消息没有渲染贴纸(parse_stickers 的返回值被丢弃)"
