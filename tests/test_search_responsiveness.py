import asyncio
import threading
import types
from unittest.mock import AsyncMock, Mock

import pytest
from test_reply_pipeline import manager


def _prepare(tmp_path, monkeypatch):
    cm, _, _, _ = manager(tmp_path, monkeypatch)
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    monkeypatch.setattr("src.services.persona_self.PersonaSelf", lambda *a: object())
    monkeypatch.setattr(cm, "_route_reply_outbound", lambda *a: None)
    cm.api_client = types.SimpleNamespace(chat=AsyncMock(return_value="收到啦。"))
    monkeypatch.setattr(cm, "_get_proactive",
                        lambda name: types.SimpleNamespace(should_reply=lambda *a: True,
                                                           note_user_reply=lambda: None))
    cm.add_user_message("帮我查一下今天天气")
    return cm


async def _flush_bg(cm):
    if cm._bg_tasks:
        await asyncio.gather(*cm._bg_tasks)


def test_blocking_search_yields_loop_once_and_injects_context(tmp_path, monkeypatch):
    cm = _prepare(tmp_path, monkeypatch)
    entered, release, finished, progressed = (threading.Event() for _ in range(4))
    calls, token = [], "SEARCH_CONTEXT_天气晴"

    def blocking_search(text, persona_name):
        calls.append((text, persona_name))
        entered.set()
        release.wait(5)
        finished.set()
        return token

    monkeypatch.setattr("src.core.chat_manager._proactive_search", blocking_search)

    async def scenario():
        async def heartbeat():
            while not finished.is_set():
                if entered.is_set():
                    progressed.set()
                await asyncio.sleep(.005)
        ticker = asyncio.create_task(heartbeat())
        task = asyncio.create_task(cm.get_ai_response())
        try:
            assert await asyncio.to_thread(progressed.wait, 5)
        finally:
            release.set()
        await task
        await ticker
        await _flush_bg(cm)
    asyncio.run(scenario())
    assert len(calls) == 1
    assert cm.api_client.chat.await_count == 1
    call = cm.api_client.chat.await_args
    messages = call.args[0] if call.args else call.kwargs["messages"]
    assert token in repr(messages)


def test_search_error_still_replies(tmp_path, monkeypatch):
    cm = _prepare(tmp_path, monkeypatch)
    calls = []

    def failing_search(text, persona_name):
        calls.append((text, persona_name))
        raise RuntimeError("search failed")

    monkeypatch.setattr("src.core.chat_manager._proactive_search", failing_search)

    async def scenario():
        await cm.get_ai_response()
        await _flush_bg(cm)
    asyncio.run(scenario())
    assert len(calls) == 1
    assert cm.api_client.chat.await_count == 1
    messages = cm.storage.load_session("a").messages
    assert any(m.role == "assistant" and "收到啦。" in str(m.content) for m in messages)


def test_cancel_during_search_skips_model_and_assistant_write(tmp_path, monkeypatch):
    cm = _prepare(tmp_path, monkeypatch)
    before = sum(m.role == "assistant" for m in cm.storage.load_session("a").messages)
    entered, release, calls = threading.Event(), threading.Event(), []

    def blocking_search(text, persona_name):
        calls.append((text, persona_name))
        entered.set()
        release.wait(5)
        return "late context"

    monkeypatch.setattr("src.core.chat_manager._proactive_search", blocking_search)

    async def scenario():
        task = asyncio.create_task(cm.get_ai_response())
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            task.cancel()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await _flush_bg(cm)
    asyncio.run(scenario())
    assert len(calls) == 1
    assert cm.api_client.chat.await_count == 0
    after = sum(m.role == "assistant" for m in cm.storage.load_session("a").messages)
    assert after == before

