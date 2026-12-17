"""真实生成方法 + 假模型：跨 await 的会话/联系人/界面归属。"""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from src.core.chat_manager import ChatManager
from src.models.chat_message import ChatSession, ChatMessage
from src.services.emotion_analyzer import EmotionAnalyzer
from src.services.storage_service import StorageService


def make_manager(tmp_path, monkeypatch):
    persona = NS(name="甲", temperature=0.7, max_tokens=1000,
                 get_system_prompt=lambda **k: "甲角色提示")
    cfg = NS(config=NS(default_provider="fake", max_history=20))
    cm = ChatManager(NS(), NS(get_persona=lambda name: persona), cfg,
                     storage=StorageService(str(tmp_path / "chat.db")))
    for name in ("_get_emotion_tracker", "_get_relationship", "_get_episodic",
                 "_get_user_profile", "_get_topic_chain", "_get_rhythm_analyzer",
                 "_get_personality_core", "_get_conversation_mode",
                 "_get_inner_monologue", "_get_rep_detector"):
        monkeypatch.setattr(cm, name, MagicMock(return_value=MagicMock()))
    monkeypatch.setattr(cm, "_get_memory", lambda: None)
    monkeypatch.setattr(cm, "_get_emotion_analyzer", lambda: EmotionAnalyzer())
    monkeypatch.setattr(cm, "_get_mood_engine", lambda name: NS(mood="calm", update=lambda *a: None))
    monkeypatch.setattr(cm, "_get_proactive", lambda name: NS(should_reply=lambda *a: True))
    monkeypatch.setattr(cm, "_get_de_ai_processor", lambda: NS(process=lambda text, **k: text))
    monkeypatch.setattr(cm, "_get_briefing", lambda name: NS(
        should_show_briefing=lambda: False, update_last_chat_time=lambda: None))
    monkeypatch.setattr(cm, "_build_full_system_prompt", lambda *a, **k: "提示")
    monkeypatch.setattr(cm, "_fit_context", lambda messages, *a: messages)
    monkeypatch.setattr(cm, "_estimate_interaction_quality", lambda *a: 0.5)
    monkeypatch.setattr(cm, "_note_sticker_usage", lambda *a: None)
    monkeypatch.setattr(cm, "_maybe_update_session_title", lambda: None)
    monkeypatch.setattr("src.core.chat_manager._proactive_search", lambda *a: "")
    cm.current_session = ChatSession(id="a", title="甲", persona_id="甲")
    cm.current_session.add_message(ChatMessage(role="user", content="请回复"))
    cm.set_current_contact("qq:1", speaker={"sender_id": "qq:1"})
    cm.storage.save_session(cm.current_session)
    return cm


@pytest.mark.parametrize(("user_text", "includes_clock", "expected_hint"), [
    ("已经凌晨三点了，方案还是被退。我只想吐槽，先别分析。", False, "第一句接住"),
    ("给我一句今天能改的开头。", True, "只发那一句成稿"),
])
def test_last_message_carries_current_conversation_intent(
        tmp_path, monkeypatch, user_text, includes_clock, expected_hint):
    cm = make_manager(tmp_path, monkeypatch)
    cm.add_user_message(user_text)
    monkeypatch.setattr(cm, "_run_post_reply_fanout", MagicMock())
    sent = []

    async def capture(_, persona, messages, **kwargs):
        sent.append(messages[-1]["content"])
        return "收到。"

    monkeypatch.setattr("src.core.tool_reply.reply_with_tools", capture)
    reply = asyncio.run(cm.get_ai_response())
    assert reply.content == "收到。"
    assert len(sent) == 1 and sent[0].startswith(user_text)
    assert ("\n\n[此刻" in sent[0]) is includes_clock
    assert expected_hint in sent[0]


@pytest.mark.parametrize(("query", "ids", "expected"), [
    ("我的对接人现在是谁", [1], True),
    ("还记得我家猫的名字吗？", [1], True),
    ("我的对接人现在是谁？", [], False),
    ("我现在下班了，今天好累。", [1], False),
])
def test_memory_question_hint_is_scoped(tmp_path, monkeypatch, query, ids, expected):
    cm = make_manager(tmp_path, monkeypatch)
    cm.add_user_message(query)
    sent = []

    def build(*args, reply_evidence, **kwargs):
        reply_evidence["memory_ids"] = ids
        return "提示"

    async def capture(_, persona, messages, **kwargs):
        sent.append(messages[-1]["content"])
        return "收到。"

    monkeypatch.setattr(cm, "_build_full_system_prompt", build)
    monkeypatch.setattr(cm, "_run_post_reply_fanout", MagicMock())
    monkeypatch.setattr("src.core.tool_reply.reply_with_tools", capture)
    asyncio.run(cm.get_ai_response())
    assert len(sent) == 1 and ("按本人最后确认" in sent[0]) is expected


