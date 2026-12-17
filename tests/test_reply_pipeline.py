"""同一对话经普通/流式入口的业务行为，以及语音订阅失败隔离。"""
import asyncio
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.models.chat_message import ChatMessage
from test_reply_scope import make_manager
from test_reply_requests import window
from test_tool_loop import _registry, _reply, _call


def manager(tmp_path, monkeypatch):
    cm = make_manager(tmp_path, monkeypatch)
    memory, relationship = MagicMock(), MagicMock()
    relationship.get_stage.return_value = "friend"
    relationship.intimacy = 10
    relationship.trust = 20
    relationship.chemistry = .5
    monkeypatch.setattr(cm, "_get_memory", lambda: memory)
    monkeypatch.setattr(cm, "_get_relationship", lambda *a: relationship)
    for name in ("_get_quality_scorer", "_get_dashboard", "_get_persona_evolution",
                 "_get_milestone_service"):
        monkeypatch.setattr(cm, name, MagicMock(return_value=MagicMock()))
    cm._get_episodic()._calculate_significance.return_value = .5
    monkeypatch.setattr(cm, "_auto_backup_if_needed", lambda *a: False)
    background = {}
    for flag, target in (
        ("PURESIS_FACT_EXTRACT", "src.services.fact_extractor.maybe_extract_and_save"),
        ("PURESIS_CORE_EDIT", "src.services.core_memory.maybe_apply_edits"),
        ("PURESIS_LIFE_SIM", "src.services.life_simulator.maybe_simulate"),
        ("PURESIS_WISHLIST", "src.services.wishlist.maybe_flip_on_reply"),
        ("PURESIS_REMINDER", "src.services.reminders.maybe_record"),
    ):
        monkeypatch.setenv(flag, "1")
        background[flag] = AsyncMock(return_value=[])
        monkeypatch.setattr(target, background[flag])
    monkeypatch.setattr("src.core.chat_manager.datetime", NS(now=lambda: datetime(2026, 11, 11, 12)))
    return cm, memory, relationship, background


@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("game_mode", [False, True])
@pytest.mark.smoke
def test_plain_and_stream_share_context_tools_and_fanout(tmp_path, monkeypatch, tools, game_mode):
    results = []
    for streaming in (False, True):
        root = tmp_path / str(streaming)
        root.mkdir()
        cm, memory, relationship, background = manager(root, monkeypatch)
        cm.is_game_mode = game_mode
        sent, executed, routed = [], [], []
        monkeypatch.setattr(cm, "_route_reply_outbound", lambda text, *a: routed.append(text))
        monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: tools)
        monkeypatch.setattr("src.tools.spec.build_registry", lambda: _registry("remind_me_at", ran=executed))
        monkeypatch.setattr("src.services.persona_self.PersonaSelf", lambda *a: object())
        replies = [_reply(calls=[_call(args={"what": "吃饭"})]), _reply("好，六点提醒你。[情绪:开心]")]
        async def chat(messages, persona, **kwargs):
            sent.append(deepcopy(messages))
            return "好，六点提醒你。[情绪:开心]"
        async def stream(messages, persona, **kwargs):
            yield await chat(messages, persona, **kwargs)
        async def chat_tools(messages, persona, schemas, **kwargs):
            sent.append(deepcopy(messages))
            return replies.pop(0)
        cm.api_client = NS(chat=chat, chat_stream=stream, chat_tools=chat_tools)
        async def run():
            if streaming:
                events = [e async for e in cm.get_ai_response_events(is_call_mode=False)]
                message = next(e.message for e in events if e.kind == "completed")
            else:
                message = await cm.get_ai_response()
            if cm._bg_tasks:
                await asyncio.gather(*cm._bg_tasks)
            return message
        message = asyncio.run(run())
        assert message.content == "好，六点提醒你。"
        assert message.metadata["pet_emotion"] == "happy"
        assert message.metadata["is_game_mode"] == game_mode
        assert cm.storage.load_session("a").messages[-1].content == message.content
        assert routed == [message.content]
        assert cm._exchange_count == 1
        memory.record_exchange.assert_called_once()
        assert memory.record_exchange.call_args.args[2] == message.content
        relationship.add_intimacy.assert_called_once()
        assert all(task.await_count == 1 for task in background.values())
        assert len(executed) == int(tools)
        results.append((sent, executed, message.content, message.metadata))
    assert results[0] == results[1]


