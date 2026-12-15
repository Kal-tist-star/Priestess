"""3E 只以合成输入驱动反馈，不使用真实模型或聊天记录。"""
import asyncio
from datetime import datetime, timedelta
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from src.services.quality_scorer import QualityScorer
from src.services.proactive_system import ProactiveSystem
from src.services.de_ai_processor import DeAIPostProcessor
from src.services.repetition_detector import RepetitionDetector


@pytest.fixture
def scorer(tmp_path, monkeypatch):
    monkeypatch.setattr("src.services.quality_scorer.data_root", lambda: tmp_path)
    monkeypatch.setattr("src.services.proactive_system.data_root", lambda: tmp_path)
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    monkeypatch.delenv("PURESIS_GOVERNANCE", raising=False)
    return QualityScorer("银狼")


def feed(scorer, n, *, repeated=0, scope=None, natural=.8, fit=.8, lengths=(20, 60),
         now=1000, proactive=None):
    for i in range(n):
        scorer.governance(scope, length=lengths[i % len(lengths)], repetitive=i < repeated,
                          naturalness=natural, persona_fit=fit, now=now, proactive=proactive)


def test_quality_governance_bounds(scorer, monkeypatch, tmp_path):
    initial = scorer.policy(None, now=1000)
    assert initial.action_threshold == .80 and initial.gap_base == 1800
    assert not initial.aggressive and not initial.short
    feed(scorer, 19, repeated=7, lengths=(160,), natural=.54, fit=.3)
    assert scorer.policy(None, now=1000) == initial
    feed(scorer, 1, lengths=(160,), natural=.54, fit=.3, scope="owner:银狼")
    active = scorer.policy(None, now=1000)
    assert active.action_threshold == .75 and active.short and active.aggressive
    assert scorer.policy("qq:123", now=1000) == initial
    assert QualityScorer("银狼").policy(None, now=1000) == initial
    row = json.loads((tmp_path / "quality.jsonl").read_text(encoding="utf8"))
    assert row["review_persona"] and row["kind"] == "governance"
    feed(scorer, 9)
    assert scorer.policy(None).short
    feed(scorer, 1)
    assert not scorer.policy(None).short and scorer.policy(None).aggressive
    feed(scorer, 10)
    assert scorer.policy(None) == initial
    feed(scorer, 20, repeated=20, natural=.1, lengths=(12,), scope="qq:123")
    assert scorer.policy("qq:123").aggressive
    monkeypatch.setenv("PURESIS_GOVERNANCE", "0")
    assert scorer.policy("qq:123") == initial


def test_exact_boundaries_and_low_variance(scorer):
    initial = scorer.policy()
    feed(scorer, 20, repeated=6, natural=.55, fit=.60, lengths=(140, 160))
    assert scorer.policy() == initial
    feed(scorer, 20, lengths=(140, 159))
    assert scorer.policy().short
    assert scorer.policy().action_threshold == .80


def test_strict_mode_preserves_quotes_code_and_spoken_prefix():
    text = "非常感谢您的提问。末班车已经走了。"
    normal = DeAIPostProcessor()
    strict = DeAIPostProcessor(aggressive=True)
    assert normal.process(text) == text
    assert strict.process(text) == "末班车已经走了。"
    assert not strict.can_speak_early(text)
    for body in ("非常感谢您的提问。", "「" + text + "」", text + "`one`", "最后一班车走了"):
        assert strict.process(body) == body
    assert normal.process(text) == text


def test_proactive_mature_receipts_and_expiry(scorer):
    tracker = ProactiveSystem("银狼")
    start = datetime(2026, 12, 1, 10)
    for i in range(7):
        t = start + timedelta(hours=i)
        ticket = {"delivery_id": str(i)}
        tracker.ack_proactive(ticket, sent_at=t)
        tracker.ack_proactive(ticket, sent_at=t)
    tracker.ack_proactive({"delivery_id": "g"}, owner=False, sent_at=t)
    assert tracker.response_sample(t + timedelta(minutes=9)) is None
    sample = tracker.response_sample(t + timedelta(minutes=11))
    assert sample[0] == 0
    feed(scorer, 20, proactive=lambda: sample)
    assert scorer.policy(now=1000).gap_base == 2700
    assert scorer.policy(now=87399).gap_base == 2700
    assert scorer.policy(now=87400).gap_base == 1800
    feed(scorer, 20, now=87500, proactive=lambda: sample)
    assert scorer.policy(now=87500).gap_base == 1800
    tracker.ack_proactive({"delivery_id": "8"}, sent_at=t + timedelta(hours=1))
    tracker.note_user_reply(t + timedelta(minutes=70))
    tracker.note_user_reply(t + timedelta(minutes=71))
    fresh = ProactiveSystem("银狼")
    assert fresh.response_sample(t + timedelta(minutes=75))[0] == 1 / 8


def test_style_flags_do_not_mark_last_train_as_slop(scorer):
    assert scorer._score_persona_fit("最后一班车走了") > scorer._score_persona_fit("最后，请您确认。")
    assert scorer._score_persona_fit("他首先想到的是我") >= .6
    assert scorer._score_naturalness("非常感谢您的提问。") < .55


