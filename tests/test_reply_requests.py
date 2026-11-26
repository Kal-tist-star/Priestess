"""桌面发送/停止入口到真实 ChatManager 和临时数据库的行为验证。"""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from test_reply_scope import make_manager
import test_chat_glass as glass_tests
from src.gui.message_flow import MessageFlowMixin, Toast
from src.models.chat_message import ChatSession

qapp = glass_tests.qapp
chat = glass_tests.chat


def window(tmp_path, monkeypatch, stream=False):
    win = MessageFlowMixin()
    win.chat_manager = make_manager(tmp_path, monkeypatch)
    monkeypatch.setattr(win.chat_manager, "_run_post_reply_fanout", MagicMock())
    win.chat_view = MagicMock()
    win.voice_service = MagicMock()
    win.config_manager = NS(config=NS(tts_enabled=stream, auto_speak=stream))
    win._maybe_speak = MagicMock()
    win._update_pet_emotion = MagicMock()
    for name in ("info", "warning", "error"):
        monkeypatch.setattr(Toast, name, MagicMock())
    monkeypatch.setattr("src.core.local_llm_queue.LocalLLMQueue.get_instance_sync", lambda: None)
    monkeypatch.setenv("PURESIS_STREAM_TTS", "1")
    return win


@pytest.mark.parametrize("stream,partial", [(False, False), (True, False), (True, True)])
def test_stop_cancels_cloud_reply_without_commit(tmp_path, monkeypatch, stream, partial):
    win = window(tmp_path, monkeypatch, stream)
    cm = win.chat_manager
    original = cm.current_session
    routed = MagicMock()
    monkeypatch.setattr(cm, "_route_reply_outbound", routed)
    fanout = MagicMock()
    monkeypatch.setattr(cm, "_run_post_reply_fanout", fanout)

    async def run():
        entered, cancelled = asyncio.Event(), asyncio.Event()
        async def blocked(*a, **k):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
        async def blocked_stream(*a, **k):
            if partial:
                yield "已生成的片段。"
            yield await blocked()
        if not stream:
            monkeypatch.setattr("src.core.tool_reply.reply_with_tools", blocked)
        cm.api_client.chat_stream = blocked_stream
        win._handle_user_message("等待取消")
        request = win._reply_request
        await entered.wait()
        win._handle_stop()
        assert request.state == "cancelling"
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(request.task, 1)
        await asyncio.sleep(0)
        assert cancelled.is_set()
        assert request.state == "cancelled"
        win.chat_view.set_reply_state.assert_called_with("cancelled")
    asyncio.run(run())
    assert not [m for m in original.messages if m.role == "assistant"]
    assert not [m for m in cm.storage.load_session(original.id).messages if m.role == "assistant"]
    routed.assert_not_called()
    fanout.assert_not_called()
    win.chat_view.display_ai_response.assert_not_called()
    win.voice_service.stop_speaking.assert_called_once()
    if stream:
        win.voice_service.speak_stream_end.assert_called_once()


@pytest.mark.parametrize("stream", [False, True])
def test_cancelled_reply_is_not_committed_if_provider_swallows_cancel(tmp_path, monkeypatch, stream):
    win = window(tmp_path, monkeypatch, stream)
    cm = win.chat_manager
    async def run():
        entered = asyncio.Event()
        async def stubborn(*a, **k):
            entered.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                return "迟到的结果"
        async def stubborn_stream(*a, **k):
            yield await stubborn()
        if not stream:
            monkeypatch.setattr("src.core.tool_reply.reply_with_tools", stubborn)
        cm.api_client.chat_stream = stubborn_stream
        win._handle_user_message("测试")
        await entered.wait()
        win._handle_stop()
        with pytest.raises(asyncio.CancelledError):
            await win._reply_request.task
        assert win._reply_request.state == "cancelled"
    asyncio.run(run())
    assert not [m for m in cm.current_session.messages if m.role == "assistant"]
    assert not [m for m in cm.storage.load_session(cm.current_session.id).messages if m.role == "assistant"]
    win.chat_view.display_ai_response.assert_not_called()


def test_cancel_before_task_starts_can_send_again(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch)
    async def run():
        win._handle_user_message("不应保存")
        first = win._reply_request
        win._handle_stop()
        with pytest.raises(asyncio.CancelledError):
            await first.task
        await asyncio.sleep(0)
        assert first.state == "cancelled"
        win.chat_view.set_reply_state.assert_called_with("cancelled")
        async def quick(*a, **k):
            return "新回复"
        monkeypatch.setattr("src.core.tool_reply.reply_with_tools", quick)
        win._handle_user_message("第二次")
        await win._reply_request.task
        await asyncio.sleep(0)
        assert win._reply_request.state == "completed"
        win.chat_view.set_reply_state.assert_called_with("completed")
    asyncio.run(run())
    assert "不应保存" not in [m.content for m in win.chat_manager.current_session.messages]


def test_old_completion_cannot_hide_new_request(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch)
    async def run():
        calls = 0
        entered, release = asyncio.Event(), asyncio.Event()
        async def quick(*a, **k):
            nonlocal calls
            calls += 1
            if calls == 2:
                entered.set()
                await release.wait()
            return "回复"
        monkeypatch.setattr("src.core.tool_reply.reply_with_tools", quick)
        win._handle_user_message("第一条")
        first = win._reply_request
        # 排在 done callback 之前启动下一次请求，复现旧回调晚到。
        async def second_when_done():
            while not first.task.done():
                await asyncio.sleep(0)
            win._handle_user_message("第二条")
        next_send = asyncio.create_task(second_when_done())
        await next_send
        await entered.wait()
        # 旧请求的 done callback 已经运行，第二条仍在等待。
        win.chat_view.set_reply_state.assert_called_with("running")
        release.set()
        await win._reply_request.task
        await asyncio.sleep(0)
        assert win._reply_request is not first
        assert win._reply_request.state == "completed"
    asyncio.run(run())


