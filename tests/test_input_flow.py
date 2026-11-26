"""真实桌面提交链：SQLite 失败/慢写/停止，假视觉和假模型。"""
import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from PyQt6.QtCore import QTimer

import test_chat_glass as rendering_tests
from test_reply_requests import window
from src.models.chat_message import ChatMessage, ChatSession
from src.services.storage_input import UserMessageSaveError


chat = rendering_tests.chat
qapp = rendering_tests.qapp


def connected_window(chat, tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch)
    cm = win.chat_manager
    monkeypatch.setattr(cm, '_get_life_sim', lambda *_: SimpleNamespace(note_user_tapped=lambda: False))
    monkeypatch.setattr(cm, '_get_homeostasis', lambda *_: SimpleNamespace(satisfy=lambda *_: None))
    monkeypatch.setattr(cm, 'get_ai_response', AsyncMock(return_value=ChatMessage('assistant', '离线回复')))
    win.chat_view = chat
    chat.chat_manager = cm
    chat.clear_messages()
    chat.load_messages()
    chat.show()
    chat.message_sent.connect(win._handle_user_message)
    chat.image_sent.connect(win._handle_image_message)
    return win


async def wait_thread_signal(event):
    async def poll():
        while not event.is_set():
            await asyncio.sleep(0.005)
    await asyncio.wait_for(poll(), 2)


@pytest.mark.parametrize('image', [False, True])
def test_failed_commit_keeps_input_and_never_calls_vision_or_model(chat, tmp_path, monkeypatch, image):
    win = connected_window(chat, tmp_path, monkeypatch)
    cm = win.chat_manager
    old_messages = list(cm.current_session.messages)
    vision = MagicMock(return_value='离线图像说明')
    monkeypatch.setattr('src.services.vision_service.describe_image_base64', vision)
    def fail(*args):
        raise UserMessageSaveError('synthetic write failure')
    monkeypatch.setattr(cm.storage, 'commit_user_message', fail)
    chat.input_field.setPlainText('保存失败不得丢失这段文字')
    chat._pending_image = 'synthetic-image' if image else None

    async def run():
        chat._send()
        await asyncio.wait_for(win._reply_request.task, 2)
        await asyncio.sleep(0)
        assert win._reply_request.state == 'failed'
    asyncio.run(run())
    assert chat.input_field.toPlainText() == '保存失败不得丢失这段文字'
    assert chat._pending_image == ('synthetic-image' if image else None)
    assert chat.send_btn.isEnabled()
    assert chat.composer_notice.isVisible()
    assert cm.current_session.messages == old_messages
    assert len(cm.storage.load_session(cm.current_session.id).messages) == len(old_messages)
    cm.get_ai_response.assert_not_awaited()
    vision.assert_not_called()
    win._maybe_speak.assert_not_called()


def test_failed_commit_can_retry_once_without_duplicate_message(chat, tmp_path, monkeypatch):
    win = connected_window(chat, tmp_path, monkeypatch)
    storage = win.chat_manager.storage
    commit = storage.commit_user_message
    attempts = []
    def flaky(session, message, submission_id):
        attempts.append(submission_id)
        if len(attempts) == 1:
            raise UserMessageSaveError('synthetic first failure')
        return commit(session, message, submission_id)
    monkeypatch.setattr(storage, 'commit_user_message', flaky)
    chat.input_field.setPlainText('只保存一次')

    async def run():
        chat._send()
        await asyncio.wait_for(win._reply_request.task, 2)
        await asyncio.sleep(0)
        assert chat.input_field.toPlainText() == '只保存一次'
        chat.composer_notice.click()
        await asyncio.wait_for(win._reply_request.task, 2)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    saved = storage.load_session(win.chat_manager.current_session.id)
    assert [m.content for m in saved.messages].count('只保存一次') == 1
    assert chat.input_field.toPlainText() == ''
    win.chat_manager.get_ai_response.assert_awaited_once()


def test_prepare_failure_releases_input_and_can_retry(chat, tmp_path, monkeypatch):
    win = connected_window(chat, tmp_path, monkeypatch)
    cm = win.chat_manager
    prepare = cm.prepare_user_message
    def fail(*args, **kwargs):
        raise OSError('synthetic preparation failure')
    monkeypatch.setattr(cm, 'prepare_user_message', fail)
    chat.input_field.setPlainText('准备失败后可重试')

    async def run():
        chat._send()
        submitted = chat.pending_submission()
        await asyncio.wait_for(win._reply_request.task, 2)
        await asyncio.sleep(0)
        assert chat.pending_submission() is None
        assert chat.send_btn.isEnabled()
        assert chat.composer_notice.isVisible()
        assert win._reply_request.state == 'failed'
        cm.get_ai_response.assert_not_awaited()
        monkeypatch.setattr(cm, 'prepare_user_message', prepare)
        chat.composer_notice.click()
        assert chat.pending_submission().id == submitted.id
        await asyncio.wait_for(win._reply_request.task, 2)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert chat.input_field.toPlainText() == ''
    assert [m.content for m in cm.storage.load_session(cm.current_session.id).messages].count('准备失败后可重试') == 1
    cm.get_ai_response.assert_awaited_once()