@pytest.mark.parametrize("stage", ["pre", "followup"])
def test_timeout_ignores_late_result_and_does_not_search_twice(tmp_path, monkeypatch, stage):
    cm = _prepare(tmp_path, monkeypatch)
    if stage == "followup":
        cm.add_user_message("我打算出门走走")
    monkeypatch.setattr("src.core.chat_manager.SEARCH_TIMEOUT_SECONDS", .15)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow(*args):
        calls.append(args)
        entered.set()
        assert release.wait(5)
        return "天气晴，迟到的结果"

    target = ("src.core.chat_manager._proactive_search" if stage == "pre"
              else "src.services.search_service.search_and_summarize")
    monkeypatch.setattr(target, slow)
    cm.api_client.chat.return_value = "[搜索:天气]"

    async def scenario():
        try:
            reply = await asyncio.wait_for(cm.get_ai_response(), 3)
            assert entered.is_set()
            assert reply.content and "搜索:" not in reply.content
        finally:
            release.set()
        await _flush_bg(cm)

    asyncio.run(scenario())
    assert len(calls) == cm.api_client.chat.await_count == 1
    assert "迟到" not in cm.storage.load_session("a").messages[-1].content


def test_switch_while_waiting_keeps_result_in_original_session(tmp_path, monkeypatch):
    from src.models.chat_message import ChatSession
    cm = _prepare(tmp_path, monkeypatch)
    other = ChatSession(id="b", title="乙", persona_id="乙")
    entered, release = threading.Event(), threading.Event()

    def slow(*args):
        entered.set()
        assert release.wait(5)
        return "天气晴"


    monkeypatch.setattr("src.core.chat_manager._proactive_search", slow)
    cm.api_client.chat.return_value = "带好伞。[搜索:天气]"

    async def scenario():
        task = asyncio.create_task(cm.get_ai_response())
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            cm.current_session = other
            cm.set_current_contact("qq:2")
        finally:
            release.set()
        await task
        await _flush_bg(cm)

    search = Mock(return_value="天气晴")
    monkeypatch.setattr("src.services.search_service.search_and_summarize", search)
    asyncio.run(scenario())
    search.assert_not_called()
    assert cm.api_client.chat.await_count == 1
    assert cm.current_session is other and not other.messages
    assert cm.storage.load_session("a").messages[-1].content == "带好伞。"


def test_cancel_followup_never_generates_second_reply(tmp_path, monkeypatch):
    cm = _prepare(tmp_path, monkeypatch)
    cm.add_user_message("我打算出门走走")
    entered, release = threading.Event(), threading.Event()
    cm.api_client.chat.return_value = "[搜索:天气]"

    def slow(*args):
        entered.set()
        assert release.wait(5)
        return "天气晴"

    monkeypatch.setattr("src.services.search_service.search_and_summarize", slow)

    async def scenario():
        task = asyncio.create_task(cm.get_ai_response())
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()
        await _flush_bg(cm)

    asyncio.run(scenario())
    assert cm.api_client.chat.await_count == 1
    assert not any(m.role == "assistant" for m in cm.storage.load_session("a").messages)


@pytest.mark.parametrize("pre", [False, True])
def test_tool_and_search_tags_share_the_same_turn(tmp_path, monkeypatch, pre):
    from src.tools import builtin_web
    from src.tools.spec import ToolRegistry
    from test_tool_loop import _FakeApi, _reply, _call

    cm = _prepare(tmp_path, monkeypatch)
    if not pre:
        cm.add_user_message("我要出门走走")
    registry = ToolRegistry()
    builtin_web.register_into(registry)
    monkeypatch.setattr("src.tools.spec.build_registry", lambda: registry)
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: True)
    lookup = AsyncMock(return_value=([], "模拟离线"))
    proactive = Mock(return_value="天气晴")
    followup = Mock(return_value="天气晴")
    monkeypatch.setattr(builtin_web, "search_web", lookup)
    monkeypatch.setattr("src.core.chat_manager._proactive_search", proactive)
    monkeypatch.setattr("src.services.search_service.search_and_summarize", followup)
    cm.api_client = _FakeApi([
        _reply(calls=[_call(name="web_search", args={"query": "天气"})]),
        _reply("记得带伞。[搜索:天气]"),
    ])

    async def scenario():
        message = await cm.get_ai_response()
        await _flush_bg(cm)
        return message

    result = asyncio.run(scenario())
    assert proactive.call_count == int(pre)
    assert lookup.await_count == int(not pre)
    followup.assert_not_called()
    assert result.content == "记得带伞。"
