"""同一份正文的展示节奏、QQ 审批与停止边界。"""
import asyncio
from datetime import datetime, timedelta
from math import log2
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.reply_generation import segment_plan, pacing_context
from src.models.chat_message import ChatMessage, ChatSession
from src.services.qq_sender import QqReplySink, QqSender
from src.services.outbox import STATUS_PENDING, STATUS_APPROVED, STATUS_SENT
from src.services.contact_registry import ContactRegistry
from test_outbox import storage, box, FakeSettings, FakeBridge
from test_reply_requests import window, chat, qapp

LONG = "春" * 20 + "\n" + "夏" * 60 + "　" + "秋" * 60 + "\n" + "冬" * 30
PACE = {"rhythm": None, "intent": "chat"}


@pytest.fixture(autouse=True)
def typing(monkeypatch):
    monkeypatch.delenv("PURESIS_TYPING", raising=False)


def test_long_reply_segments_with_log_delay(monkeypatch):
    parts = ["春" * 20, "夏" * 60, "秋" * 60, "冬" * 30]
    slow = segment_plan(LONG, **PACE)
    assert [text for text, _ in slow] == parts
    third = round(2500 * (1 + .35 * log2(3)))
    assert [ms for _, ms in slow] == [0, 1620, third, 6000 - 1620 - third]
    assert segment_plan(LONG, 5, "chat") == slow
    assert segment_plan(LONG, 4.99, "chat")[1][1] == 972
    monkeypatch.setenv("PURESIS_TYPING", "0")
    assert all(ms == 0 for _, ms in segment_plan(LONG, **PACE))


@pytest.mark.parametrize("text", ["甲" * 121, "走吧。" * 120, "喵" * 800, "下雨了。\n" * 48])
def test_long_reply_not_truncated_but_segmented(text):
    plan = segment_plan(text, **PACE)
    assert 2 <= len(plan) <= 4
    assert "".join(s for s, _ in plan).replace("\n", "") == text.replace("\n", "")
    assert sum(d for _, d in plan) <= 6000


@pytest.mark.parametrize("text,intent", [
    ("甲\n乙", "chat"), ("甲" * 120, "chat"), ("~~~\n" + LONG + "~~~", "chat"),
    ("三引号\n```\n" + LONG + "```", "chat"), ("  - " + LONG, "chat"),
    ("正文\n1. " + LONG, "chat"), (LONG, "ask"),
])
def test_single_bubble_for_short_and_structured(text, intent, box, storage):
    assert segment_plan(text, None, intent) == [(text, 0)]
    sink = QqReplySink(box, ContactRegistry(storage), "甲")
    sink.submit_reply("qq:123", text, pacing=dict(PACE, intent=intent))
    assert [r["payload"]["text"] for r in box.list()] == [text.strip()]


@pytest.mark.parametrize("phrase", ["详细", "步骤", "列一下", "展开说"])
def test_requested_detail_and_recent_three_gaps(phrase):
    start = datetime.now()
    messages = [ChatMessage("user", "好", timestamp=start + timedelta(seconds=i))
                for i in [0, 90, 92, 94, 96]]
    assert pacing_context(messages, "好", "chat")["rhythm"] == 2
    assert pacing_context(messages[:3], "好", "chat")["rhythm"] is None
    assert segment_plan(LONG, **pacing_context(messages, phrase, "chat")) == [(LONG, 0)]