@pytest.mark.smoke
def test_first_sentence_arrives_before_commit_and_early_close_cancels(tmp_path, monkeypatch):
    cm, _, _, _ = manager(tmp_path, monkeypatch)
    async def run():
        cancelled = asyncio.Event()
        async def stream(**kwargs):
            try:
                yield "先说一句。"
                await asyncio.Future()
            finally:
                cancelled.set()
        cm.api_client.chat_stream = stream
        events = cm.get_ai_response_events(is_call_mode=False)
        event = await asyncio.wait_for(anext(events), 2)
        assert event.kind == "sentence" and event.text == "先说一句。"
        assert not [m for m in cm.current_session.messages if m.role == "assistant"]
        closing = asyncio.create_task(events.aclose())
        try:
            # 独立观察生产者收到取消，不能靠 close 超时去间接取消它。
            await asyncio.wait_for(cancelled.wait(), .3)
            await asyncio.wait_for(closing, 1)
        finally:
            if not closing.done():
                closing.cancel()
                try:
                    await closing
                except asyncio.CancelledError:
                    pass
        assert cancelled.is_set()
        assert not [m for m in cm.storage.load_session("a").messages if m.role == "assistant"]
    asyncio.run(run())


@pytest.mark.smoke
def test_gui_uses_final_processed_message_and_voice_failure_does_not_abort(tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch, stream=True)
    cm = win.chat_manager
    async def stream(**kwargs):
        yield "原始版本[情绪:开心]"
        yield "第二句。"
    cm.api_client.chat_stream = stream
    monkeypatch.setattr(cm, "_get_de_ai_processor", lambda: NS(
        process=lambda text, **kw: text.replace("原始版本", "正式版本")))
    win.voice_service.speak_stream_sentence.side_effect = RuntimeError("语音故障")
    win.voice_service.stop_speaking.side_effect = RuntimeError("语音清理故障")
    milestone = {"name": "里程碑"}
    monkeypatch.setattr(cm, "pop_pending_milestones", lambda: [milestone])
    async def run():
        win._handle_user_message("测试")
        await win._reply_request.task
        assert win._reply_request.state == "completed"
    asyncio.run(run())
    win.chat_view.display_ai_response.assert_called_once_with("正式版本第二句。")
    assert cm.storage.load_session("a").messages[-1].content == "正式版本第二句。"
    win._update_pet_emotion.assert_called_once()
    assert win._update_pet_emotion.call_args.args[0]["pet_emotion"] == "happy"
    win.chat_view._add_milestone_notification.assert_called_once_with(milestone)
    cm._run_post_reply_fanout.assert_called_once()


@pytest.mark.smoke
def test_split_emotion_tag_is_not_spoken_or_stored(tmp_path, monkeypatch):
    cm, memory, _, _ = manager(tmp_path, monkeypatch)
    async def stream(**kwargs):
        for part in ("你好。", "[情", "绪:开", "心]"):
            yield part
    cm.api_client.chat_stream = stream
    async def run():
        events = [event async for event in cm.get_ai_response_events()]
        if cm._bg_tasks:
            await asyncio.gather(*cm._bg_tasks)
        return events
    events = asyncio.run(run())
    assert "".join(event.text for event in events if event.kind == "sentence") == "你好。"
    assert events[-1].message.content == "你好。"
    assert events[-1].message.metadata["pet_emotion"] == "happy"
    assert memory.record_exchange.call_args.args[2] == "你好。"


@pytest.mark.parametrize("streaming", [False, True])
def test_silence_does_not_bypass_decision_when_speech_enabled(tmp_path, monkeypatch, streaming):
    cm, memory, _, _ = manager(tmp_path, monkeypatch)
    cm.current_session.add_message(ChatMessage("assistant", "那你先忙。"))
    cm.current_session.add_message(ChatMessage("user", "嗯"))
    cm.storage.save_session(cm.current_session)
    monkeypatch.setattr(cm, "_get_proactive", lambda *a: NS(should_reply=lambda *a: False))
    cm.api_client = NS(chat=AsyncMock(), chat_stream=MagicMock())
    async def run():
        if streaming:
            events = [event async for event in cm.get_ai_response_events()]
            assert [event.kind for event in events] == ["completed"]
            return events[-1].message
        return await cm.get_ai_response()
    message = asyncio.run(run())
    assert message.metadata["silence"]
    assert message.content == ""
    assert cm.storage.load_session("a").messages[-1].content == "嗯"
    cm.api_client.chat.assert_not_called()
    cm.api_client.chat_stream.assert_not_called()
    memory.record_exchange.assert_not_called()


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.smoke
def test_desktop_silent_turn_completes_without_a_bubble_or_voice(tmp_path, monkeypatch, streaming):
    win = window(tmp_path, monkeypatch, stream=streaming)
    cm = win.chat_manager
    cm.current_session.add_message(ChatMessage("assistant", "那你先忙。"))
    cm.storage.save_session(cm.current_session)
    monkeypatch.setattr(cm, "_get_proactive", lambda *a: NS(should_reply=lambda *a: False))
    async def run():
        win._handle_user_message("嗯")
        await win._reply_request.task
        assert win._reply_request.state == "completed"
    asyncio.run(run())
    win.chat_view.display_ai_response.assert_not_called()
    win._maybe_speak.assert_not_called()
    win.voice_service.speak_stream_sentence.assert_not_called()
    assert cm.storage.load_session("a").messages[-1].content == "嗯"


