import asyncio
from types import SimpleNamespace

from src.core.chat_manager import ChatManager
from src.models.chat_message import ChatSession


def test_build_session():
    cm = ChatManager.__new__(ChatManager)
    s = cm._build_session("银狼", "测试会话")
    assert s.persona_id == "银狼"
    assert s.title == "测试会话"
    assert s.id  # uuid 非空


def test_get_ai_response_returns_none_without_session():
    cm = ChatManager.__new__(ChatManager)
    cm.current_session = None
    assert asyncio.run(cm.get_ai_response()) is None


def test_add_user_message():
    cm = ChatManager.__new__(ChatManager)
    cm.current_session = ChatSession(id="test-1", title="测试", persona_id="银狼")
    cm.is_game_mode = False
    cm.storage = SimpleNamespace(
        add_message=lambda *a, **k: True,
        save_session=lambda *a, **k: True,
    )

    msg = cm.add_user_message("你好")
    assert msg is not None
    assert msg.role == "user"
    assert msg.content == "你好"
    assert len(cm.current_session.messages) == 1
    assert cm.current_session.messages[0].content == "你好"


def test_set_game_mode():
    cm = ChatManager.__new__(ChatManager)
    cm.is_game_mode = False
    cm.set_game_mode(True)
    assert cm.is_game_mode is True
    cm.set_game_mode(False)
    assert cm.is_game_mode is False