@pytest.mark.parametrize("action", ["complete", "switch", "cancel"])
def test_desktop_only_commits_one_reply(action, tmp_path, monkeypatch):
    win = window(tmp_path, monkeypatch)
    cm = win.chat_manager
    monkeypatch.setattr("src.core.tool_reply.reply_with_tools", AsyncMock(return_value=LONG))
    route = MagicMock()
    monkeypatch.setattr(cm, "_route_reply_outbound", route)
    waits = []

    async def wait(seconds):
        waits.append(seconds)
        if action == "switch":
            cm.current_session = ChatSession(id="other", title="乙", persona_id="乙")
        elif action == "cancel":
            raise asyncio.CancelledError

    async def run():
        cm.add_user_message("今天阳光真好")
        response = await cm.get_ai_response()
        monkeypatch.setattr("asyncio.sleep", wait)
        await win._display_reply(response, cm.current_session)

    if action == "cancel":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(run())
    else:
        asyncio.run(run())
    displayed = [c.args[0] for c in win.chat_view.display_ai_response.call_args_list]
    plan = segment_plan(LONG, **PACE)
    assert displayed == [s for s, _ in plan][:4 if action == "complete" else 1]
    if action == "complete":
        assert waits == [ms / 1000 for _, ms in plan[1:]]
        win._maybe_speak.assert_called_once_with(LONG)
    assert [m.content for m in cm.storage.load_session("a").messages if m.role == "assistant"] == [LONG]
    route.assert_called_once()
    cm._run_post_reply_fanout.assert_called_once()


def test_qq_approved_pacing_and_cancel_before_send(storage, box, monkeypatch):
    sink = QqReplySink(box, ContactRegistry(storage), "甲")
    bridge = FakeBridge()
    sender = QqSender(bridge, box, FakeSettings())
    sink.submit_reply("qq:123", LONG, pacing=PACE)
    rows = box.list(STATUS_PENDING)
    plan = segment_plan(LONG, **PACE)
    assert [r["payload"]["text"] for r in rows] == [s for s, _ in plan]
    for row in rows:
        box.approve(row["id"], "test")
    waits = []

    async def wait(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            raise asyncio.CancelledError

    monkeypatch.setattr("asyncio.sleep", wait)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sender.send_approved())
    assert len(bridge.calls) == box.count(STATUS_SENT) == 1
    assert box.count(STATUS_APPROVED) == 3
    asyncio.run(sender.send_approved())
    assert len(bridge.calls) == box.count(STATUS_SENT) == 4
    assert waits[1:] == [ms / 1000 for _, ms in plan[1:]]


def test_qq_scrubs_before_splitting(storage, box):
    text = "甲" * 116 + "13812345678" + "乙" * 115
    sink = QqReplySink(box, ContactRegistry(storage), "甲")
    sink.submit_reply("qq:123", text, pacing=PACE)
    rows = box.list()
    assert len(rows) > 1 and "手机号" in rows[0]["scrub_hits"]
    assert "13812345678" not in "".join(row["payload"]["text"] for row in rows)


@pytest.mark.parametrize("owner", [True, False])
def test_owner_echo_and_voice_fallback_keep_pacing(owner, storage, box, monkeypatch):
    from test_qq_voice import _FakeCM, _settings, QqResponder
    cm = _FakeCM(storage, reply=LONG)
    cm.mood.valence = .9
    monkeypatch.setattr("src.services.qq_responder.is_available", lambda: not owner)
    synthesis = MagicMock(return_value=None)
    monkeypatch.setattr("src.services.qq_responder.synthesize_text", synthesis)
    original = cm.get_ai_response

    async def generate():
        result = await original()
        result.metadata["pacing"] = PACE
        return result

    cm.get_ai_response = generate
    responder = QqResponder(_settings(), cm)
    target = "owner:银狼" if owner else "qq:20001"
    asyncio.run(responder.handle({"text": "在吗", "is_group": False}, target))
    assert synthesis.call_count == int(not owner)
    assert [r["payload"]["text"] for r in box.list()] == [s for s, _ in segment_plan(LONG, **PACE)]


def test_real_bubbles_share_formal_source(chat):
    from PyQt6.QtWidgets import QWidget
    session = ChatSession(id="a", title="甲", persona_id="银狼")
    chat.chat_manager.current_session = session
    reply = ChatMessage("assistant", LONG)
    session.add_message(reply)
    for piece, _ in segment_plan(LONG, **PACE):
        chat.display_ai_response(piece, source=reply)
    bubbles = [w for w in chat.findChildren(QWidget) if hasattr(w, "_source_content")]
    assert len(bubbles) == 4
    assert all(w._source_time == reply.timestamp and w._source_content == LONG for w in bubbles)
    assert {w._msg_content for w in bubbles} == {piece for piece, _ in segment_plan(LONG, **PACE)}