@pytest.mark.parametrize("stream", [False, True])
def test_reply_keeps_original_session_and_contact(tmp_path, monkeypatch, stream):
    cm = make_manager(tmp_path, monkeypatch)
    original = cm.current_session
    other = ChatSession(id="b", title="乙", persona_id="乙")
    cm.storage.save_session(other)
    routed, background = [], []
    monkeypatch.setattr(cm, "_route_reply_outbound", lambda *a: routed.append(cm._current_contact_id))

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        async def delayed(*a, **k):
            entered.set()
            await release.wait()
            assert cm._current_speaker_meta["sender_id"] == "qq:1"
            return "这是甲的回复。"
        async def delayed_stream(*a, **k):
            yield await delayed()
        async def child():
            await asyncio.sleep(0)
            background.append(cm.current_session.id)
        def fanout(**kwargs):
            cm._spawn(child())
        monkeypatch.setattr(cm, "_run_post_reply_fanout", fanout)
        monkeypatch.setattr("src.core.tool_reply.reply_with_tools", delayed)
        cm.api_client.chat_stream = delayed_stream
        async def consume():
            async for _ in cm.get_ai_response_stream():
                # yield 必须把上下文归还给消费者，而不是把 GUI 强制切回甲。
                assert cm.current_session is other
        task = asyncio.create_task(consume() if stream else cm.get_ai_response())
        await asyncio.wait_for(entered.wait(), 3)
        cm.current_session = other
        cm.set_current_contact("qq:2", speaker={"sender_id": "qq:2"})
        release.set()
        await task
        if cm._bg_tasks:
            await asyncio.gather(*cm._bg_tasks)
        assert cm.current_session is other
        assert cm._current_contact_id == "qq:2"
    asyncio.run(run())
    assert [m.role for m in original.messages] == ["user", "assistant"]
    assert other.messages == []
    assert routed == ["qq:1"]
    assert cm.storage.load_session("a").messages[-1].content == "这是甲的回复。"
    assert not cm.storage.load_session("b").messages
    assert background == ["a"]


def test_cancelled_reply_releases_task_context(tmp_path, monkeypatch):
    cm = make_manager(tmp_path, monkeypatch)
    async def run():
        entered = asyncio.Event()
        async def blocked(*a, **k):
            entered.set()
            await asyncio.Future()
        monkeypatch.setattr("src.core.tool_reply.reply_with_tools", blocked)
        task = asyncio.create_task(cm.get_ai_response())
        await entered.wait()
        other = ChatSession(id="b", title="乙", persona_id="乙")
        cm.current_session = other
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cm.current_session is other
    asyncio.run(run())


@pytest.mark.parametrize("image", [False, True])
def test_gui_does_not_display_reply_in_new_session(tmp_path, monkeypatch, image):
    from src.gui.message_flow import MessageFlowMixin
    cm = make_manager(tmp_path, monkeypatch)
    win = MessageFlowMixin()
    win.chat_manager = cm
    win.chat_view = MagicMock()
    win.config_manager = NS(config=NS(tts_enabled=False))
    win._maybe_speak = MagicMock()
    win._update_pet_emotion = MagicMock()
    monkeypatch.setattr("src.services.vision_service.describe_image_base64", lambda *a: "图片")
    async def reply():
        cm.current_session = ChatSession(id="b", title="乙", persona_id="乙")
        return ChatMessage(role="assistant", content="甲的回复")
    monkeypatch.setattr(cm, "get_ai_response", reply)
    asyncio.run(win._async_handle_image_message("图片", "fake") if image
                else win._async_handle_message("测试"))
    win.chat_view.display_ai_response.assert_not_called()
    win._maybe_speak.assert_not_called()


def test_stream_gui_does_not_speak_or_display_in_new_session(tmp_path, monkeypatch):
    from src.gui.message_flow import MessageFlowMixin
    cm = make_manager(tmp_path, monkeypatch)
    win = MessageFlowMixin()
    win.chat_manager = cm
    win.chat_view = MagicMock()
    win.voice_service = MagicMock()
    async def stream(**kwargs):
        cm.current_session = ChatSession(id="b", title="乙", persona_id="乙")
        from src.core.reply_generation import ReplyEvent
        yield ReplyEvent("sentence", text="甲的回复")
        yield ReplyEvent("completed", message=ChatMessage(role="assistant", content="甲的回复"))
    monkeypatch.setattr(cm, "get_ai_response_events", stream)
    asyncio.run(win._async_handle_message_stream("测试"))
    win.chat_view.display_ai_response.assert_not_called()
    win.voice_service.speak_stream_sentence.assert_not_called()
    win.voice_service.speak_stream_end.assert_called_once()