def test_model_receives_spoken_history_verbatim_without_silence(tmp_path, monkeypatch):
    cm = make_manager(tmp_path, monkeypatch)
    original = "我们就坐最后一班车。\n备注（周六早上八点集合）"
    session = cm.current_session
    session.add_message(ChatMessage("assistant", original))
    session.add_message(ChatMessage("assistant", "[已读不回]", metadata={"silence": True}))
    session.add_message(ChatMessage("user", "刚才说的几点？"))
    cm.storage.save_session(session)
    cm.current_session = cm.storage.load_session(session.id)
    chat = AsyncMock(return_value="八点。")
    cm.api_client = NS(chat=chat)
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    monkeypatch.setattr(cm, "_run_post_reply_fanout", MagicMock())
    asyncio.run(cm.get_ai_response())
    sent = chat.await_args.kwargs["messages"]
    assert [msg["content"] for msg in sent if msg["role"] == "assistant"] == [original]


@pytest.mark.parametrize(("previous", "user", "expected_hint"), [
    ("要我陪你练一遍面试开头吗？", "嗯", "答应了你上一句的提议"),
    ("怎么了？", "别给建议，我就想说两句", "先听，等对方开口要建议再给"),
    ("你担心面试吗？", "不是我面试，是我妹妹", "按更正后的说法"),
])
def test_explicit_turn_reaches_model_even_when_mood_prefers_silence(
        tmp_path, monkeypatch, previous, user, expected_hint):
    cm = make_manager(tmp_path, monkeypatch)
    cm.current_session.add_message(ChatMessage("assistant", previous))
    cm.current_session.add_message(ChatMessage("user", user))
    monkeypatch.setattr(cm, "_get_proactive", lambda *a: NS(should_reply=lambda *a: False))
    monkeypatch.setattr(cm, "_run_post_reply_fanout", MagicMock())
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    chat = AsyncMock(return_value="接下去。")
    cm.api_client = NS(chat=chat)
    assert asyncio.run(cm.get_ai_response()).content == "接下去。"
    chat.assert_awaited_once()
    sent = chat.await_args.kwargs["messages"]
    assert sent[-2]["content"] == previous
    assert expected_hint in sent[-1]["content"]


@pytest.mark.smoke
def test_game_override_applies_to_entire_stream_request(tmp_path, monkeypatch):
    cm, _, _, _ = manager(tmp_path, monkeypatch)
    calls = []
    async def stream(**kwargs):
        calls.append(kwargs)
        yield "游戏回复。"
    cm.api_client.chat_stream = stream
    async def run():
        events = [event async for event in cm.get_ai_response_events(is_game_mode=True)]
        if cm._bg_tasks:
            await asyncio.gather(*cm._bg_tasks)
        return events
    events = asyncio.run(run())
    assert events[-1].message.metadata["is_game_mode"]
    assert calls[0]["is_game_mode"]
    assert not cm.is_game_mode


