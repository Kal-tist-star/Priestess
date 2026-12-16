from datetime import datetime

from test_chat_history import chat, qapp, _seed, _contents
from src.models.chat_message import ChatMessage, ChatSession
from src.services.storage_service import StorageService


def test_same_timestamp_same_content_rendered_once(chat):
    _seed(chat, 3, session_id="s")
    cm = chat.chat_manager
    other = StorageService(str(cm.storage.db_path))
    ts = datetime(2026, 2, 1)
    for _ in range(3):
        assert other.add_message("s", ChatMessage("assistant", "同内容", ts))
    chat.sync_if_needed()
    shown = _contents(chat)
    assert shown.count("同内容") == 3
    chat.sync_if_needed()
    assert _contents(chat).count("同内容") == 3


def test_external_update_delete_and_reconnect(chat):
    _seed(chat, 3, session_id="s")
    cm = chat.chat_manager
    db_path = str(cm.storage.db_path)
    other = StorageService(db_path)
    assert other.update_last_ai_message("s", "改后")
    chat.sync_if_needed()
    assert "改后" in _contents(chat)
    assert len(_contents(chat)) == 3
    ts = datetime(2026, 2, 1)
    assert other.add_message("s", ChatMessage("assistant", "待删除", ts))
    chat.sync_if_needed()
    assert "待删除" in _contents(chat)
    with other._get_connection() as conn:
        conn.execute("DELETE FROM messages WHERE session_id=? AND content=?", ("s", "待删除"))
        conn.commit()
    chat.sync_if_needed()
    assert "待删除" not in _contents(chat)
    cm.storage = StorageService(db_path)
    chat.sync_if_needed()
    shown = _contents(chat)
    assert "改后" in shown
    assert "待删除" not in shown


def test_switch_session_does_not_cross_talk(chat):
    _seed(chat, 3, session_id="s")
    cm = chat.chat_manager
    other = StorageService(str(cm.storage.db_path))
    ts = datetime(2026, 2, 1)
    assert other.add_message("s", ChatMessage("assistant", "s专属", ts))
    assert other.save_session(ChatSession("s2", "第二会话", "银狼"))
    assert other.add_message("s2", ChatMessage("assistant", "s2专属", ts))
    chat.sync_if_needed()
    assert "s专属" in _contents(chat)
    assert "s2专属" not in _contents(chat)
    _seed(chat, 3, session_id="s2")
    chat.sync_if_needed()
    shown = _contents(chat)
    assert "s2专属" in shown
    assert "s专属" not in shown
    assert other.add_message("s", ChatMessage("assistant", "s新消息", ts))
    chat.sync_if_needed()
    shown = _contents(chat)
    assert "s新消息" not in shown
    assert "s2专属" in shown


def test_append_only_poll_reads_new_ids_and_keeps_rows(chat, monkeypatch):
    from src.gui.message_flow import MessageFlowMixin
    from types import SimpleNamespace

    _seed(chat, 12)
    cm = chat.chat_manager
    session = cm.current_session
    remote = StorageService(str(cm.storage.db_path))
    shown = chat._history_rows()
    initial = session._message_cursor.last_id
    for i in range(3):
        assert remote.add_message(session.id, ChatMessage("assistant", f"QQ-{i}", datetime(2026, 2, 1)))
    history = []
    monkeypatch.setattr(cm.storage, "load_session", lambda *a: (_ for _ in ()).throw(
        AssertionError("unexpected full session load")))
    with cm.storage._get_connection() as conn:
        conn.set_trace_callback(history.append)
        try:
            MessageFlowMixin._check_external_messages(SimpleNamespace(chat_view=chat))
            chat.sync_if_needed()
        finally:
            conn.set_trace_callback(None)
    assert _contents(chat)[-3:] == ["QQ-0", "QQ-1", "QQ-2"]
    assert chat._history_rows()[:-3] == shown
    queries = [s for s in history if "FROM messages" in s]
    assert len(queries) == 2 and f"id>{initial}" in queries[0]
    assert f"id>{initial+3}" in queries[1]


def test_local_echo_same_text_and_backdated_insert(chat):
    _seed(chat, 2)
    cm = chat.chat_manager
    session = cm.current_session
    remote = StorageService(str(cm.storage.db_path))
    local = ChatMessage("assistant", "相同", datetime(2026, 2, 1))
    assert cm.storage.add_message(session.id, local)
    session.add_message(local)
    chat.display_ai_response(local.content)
    assert remote.add_message(session.id, local)
    chat.sync_if_needed()
    assert _contents(chat).count("相同") == 2
    assert remote.add_message(session.id, ChatMessage("user", "补写", datetime(2025, 11, 5)))
    chat.sync_if_needed()
    assert _contents(chat)[0] == "补写"
    assert _contents(chat).count("相同") == 2
    chat.sync_if_needed()
    assert len(chat._history_rows()) == 5


def test_interrupted_sync_and_stale_save_cannot_restore_deleted_row(chat, monkeypatch):
    _seed(chat, 5)
    cm = chat.chat_manager
    remote = StorageService(str(cm.storage.db_path))
    session = cm.current_session
    with remote._get_connection() as conn:
        conn.execute("DELETE FROM messages WHERE session_id=? AND role='assistant'", (session.id,))
        conn.commit()
    with monkeypatch.context() as m:
        def offline(*args):
            raise OSError("temporary disconnect")
        m.setattr(cm.storage, "read_message_changes", offline)
        chat.sync_if_needed()
    assert len(_contents(chat)) == 5
    assert cm.storage.save_session(session)
    chat.sync_if_needed()
    assert len(_contents(chat)) == 3
    assert len(remote.load_session(session.id).messages) == 3


def test_edit_and_insert_in_same_poll_and_reconnect(chat):
    _seed(chat, 4)
    cm = chat.chat_manager
    sid = cm.current_session.id
    cm.current_session = cm.storage.load_session(sid)
    remote = StorageService(str(cm.storage.db_path))
    assert remote.update_last_ai_message(sid, "已编辑")
    assert remote.add_message(sid, ChatMessage("assistant", "追加", datetime(2026, 2, 1)))
    chat.sync_if_needed()
    assert _contents(chat)[-2:] == ["已编辑", "追加"]
    assert len(_contents(chat)) == 5
    cm.storage = StorageService(str(remote.db_path))
    assert remote.add_message(sid, ChatMessage("assistant", "重连", datetime(2026, 2, 2)))
    chat.sync_if_needed()
    assert _contents(chat)[-3:] == ["已编辑", "追加", "重连"]
    assert len(_contents(chat)) == 6


def test_stale_save_does_not_drop_new_message_at_front(chat):
    _seed(chat, 4)
    cm = chat.chat_manager
    session = cm.current_session
    remote = StorageService(str(cm.storage.db_path))
    assert remote.update_last_ai_message(session.id, "新版")
    session.messages.insert(0, ChatMessage("user", "前插", datetime(2025, 1, 1)))
    assert cm.storage.save_session(session)
    actual = remote.load_session(session.id)
    assert len(actual.messages) == 5
    assert actual.messages[0].content == "前插"
    assert actual.messages[-1].content == "新版"