def test_score_exchange_real_window_is_in_memory(scorer, tmp_path):
    for _ in range(20):
        scorer.score_exchange("不要记录这句话", "非常感谢您的提问。", scope="qq:private",
                              trace={"repetition_score": .9})
    assert scorer.policy("qq:private").aggressive
    assert scorer.policy("qq:private").action_threshold == .75
    assert not scorer.policy(None).aggressive
    for file in tmp_path.rglob("*.json*"):
        content = file.read_text(encoding="utf8")
        assert "qq:private" not in content and "不要记录" not in content and "提问" not in content
    assert QualityScorer("银狼").policy("qq:private").action_threshold == .8


def test_adjustments_reach_chat_and_return_to_normal(scorer, tmp_path, monkeypatch):
    from test_reply_pipeline import manager
    cm, *_ = manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_get_quality_scorer", lambda name: scorer)
    monkeypatch.setattr(cm, "_get_de_ai_processor", DeAIPostProcessor)
    detector = RepetitionDetector()
    monkeypatch.setattr(cm, "_get_rep_detector", lambda key: detector)
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    cm.add_user_message("今天阳光真好")
    candidate = "春夏秋冬梅兰竹菊衣食住行家常菜"
    detector.check(candidate[:12])
    feed(scorer, 20, repeated=8, natural=.3, lengths=(175,), scope="qq:1")
    cm.api_client = NS(chat=AsyncMock(side_effect=["非常感谢您的提问。" + candidate, "咱们出去走走吧"]))
    result = asyncio.run(cm.get_ai_response())
    assert result.content == "咱们出去走走吧"
    assert result.metadata["postprocess_trace"]["retry_count"] == 1
    assert "简短" in cm.api_client.chat.await_args_list[0].kwargs["messages"][-1]["content"]
    assert cm.api_client.chat.await_count == 2


def test_report_skips_historical_rows_without_style_fields(scorer):
    scorer._scores.append({"timestamp": datetime.now().isoformat(), "overall": .3})
    scorer.score_exchange("合成", "（抬头）雨停了。")
    scorer.score_exchange("合成", "你呢？")
    scorer.score_exchange("合成", "春" * 121)
    report = scorer.get_report()
    assert report["total_exchanges"] == 4
    assert report["style_sample_size"] == 3
    assert report["median_length"] == len("（抬头）雨停了。")
    assert report["parenthesis_rate"] == report["over_120_rate"] == report["you_question_rate"] == .333
    assert report["formal_openers"] == 0


def test_governance_reaches_behavior_and_proactive(scorer, tmp_path, monkeypatch):
    from test_reply_pipeline import manager
    from src.services.behavior_profile import proactive_gap_seconds
    from unittest.mock import MagicMock
    from time import monotonic

    cm, *_ = manager(tmp_path, monkeypatch)
    cm.set_current_contact(None)
    monkeypatch.setattr(cm, "_get_quality_scorer", lambda name: scorer)
    monkeypatch.setattr(cm, "_get_homeostasis", lambda name: NS(state=lambda: {}))
    mood = {"proactive": .1}
    monkeypatch.setattr(cm, "_get_mood_engine", lambda name: NS(get_modifiers=lambda: mood))
    monkeypatch.setattr(cm, "_get_personality_core", lambda name: None)
    tracker = MagicMock()
    monkeypatch.setattr(cm, "_get_proactive", lambda name: tracker)
    feed(scorer, 20, lengths=(170,), now=monotonic(), proactive=lambda: (.10, "s1"))
    profile = cm._get_behavior_profile("甲")
    assert profile.length_hint == "简短" and profile.gap_base == 2700
    cm.check_proactive()
    tracker.check.assert_not_called()  # 先验证主动倾向不足时，间隔调节不能越过静默门槛
    mood["proactive"] = .5
    profile = cm._get_behavior_profile("甲")
    cm.check_proactive()
    tracker.check.assert_called_once_with(min_gap_sec=proactive_gap_seconds(profile.proactive_bias, 2700))
    assert 900 <= tracker.check.call_args.kwargs["min_gap_sec"] <= 2700
    cm.set_current_contact("qq:other")
    assert cm._get_behavior_profile("甲").gap_base == 1800


def test_clean_retry_and_stale_receipts_dont_cause_adjustment(scorer):
    for _ in range(20):
        scorer.score_exchange("合成", "今天阳光真好。", trace={
            "repetition_score": .99, "retry_count": 1, "final_repetitive": False},
            proactive=lambda: (.15, "s1"))
    assert scorer.policy().action_threshold == .8
    assert scorer.policy().gap_base == 1800


@pytest.mark.parametrize("user", ["给我一句催稿文案，只给成稿。", "请原样复述这段文字。", "详细说说步骤。"])
def test_adjustment_respects_direct_requests(user, scorer, tmp_path, monkeypatch):
    from test_reply_pipeline import manager
    cm, *_ = manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_get_quality_scorer", lambda name: scorer)
    monkeypatch.setattr(cm, "_get_de_ai_processor", DeAIPostProcessor)
    monkeypatch.setattr("src.tools.spec.tools_enabled", lambda: False)
    cm.add_user_message(user)
    feed(scorer, 20, natural=.3, lengths=(175,), scope="qq:1")
    body = "非常感谢您的提问。请确认收件地址。"
    cm.api_client = NS(chat=AsyncMock(return_value=body))
    result = asyncio.run(cm.get_ai_response())
    assert result.content == body
    assert "这轮闲聊可以简短些" not in cm.api_client.chat.await_args.kwargs["messages"][-1]["content"]