def test_signal_captures_session_before_task_starts(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch)
    cm = win.chat_manager
    original = cm.current_session
    async def run():
        async def quick(*a, **k):
            return "属于甲"
        monkeypatch.setattr("src.core.tool_reply.reply_with_tools", quick)
        win._handle_user_message("甲的问题")
        cm.current_session = ChatSession(id="b", title="乙", persona_id="乙")
        await win._reply_request.task
        assert cm.current_session.id == "b"
        assert not cm.current_session.messages
    asyncio.run(run())
    assert [m.content for m in original.messages][-2:] == ["甲的问题", "属于甲"]
    win.chat_view.display_ai_response.assert_not_called()


def test_first_send_initializes_session_before_binding(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch)
    cm = win.chat_manager
    initial = cm.current_session
    cm.current_session = None
    monkeypatch.setattr(cm, "ensure_initial_session", lambda: setattr(cm, "current_session", initial))
    async def quick(*a, **k):
        return "首次回复"
    monkeypatch.setattr("src.core.tool_reply.reply_with_tools", quick)
    async def run():
        win._handle_user_message("首次发送")
        await win._reply_request.task
        assert win._reply_request.state == "completed"
    asyncio.run(run())
    assert [m.content for m in initial.messages][-2:] == ["首次发送", "首次回复"]


def test_stream_failure_keeps_partial_without_retry_or_outbound(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch, stream=True)
    cm = win.chat_manager
    routed, fallback = MagicMock(), MagicMock()
    monkeypatch.setattr(cm, "_route_reply_outbound", routed)
    cm.api_client.chat = fallback
    async def broken(*a, **k):
        yield "没生成完的内容。"
        raise RuntimeError("断线")
    cm.api_client.chat_stream = broken
    async def run():
        win._handle_user_message("测试中断")
        await win._reply_request.task
        assert win._reply_request.state == "partial"
    asyncio.run(run())
    assistant = [m for m in cm.storage.load_session(cm.current_session.id).messages if m.role == "assistant"]
    assert len(assistant) == 1
    assert assistant[0].content == "没生成完的内容。"
    assert assistant[0].metadata["reply_status"] == "partial"
    win.chat_view.display_ai_response.assert_called_once_with("没生成完的内容。")
    routed.assert_not_called()
    fallback.assert_not_called()
    Toast.warning.assert_called_once()


def test_tts_busy_can_fall_back_before_generation_starts(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch, stream=True)
    win.voice_service.speak_stream_begin.return_value = False
    calls = []
    async def ordinary(*a, **k):
        calls.append(True)
        return "普通回复"
    monkeypatch.setattr("src.core.tool_reply.reply_with_tools", ordinary)
    async def run():
        win._handle_user_message("测试")
        await win._reply_request.task
        assert win._reply_request.state == "completed"
    asyncio.run(run())
    assert len(calls) == 1
    win.chat_view.display_ai_response.assert_called_once_with("普通回复")


def test_stream_failure_before_first_chunk_does_not_restart_request(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch, stream=True)
    fallback = MagicMock()
    win.chat_manager.api_client.chat = fallback
    async def broken(*a, **k):
        raise RuntimeError("连接中断")
        yield ""
    win.chat_manager.api_client.chat_stream = broken
    async def run():
        win._handle_user_message("测试")
        await win._reply_request.task
        assert win._reply_request.state == "failed"
    asyncio.run(run())
    fallback.assert_not_called()
    assert "无法回复" in win.chat_view.display_ai_response.call_args.args[0]


def test_duplicate_send_waits_and_input_is_kept(chat, tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch)
    win.chat_view = chat
    chat.chat_manager = win.chat_manager
    assert win.chat_manager.storage.save_session(win.chat_manager.current_session)
    chat.sync_draft_session()
    chat.message_sent.connect(win._handle_user_message)
    async def run():
        entered = asyncio.Event()
        async def blocked(*a, **k):
            entered.set()
            await asyncio.Future()
        monkeypatch.setattr("src.core.tool_reply.reply_with_tools", blocked)
        chat.input_field.setPlainText("第一条")
        chat._send()
        await asyncio.wait_for(entered.wait(), 3)
        chat.input_field.setPlainText("稍后发送的内容")
        chat._send()
        assert chat.input_field.toPlainText() == "稍后发送的内容"
        assert chat._reply_pending
        assert not chat.send_btn.isEnabled()
        chat.stop_requested.connect(win._handle_stop)
        chat._on_stop()
        with pytest.raises(asyncio.CancelledError):
            await win._reply_request.task
        await asyncio.sleep(0)
        assert not chat._reply_pending
        assert chat.send_btn.isEnabled()
        assert chat.thinking_row.isHidden()
    asyncio.run(run())


def test_waiting_indicator_has_no_detached_timeout(chat, monkeypatch):
    from PyQt6.QtCore import QTimer
    scheduled = []
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: scheduled.append(args))
    chat.set_reply_state("running")
    chat.set_reply_state("completed")
    chat.set_reply_state("running")
    assert not any(args[0] == 60000 for args in scheduled)
    assert chat._reply_pending
    assert not chat.thinking_row.isHidden()
    chat.set_reply_state("completed")