def test_stop_before_worker_starts_keeps_restart_draft(chat, tmp_path, monkeypatch):
    win = connected_window(chat, tmp_path, monkeypatch)
    cm = win.chat_manager
    chat.input_field.setPlainText('尚未提交便停止')

    async def run():
        chat._send()
        request = win._reply_request
        win._handle_stop()
        with pytest.raises(asyncio.CancelledError):
            await request.task
        await asyncio.sleep(0)
        assert request.state == 'cancelled'
        assert not request.saving
    asyncio.run(run())
    assert chat.input_field.toPlainText() == '尚未提交便停止'
    assert chat.send_btn.isEnabled()
    assert chat.composer_notice.isVisible()
    assert chat.pending_submission() is None
    assert cm.storage.load_draft(cm.current_session.id) == '尚未提交便停止'
    assert not [m for m in cm.storage.load_session(cm.current_session.id).messages if m.content == '尚未提交便停止']
    cm.get_ai_response.assert_not_awaited()


def test_session_preparation_failure_releases_pending_input(chat, tmp_path, monkeypatch):
    win = connected_window(chat, tmp_path, monkeypatch)
    cm = win.chat_manager
    ensure = cm._ensure_session
    calls = []
    def fail_second():
        calls.append(1)
        if len(calls) == 2:
            raise OSError('synthetic session failure')
        return ensure()
    monkeypatch.setattr(cm, '_ensure_session', fail_second)
    chat.input_field.setPlainText('会话准备失败')
    chat._send()
    assert chat.pending_submission() is None
    assert chat.send_btn.isEnabled()
    assert chat.composer_notice.isVisible()
    assert chat.input_field.toPlainText() == '会话准备失败'
    cm.get_ai_response.assert_not_awaited()


def test_slow_commit_allows_qt_heartbeat_and_preserves_later_edit(chat, qapp, tmp_path, monkeypatch):
    win = connected_window(chat, tmp_path, monkeypatch)
    storage = win.chat_manager.storage
    commit = storage.commit_user_message
    started, release = threading.Event(), threading.Event()
    def slow(session, message, submission_id):
        started.set()
        assert release.wait(3), '测试必须释放阻塞写入'
        return commit(session, message, submission_id)
    monkeypatch.setattr(storage, 'commit_user_message', slow)
    ticks = []
    timer = QTimer(chat)
    timer.setInterval(5)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    chat.input_field.setPlainText('原始提交')

    async def run():
        chat._send()
        try:
            await wait_thread_signal(started)
            assert win._reply_request.saving
            chat.input_field.setPlainText('写入期间继续编辑的新草稿')
            for _ in range(12):
                qapp.processEvents()
                await asyncio.sleep(0.005)
            assert len(ticks) >= 3
            assert not win._reply_request.task.done()
        finally:
            release.set()
        await asyncio.wait_for(win._reply_request.task, 2)
        await asyncio.sleep(0)
    try:
        asyncio.run(run())
    finally:
        release.set()
        timer.stop()
    assert chat.input_field.toPlainText() == '写入期间继续编辑的新草稿'
    assert chat.flush_draft()
    assert storage.load_draft(win.chat_manager.current_session.id) == '写入期间继续编辑的新草稿'
    assert [m.content for m in storage.load_session(win.chat_manager.current_session.id).messages].count('原始提交') == 1


def test_stop_during_commit_waits_for_commit_ack_and_never_generates(chat, tmp_path, monkeypatch):
    win = connected_window(chat, tmp_path, monkeypatch)
    storage = win.chat_manager.storage
    commit = storage.commit_user_message
    started, release = threading.Event(), threading.Event()
    def slow(session, message, submission_id):
        started.set()
        assert release.wait(3), '测试必须释放阻塞写入'
        return commit(session, message, submission_id)
    monkeypatch.setattr(storage, 'commit_user_message', slow)
    chat.input_field.setPlainText('保存后停止生成')

    async def run():
        chat._send()
        request = win._reply_request
        try:
            await wait_thread_signal(started)
            win._handle_stop()
            await asyncio.sleep(0.03)
            assert request.saving
            assert not request.task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(request.task, 2)
        await asyncio.sleep(0)
        assert request.state == 'cancelled'
        assert not request.saving
    asyncio.run(run())
    assert chat.input_field.toPlainText() == ''
    assert chat.send_btn.isEnabled()
    assert [m.content for m in storage.load_session(win.chat_manager.current_session.id).messages].count('保存后停止生成') == 1
    win.chat_manager.get_ai_response.assert_not_awaited()
    win._maybe_speak.assert_not_called()


def test_switch_session_during_commit_keeps_new_draft_and_original_save_scope(chat, tmp_path, monkeypatch):
    win = connected_window(chat, tmp_path, monkeypatch)
    cm = win.chat_manager
    original = cm.current_session
    other = ChatSession('composer-other', '另一会话', original.persona_id)
    assert cm.storage.save_session(other)
    commit = cm.storage.commit_user_message
    started, release = threading.Event(), threading.Event()
    def slow(session, message, submission_id):
        started.set()
        assert release.wait(3)
        return commit(session, message, submission_id)
    monkeypatch.setattr(cm.storage, 'commit_user_message', slow)
    chat.input_field.setPlainText('属于原会话的提交')

    async def run():
        chat._send()
        try:
            await wait_thread_signal(started)
            cm.current_session = other
            chat.clear_messages()
            chat.load_messages()
            chat.input_field.setPlainText('新会话正在编辑')
        finally:
            release.set()
        await asyncio.wait_for(win._reply_request.task, 2)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert chat.input_field.toPlainText() == '新会话正在编辑'
    assert not chat._history_rows()
    assert [m.content for m in cm.storage.load_session(original.id).messages].count('属于原会话的提交') == 1
    assert cm.storage.load_session(other.id).messages == []
