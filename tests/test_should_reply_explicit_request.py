"""明确请求不能被静默——门禁（2026-12-10）

`should_reply` 原本只有 `len(message) > 10` 才保底必回，
于是「帮我扔个骰子」（6 字）实测 15% 概率不回。
她要骰子你就得扔，回错了都比不回强。

这一组用例锁三件事：
1. 明确请求 100% 回（抽查 200 次全 True，因为概率分支在它后面）
2. 话题终结词（嗯/哦/好）仍然可以静默 —— 修的是"失职"，不是"性格"
3. 信号词表与实现同源（断言用的是类的 _REQUEST_MARKERS，不是抄一份）
"""
from __future__ import annotations

import pytest

from src.services.proactive_system import ProactiveSystem

# 只测判断方法，不碰它的定时器/持久化：用 __new__ 绕过 __init__。
@pytest.fixture()
def ps() -> ProactiveSystem:
    return ProactiveSystem.__new__(ProactiveSystem)


@pytest.mark.parametrize(
    "message",
    [
        "帮我扔个骰子",
        "给我查一下明天天气",
        "写个藏头诗",
        "搜一下量子纠缠",
        "算一下 3 的阶乘",
        "帮我翻译这句",
        "来，骂我",
        "夸夸我",
        "抱抱",
        "说句好听的",
    ],
)
def test_explicit_request_is_detected(ps: ProactiveSystem, message: str) -> None:
    assert ps._is_explicit_request(message) is True


@pytest.mark.parametrize(
    "message",
    [
        "嗯",
        "哦",
        "好吧",
        "知道了",
        "今天好累啊",
        "我觉得我比你聪明",
        "",
        "   ",
    ],
)
def test_non_request_is_not_flagged(ps: ProactiveSystem, message: str) -> None:
    """寒暄/陈述不能被当成请求，否则静默机制就整个失效了。"""
    assert ps._is_explicit_request(message) is False


def test_explicit_request_never_goes_silent(ps: ProactiveSystem) -> None:
    """明确请求必须 100% 回。

    跑 200 次而不是 1 次：`should_reply` 的静默是概率分支，
    单次调用测不到 —— 这正是当初 140 轮压测没发现问题的原因。
    """
    for message in ("帮我扔个骰子", "来，骂我", "写个藏头诗", "给我查一下明天天气"):
        for _ in range(200):
            assert ps.should_reply(message, "annoyed") is True, message


def test_conversation_ender_can_still_go_silent(ps: ProactiveSystem) -> None:
    """修的是失职，不是性格：聊死的时候她还是可以不理你。"""
    silent = sum(1 for _ in range(200) if not ps.should_reply("嗯", "calm"))
    assert 0 < silent < 200


def test_request_markers_are_not_empty_and_lowercase_safe(ps: ProactiveSystem) -> None:
    """词表本身要非空且全是字符串 —— 空串进表会让判断恒真。"""
    assert ProactiveSystem._REQUEST_MARKERS
    assert all(isinstance(m, str) and m.strip() for m in ProactiveSystem._REQUEST_MARKERS)


@pytest.mark.parametrize("text", ["我也想吃。","下班了","我来啦😂","1","42","？","  ","","\u200d","\ufe0f","🙃A","[图片]","[sticker:ok]我来了"])
def test_non_emoji_text_is_not_a_sticker(ps, text):
    assert not ps._is_just_emoji(text)


@pytest.mark.parametrize("text", ["😂","❤️","👍🏽","🐟", "👩‍💻", "👨‍👩‍👧‍👦", "🇨🇳", "1️⃣", "☀️ 🐱", "[sticker:smug]", "[表情包:得意]"])
def test_emoji_sequences_are_eligible(ps, text):
    assert ps._is_just_emoji(text)


def test_silence_is_bounded_per_contact_and_reset_on_forced_reply(ps, monkeypatch):
    monkeypatch.setattr("src.services.proactive_system.random.random", lambda: 0)
    assert not ps.should_reply("嗯", "calm", "A")
    assert not ps.should_reply("嗯", "calm", "A")
    assert not ps.should_reply("嗯", "calm", "B")
    assert ps.should_reply("嗯", "calm", "A")
    assert not ps.should_reply("嗯", "calm", "B")
    assert ps.should_reply("接着聊", "cold", "B", True)
    assert not ps.should_reply("嗯", "calm", "B")
    assert [ps.should_reply("行", "calm", "C", False) for _ in range(3)] == [False, False, True]


def test_silence_uses_one_draw_and_never_swallows_requests(ps, monkeypatch):
    from unittest.mock import Mock
    draw = Mock(return_value=.09)
    monkeypatch.setattr("src.services.proactive_system.random.random", draw)
    assert not ps.should_reply("拜拜", "cold")
    assert draw.call_count == 1
    draw.return_value = 0
    for msg in ("我说过的那个", "上次提过的", "你还记得", "帮我写一段", "把这段润色得更口语化", "你在吗", "我有点撑不住了"):
        assert ps.should_reply(msg, "annoyed"), msg
    assert draw.call_count == 1
    assert ps.should_reply("我也想吃。")
