"""候选稿不能成为历史、二次工具请求或第二条正式回复。"""
import asyncio
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.services.repetition_detector import RepetitionDetector
from test_reply_pipeline import manager
from test_tool_loop import _registry, _reply, _call


SAME = "没抢到票就算了，下回我陪你一起抢"
OTHER = "要不我们去看露天电影吧。"


@pytest.fixture
def turn(tmp_path, monkeypatch):
    cm, memory, *_ = manager(tmp_path, monkeypatch)
    detector = RepetitionDetector()
    monkeypatch.setattr(cm, "_get_rep_detector", lambda key: detector)
    monkeypatch.setattr(cm, "_route_reply_outbound", MagicMock())
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    monkeypatch.delenv("PURESIS_QUALITY_GATE", raising=False)
    cm.api_client = NS(chat=AsyncMock(return_value=SAME))
    return cm, memory, detector


@pytest.mark.parametrize("candidate,expected,failed", [
    (OTHER, OTHER, False), (SAME, SAME, True), (" ", SAME, True),
    (OSError("offline"), SAME, True), ("[搜索:不应执行]", SAME, True),
])
def test_pathological_repetition_triggers_one_retry(turn, candidate, expected, failed, tmp_path):
    cm, memory, detector = turn
    detector.check(SAME)
    cm.api_client.chat.side_effect = [SAME, candidate]
    result = asyncio.run(cm.get_ai_response())
    trace = result.metadata["postprocess_trace"]
    assert trace["retry_count"] == 1 and bool(trace.get("retry_failed")) == failed
    first, retry = cm.api_client.chat.await_args_list
    hint = "换一个开头，不要复用上一句的前五个字"
    assert hint not in first.kwargs["persona"].system_prompt
    assert retry.kwargs["persona"].system_prompt.endswith(hint)
    assert result.content == expected
    assert detector._history == [SAME, expected]
    assert [m.content for m in cm.storage.load_session("a").messages if m.role == "assistant"] == [expected]
    memory.record_exchange.assert_called_once()
    cm._route_reply_outbound.assert_called_once()
    record = (tmp_path / "quality.jsonl").read_text(encoding="utf8")
    assert json.loads(record)["retry_count"] == 1 and SAME not in record and OTHER not in record


@pytest.mark.parametrize("user,body", [
    ("再说一次？", SAME), ("可以原样复述吗", SAME), ("好", "知道啦"),
    ("我说错了，是周五", SAME), ("接着聊", "我们约好明天 19:30 在电影院门口等。"),
    ("继续", "我们约好下周四下午三点在电影院门口等。"),
])
def test_protect_intentional_repetition(turn, user, body):
    cm, _, detector = turn
    cm.add_user_message(user)
    detector.check(body)
    cm.api_client.chat.return_value = body
    assert asyncio.run(cm.get_ai_response()).content == body
    cm.api_client.chat.assert_awaited_once()


@pytest.mark.parametrize("same,total,logged", [(6, 10, False), (8, 10, True), (161, 201, True)])
def test_unrounded_thresholds(turn, tmp_path, same, total, logged):
    cm, _, detector = turn
    text = "".join(chr(0x4e20 + i) for i in range(total + 1))
    detector.check(text[:same + 1])
    cm.api_client.chat.return_value = text
    asyncio.run(cm.get_ai_response())
    assert cm.api_client.chat.await_count == 1 + int(same / total > .8)
    assert (tmp_path / "quality.jsonl").exists() == logged


def test_opening_is_three_consecutive_replies(turn, monkeypatch):
    cm, _, detector = turn
    detector.check("嗯，今天真冷。")
    assert not detector.check("哦，是那家餐厅呀。").get("opening_pattern")
    cm.api_client.chat.side_effect = ["啊，我好像把钥匙忘在家里了。", OTHER]
    assert asyncio.run(cm.get_ai_response()).content == OTHER
    detector.check("行")
    assert not detector.check("嗯，明天呢？").get("opening_pattern")
    monkeypatch.setenv("PURESIS_QUALITY_GATE", "0")
    detector.check(SAME)
    cm.api_client.chat = AsyncMock(return_value=SAME)
    asyncio.run(cm.get_ai_response())
    cm.api_client.chat.assert_awaited_once()


def test_spoken_text_not_retried(turn):
    cm, _, detector = turn
    detector.check(SAME + "。")

    async def stream(**kwargs):
        yield SAME + "。"

    async def run():
        cm.api_client.chat_stream = stream
        return [e async for e in cm.get_ai_response_events()]

    events = asyncio.run(run())
    assert "".join(e.text for e in events) == events[-1].message.content == SAME + "。"
    cm.api_client.chat.assert_not_awaited()


def test_tool_result_not_retried(turn, monkeypatch):
    cm, _, detector = turn
    detector.check(SAME)
    ran = []
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: True)
    monkeypatch.setattr("src.tools.spec.build_registry", lambda: _registry("remind_me_at", ran=ran))
    monkeypatch.setattr("src.services.persona_self.PersonaSelf", lambda *a: object())
    cm.api_client.chat_tools = AsyncMock(side_effect=[
        _reply(calls=[_call(args={"what": "吃饭"})]), _reply(SAME)])
    assert asyncio.run(cm.get_ai_response()).content == SAME
    assert len(ran) == 1
    cm.api_client.chat.assert_not_awaited()


def test_stop_during_retry_commits_nothing(turn):
    cm, memory, detector = turn
    detector.check(SAME)

    async def cancel():
        asyncio.current_task().cancel()
        try:
            await asyncio.sleep(0)
        except asyncio.CancelledError:
            return OTHER

    async def chat(**kwargs):
        return SAME if cm.api_client.chat.await_count == 1 else await cancel()

    cm.api_client.chat.side_effect = chat
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(cm.get_ai_response())
    assert detector._history == [SAME]
    memory.record_exchange.assert_not_called()
    cm._route_reply_outbound.assert_not_called()


def test_contact_scope_keeps_same_persona_histories_separate(tmp_path, monkeypatch):
    cm, *_ = manager(tmp_path, monkeypatch)
    monkeypatch.delattr(cm, "_get_rep_detector")
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    cm.api_client = NS(chat=AsyncMock(return_value=SAME))
    for cid in ("qq:11", "qq:22"):
        cm.set_current_contact(cid)
        asyncio.run(cm.get_ai_response())
    assert cm.api_client.chat.await_count == 2
    assert len(cm._rep_detectors) == 2


def test_unspoken_stream_publishes_only_revised_text(turn):
    cm, memory, detector = turn
    detector.check(SAME)

    async def stream(**kwargs):
        yield SAME

    async def run():
        cm.api_client.chat_stream = stream
        cm.api_client.chat.return_value = OTHER
        return [e async for e in cm.get_ai_response_events()]

    events = asyncio.run(run())
    assert "".join(e.text for e in events) == events[-1].message.content == OTHER
    cm.api_client.chat.assert_awaited_once()
    memory.record_exchange.assert_called_once()