@pytest.mark.parametrize("fallback", ["empty", "unsupported"])
def test_tool_plain_fallback_keeps_streaming_and_does_not_retry_partial(tmp_path, monkeypatch, fallback):
    cm = make_manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_run_post_reply_fanout", MagicMock())
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: True)
    monkeypatch.setattr("src.services.persona_self.PersonaSelf", lambda *a: object())
    monkeypatch.setattr("src.tools.spec.build_registry", lambda: _registry(
        *([] if fallback == "empty" else ["remind_me_at"])))
    routed = MagicMock()
    monkeypatch.setattr(cm, "_route_reply_outbound", routed)
    plain = AsyncMock(return_value="不应重试")
    streamed = []
    async def stream(**kwargs):
        streamed.append(True)
        yield "未完成片段。"
        raise RuntimeError("断线")
    cm.api_client = NS(chat=plain, chat_stream=stream,
                       chat_tools=AsyncMock(return_value=_reply(unsupported="暂不支持")))
    async def run():
        return [event async for event in cm.get_ai_response_events(is_call_mode=False)]
    events = asyncio.run(run())
    assert streamed == [True]
    assert events[-1].kind == "partial"
    assert events[-1].message.metadata["reply_status"] == "partial"
    assert cm.storage.load_session("a").messages[-1].content == "未完成片段。"
    plain.assert_not_called()
    routed.assert_not_called()
    cm._run_post_reply_fanout.assert_not_called()


@pytest.mark.parametrize("streaming", [False, True])
def test_search_followup_uses_final_context_and_fanout(tmp_path, monkeypatch, streaming):
    cm, memory, relationship, _ = manager(tmp_path, monkeypatch)
    monkeypatch.setattr("src.services.search_service.search_and_summarize", lambda *a: "天气：今天有雨")
    calls = []
    async def chat(messages, **kwargs):
        calls.append(deepcopy(messages))
        return "我查一下。[搜索:天气]" if len(calls) == 1 else "今天有雨。[情绪:开心]"
    async def stream(**kwargs):
        yield await chat(**kwargs)
    cm.api_client = NS(chat=chat, chat_stream=stream)
    async def run():
        if streaming:
            events = [event async for event in cm.get_ai_response_events(is_call_mode=False)]
            message = events[-1].message
            assert "今天有雨。" in "".join(e.text for e in events if e.kind == "sentence")
        else:
            message = await cm.get_ai_response()
        if cm._bg_tasks:
            await asyncio.gather(*cm._bg_tasks)
        return message
    message = asyncio.run(run())
    assert len(calls) == 2
    assert "天气：今天有雨" in calls[-1][-1]["content"]
    assert message.content == "今天有雨。"
    assert cm.storage.load_session("a").messages[-1].content == message.content
    assert memory.record_exchange.call_args.args[2] == message.content
    relationship.add_intimacy.assert_called_once()


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("fallback", ["empty", "unsupported"])
def test_failed_plain_fallback_is_not_started_twice(tmp_path, monkeypatch, streaming, fallback):
    cm = make_manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_run_post_reply_fanout", MagicMock())
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: True)
    monkeypatch.setattr("src.services.persona_self.PersonaSelf", lambda *a: object())
    monkeypatch.setattr("src.tools.spec.build_registry", lambda: _registry(
        *([] if fallback == "empty" else ["remind_me_at"])))
    attempts = []
    async def chat(**kwargs):
        attempts.append(True)
        raise RuntimeError("连接失败")
    async def stream(**kwargs):
        yield await chat(**kwargs)
    cm.api_client = NS(chat=chat, chat_stream=stream,
                       chat_tools=AsyncMock(return_value=_reply(unsupported="暂不支持")))
    async def run():
        if streaming:
            events = [event async for event in cm.get_ai_response_events()]
            return events[-1].message
        return await cm.get_ai_response()
    message = asyncio.run(run())
    assert attempts == [True]
    assert message.metadata["is_error"]
    cm._run_post_reply_fanout.assert_not_called()


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("second", ["纸船修理铺", ""])
def test_empty_completion_retries_once_before_commit(tmp_path, monkeypatch, streaming, second):
    cm = make_manager(tmp_path, monkeypatch)
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    monkeypatch.setattr(cm, "_run_post_reply_fanout", MagicMock())
    monkeypatch.setattr(cm, "_route_reply_outbound", MagicMock())
    chat = AsyncMock(side_effect=[second] if streaming else ["", second])

    async def stream(**kwargs):
        yield "  "

    cm.api_client = NS(chat=chat, chat_stream=stream)

    async def run():
        if streaming:
            events = [event async for event in cm.get_ai_response_events(is_call_mode=False)]
            return events[-1].message
        return await cm.get_ai_response()

    message = asyncio.run(run())
    assert chat.await_count == (1 if streaming else 2)
    assert cm._run_post_reply_fanout.call_count == int(bool(second))
    assert cm._route_reply_outbound.call_count == int(bool(second))
    if second:
        assert message.content == second
        assert message.metadata["postprocess_trace"]["retry_count"] == 1
    else:
        assert message.metadata["is_error"]
    assert all(m.content != "[AI回复为空]" for m in cm.storage.load_session("a").messages)


@pytest.mark.parametrize("streaming", [False, True])
def test_failed_save_prevents_success_fanout_and_outbound(tmp_path, monkeypatch, streaming):
    win = window(tmp_path, monkeypatch, stream=streaming)
    cm = win.chat_manager
    routed = MagicMock()
    monkeypatch.setattr(cm, "_route_reply_outbound", routed)
    monkeypatch.setattr(cm.storage, "add_message", lambda *a: False)
    async def chat(**kwargs):
        return "不能假装保存成功"
    async def stream(**kwargs):
        yield await chat(**kwargs)
    cm.api_client = NS(chat=chat, chat_stream=stream)
    async def run():
        win._handle_user_message("测试")
        await win._reply_request.task
        assert win._reply_request.state == "failed"
    asyncio.run(run())
    assert not [m for m in cm.current_session.messages if m.role == "assistant"]
    assert not [m for m in cm.storage.load_session("a").messages if m.role == "assistant"]
    routed.assert_not_called()
    cm._run_post_reply_fanout.assert_not_called()
    assert "保存失败" in win.chat_view.display_ai_response.call_args.args[0]


@pytest.mark.parametrize("target,flag", [("_route_reply_outbound", "outbound_failed"),
                                        ("_run_post_reply_fanout", "post_reply_failed")])
@pytest.mark.parametrize("streaming", [False, True])
def test_after_save_failure_does_not_replace_committed_reply(tmp_path, monkeypatch, target, flag, streaming):
    win = window(tmp_path, monkeypatch, stream=streaming)
    cm = win.chat_manager
    monkeypatch.setattr(cm, target, MagicMock(side_effect=RuntimeError("后续操作失败")))
    async def chat(**kwargs):
        return "正式回复。"
    async def stream(**kwargs):
        yield await chat(**kwargs)
    cm.api_client = NS(chat=chat, chat_stream=stream)
    async def run():
        win._handle_user_message("测试")
        await win._reply_request.task
        assert win._reply_request.state == "completed"
    asyncio.run(run())
    assert [m.content for m in cm.current_session.messages if m.role == "assistant"] == ["正式回复。"]
    assert [m.content for m in cm.storage.load_session("a").messages if m.role == "assistant"] == ["正式回复。"]
    assert cm.current_session.messages[-1].metadata[flag]
    win.chat_view.display_ai_response.assert_called_once_with("正式回复。")


@pytest.mark.parametrize("chunks,expected", [
    (["最", "后一班车走了"], "最后一班车走了"),
    (["你说得对。", "[情绪:开", "心]"], "你说得对。"),
    (["我在呢。", "如果您还有其他", "问题，请随时联系我。"], "我在呢。"),
    (["首先，", "等我。", "其次，", "别急。"], "等我。别急。"),
    (["你说得对。", "那就这样吧。"], "那就这样吧。"),
    (["先说一句。", "好耶！！"], "先说一句。好耶！！"),
    (["好了。", "[情绪:开心]", "又来一局。"], "好了。又来一局。"),
    pytest.param(["好。", "喵" * 900], "好。" + "喵" * 798, id="ceiling"),
])
def test_stream_speaks_processed_body_once(tmp_path, monkeypatch, chunks, expected):
    from src.services.de_ai_processor import DeAIPostProcessor
    cm, memory, *_ = manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_get_de_ai_processor", DeAIPostProcessor)
    routed = []
    monkeypatch.setattr(cm, "_route_reply_outbound", lambda text, *a: routed.append(text))

    async def stream(**kwargs):
        for part in chunks:
            yield part

    async def run():
        cm.api_client = NS(chat_stream=stream)
        events = [event async for event in cm.get_ai_response_events()]
        if cm._bg_tasks:
            await asyncio.gather(*cm._bg_tasks)
        return events

    events = asyncio.run(run())
    assert "".join(e.text for e in events if e.kind == "sentence") == expected
    assert events[-1].message.content == expected
    trace = events[-1].message.metadata["postprocess_trace"]
    assert trace["length_before"] == len("".join(chunks))
    assert trace["retry_count"] == 0
    assert cm.storage.load_session("a").messages[-1].content == expected
    assert routed == [expected]
    assert memory.record_exchange.call_count == 1
