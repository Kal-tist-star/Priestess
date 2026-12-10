# -*- coding: utf-8 -*-
"""小游戏门禁（2026-12-10）

游戏和别的工具不一样：它们**有状态**，而且状态会串。
这里守的是最容易出事的几件事：

1. **按群隔离** —— A 群的猜数字被 B 群问一句就报出答案，是最丢人的那种 bug。
2. **一局只有一局** —— 重复 start 不能把已经猜了一半的局冲掉。
3. **不能替玩家算** —— 报错了就是报错，工具不许"温柔地"把答案说出去。
4. **过期会作废** —— 30 分钟没人动就该没了，而不是永远挂在那。
"""

from __future__ import annotations

import asyncio
import time

import pytest

from src.tools import builtin_games as G
from src.tools.spec import ToolContext, build_registry

GAMES = ("guess_number", "bomb_game", "idiom_chain", "wordle", "blackjack")


def _run(coro):
    return asyncio.run(coro)


def _ctx(gid: str = "1001", uid: str = "2002") -> ToolContext:
    return ToolContext(contact_id=f"qq:group:{gid}:{uid}", is_group=True,
                       persona_name="普瑞赛斯")


def _spec(name: str):
    return build_registry().get(name)


@pytest.fixture(autouse=True)
def _clean_rooms():
    G._ROOMS.clear()
    yield
    G._ROOMS.clear()


# ── 注册 ────────────────────────────────────────────────────


def test_games_registered():
    reg = build_registry()
    for name in GAMES:
        assert name in reg.names(), f"{name} 没注册"
        spec = reg.get(name)
        assert spec.group == "qq" and spec.danger == "safe"
        assert asyncio.iscoroutinefunction(spec.handler)


# ── 猜数字 ──────────────────────────────────────────────────


def test_guess_number_full_round():
    ctx = _ctx()
    res = _run(G._guess_number({"action": "start", "upper": 10}, ctx))
    assert res.ok and "1 到 10" in res.text

    target = G._ROOMS[G._key(ctx, "guess")]["target"]
    res = _run(G._guess_number({"action": "play", "number": target}, ctx))
    assert "对了" in res.text, res.text
    assert G._get(ctx, "guess") is None


def test_guess_number_hints_direction():
    ctx = _ctx()
    _run(G._guess_number({"action": "start", "upper": 100}, ctx))
    target = G._ROOMS[G._key(ctx, "guess")]["target"]
    low = max(1, target - 5)
    if low != target:
        res = _run(G._guess_number({"action": "play", "number": low}, ctx))
        assert "小了" in res.text


def test_guess_number_isolated_per_group():
    a, b = _ctx("1001"), _ctx("2002")
    _run(G._guess_number({"action": "start", "upper": 100}, a))
    res = _run(G._guess_number({"action": "play", "number": 50}, b))
    assert res.ok is False, "B 群不该能看到 A 群的局"


def test_guess_number_double_start_refused():
    ctx = _ctx()
    _run(G._guess_number({"action": "start"}, ctx))
    target = G._ROOMS[G._key(ctx, "guess")]["target"]
    res = _run(G._guess_number({"action": "start"}, ctx))
    assert res.ok is False, "重复开局不该冲掉进行中的局"
    assert G._ROOMS[G._key(ctx, "guess")]["target"] == target


def test_guess_number_stop_clears():
    ctx = _ctx()
    _run(G._guess_number({"action": "start"}, ctx))
    _run(G._guess_number({"action": "stop"}, ctx))
    assert G._get(ctx, "guess") is None


# ── 数字炸弹 ────────────────────────────────────────────────


def test_bomb_range_shrinks():
    ctx = _ctx()
    _run(G._bomb_game({"action": "start"}, ctx))
    room = G._ROOMS[G._key(ctx, "bomb")]
    target = room["target"]
    probe = 1 if target > 1 else 100
    res = _run(G._bomb_game({"action": "play", "number": probe}, ctx))
    room = G._ROOMS[G._key(ctx, "bomb")]
    if probe < target:
        assert room["lo"] == probe + 1
    else:
        assert room["hi"] == probe - 1
    assert res.ok


def test_bomb_out_of_range_rejected():
    ctx = _ctx()
    _run(G._bomb_game({"action": "start"}, ctx))
    res = _run(G._bomb_game({"action": "play", "number": 500}, ctx))
    assert res.ok is False


def test_bomb_boom_ends_room():
    ctx = _ctx()
    _run(G._bomb_game({"action": "start"}, ctx))
    target = G._ROOMS[G._key(ctx, "bomb")]["target"]
    res = _run(G._bomb_game({"action": "play", "number": target}, ctx))
    assert "炸了" in res.text
    assert G._get(ctx, "bomb") is None


# ── 成语接龙 ────────────────────────────────────────────────


def test_idiom_start_gives_a_word():
    ctx = _ctx()
    res = _run(G._idiom_chain({"action": "start"}, ctx))
    assert res.ok
    room = G._ROOMS[G._key(ctx, "idiom")]
    assert room["last"] in G.C.IDIOM_SET
    assert room["last"][-1] in res.text


def test_idiom_rejects_fabricated_word():
    ctx = _ctx()
    _run(G._idiom_chain({"action": "start"}, ctx))
    res = _run(G._idiom_chain({"action": "play", "word": "胡编乱造词"}, ctx))
    assert res.ok is False, "编的词必须被拒"


def test_idiom_rejects_wrong_head():
    ctx = _ctx()
    _run(G._idiom_chain({"action": "start"}, ctx))
    last = G._ROOMS[G._key(ctx, "idiom")]["last"]
    wrong = next(w for w in G.C.IDIOMS if w[0] != last[-1])
    res = _run(G._idiom_chain({"action": "play", "word": wrong}, ctx))
    assert res.ok is False
    assert "接不上" in res.text


def test_idiom_accepts_valid_and_replies():
    ctx = _ctx()
    _run(G._idiom_chain({"action": "start"}, ctx))
    last = G._ROOMS[G._key(ctx, "idiom")]["last"]
    candidates = [w for w in G.C.IDIOM_BY_HEAD.get(last[-1], ()) if w != last]
    if not candidates:
        pytest.skip("这个尾字接不上，换一天再测")
    res = _run(G._idiom_chain({"action": "play", "word": candidates[0]}, ctx))
    assert res.ok and "我接" in res.text


def test_idiom_no_repeat():
    ctx = _ctx()
    _run(G._idiom_chain({"action": "start"}, ctx))
    last = G._ROOMS[G._key(ctx, "idiom")]["last"]
    res = _run(G._idiom_chain({"action": "play", "word": last}, ctx))
    assert res.ok is False


# ── Wordle ──────────────────────────────────────────────────


def test_wordle_feedback_exact():
    assert G._wordle_feedback("apple", "apple") == "🟩🟩🟩🟩🟩"


def test_wordle_feedback_counts_letters_correctly():
    """答 apple，猜 pleap —— 每个字母都出现一次，不能全给绿。"""
    marks = G._wordle_feedback("pleap", "apple")
    assert marks.count("🟩") == 0


def test_wordle_full_win():
    ctx = _ctx()
    _run(G._wordle({"action": "start"}, ctx))
    answer = G._ROOMS[G._key(ctx, "wordle")]["answer"].lower()
    res = _run(G._wordle({"action": "play", "word": answer}, ctx))
    assert "对了" in res.text
    assert G._get(ctx, "wordle") is None


def test_wordle_rejects_bad_input():
    ctx = _ctx()
    _run(G._wordle({"action": "start"}, ctx))
    for bad in ("abc", "abcdef", "hello world", "汉语"):
        assert _run(G._wordle({"action": "play", "word": bad}, ctx)).ok is False


def test_wordle_six_tries_then_lose():
    ctx = _ctx()
    _run(G._wordle({"action": "start"}, ctx))
    answer = G._ROOMS[G._key(ctx, "wordle")]["answer"].lower()
    wrong = next(w for w in G.C.WORDS5 if w != answer)
    last = None
    for _ in range(6):
        last = _run(G._wordle({"action": "play", "word": wrong}, ctx))
    assert "答案是" in last.text
    assert G._get(ctx, "wordle") is None


# ── 21 点 ───────────────────────────────────────────────────


def test_blackjack_deal_has_cards():
    ctx = _ctx()
    res = _run(G._blackjack({"action": "start"}, ctx))
    assert res.ok
    room = G._ROOMS.get(G._key(ctx, "bj"))
    if room is not None:   # 天胡会直接收局
        assert len(room["player"]) == 2
        assert len(room["dealer"]) == 1


def test_blackjack_hit_can_bust():
    ctx = _ctx()
    _run(G._blackjack({"action": "start"}, ctx))
    room = G._ROOMS.get(G._key(ctx, "bj"))
    if room is None:
        pytest.skip("开局就天胡")
    # 一直要牌，必然会爆或收局
    for _ in range(20):
        res = _run(G._blackjack({"action": "hit"}, ctx))
        if not res.ok or "爆了" in res.text:
            break
        if G._get(ctx, "bj") is None:
            break
    assert res.text


def test_blackjack_stand_resolves():
    ctx = _ctx()
    _run(G._blackjack({"action": "start"}, ctx))
    if G._get(ctx, "bj") is None:
        pytest.skip("开局就天胡")
    res = _run(G._blackjack({"action": "stand"}, ctx))
    assert res.ok
    assert any(w in res.text for w in ("赢", "我的", "平手"))
    assert G._get(ctx, "bj") is None


def test_hand_value_aces():
    assert G._hand_value([("A♠", 1), ("K♥", 10)]) == 21
    assert G._hand_value([("A♠", 1), ("5♥", 5), ("9♣", 9)]) == 15
    assert G._hand_value([("A♠", 1), ("A♥", 1), ("9♣", 9)]) == 21


# ── 过期与拒绝 ──────────────────────────────────────────────


def test_room_expires():
    ctx = _ctx()
    _run(G._guess_number({"action": "start"}, ctx))
    key = G._key(ctx, "guess")
    G._ROOMS[key]["ts"] = time.time() - G._TTL - 5
    assert G._get(ctx, "guess") is None


def test_playing_without_room_fails_softly():
    ctx = _ctx()
    for name in ("guess_number", "bomb_game", "idiom_chain", "wordle", "blackjack"):
        handler = {"guess_number": G._guess_number, "bomb_game": G._bomb_game,
                   "idiom_chain": G._idiom_chain, "wordle": G._wordle,
                   "blackjack": G._blackjack}[name]
        action = "stand" if name == "blackjack" else "play"
        res = _run(handler({"action": action, "number": 5, "word": "apple"}, ctx))
        assert isinstance(res.ok, bool), f"{name} 没返回 ToolResult"


def test_cross_kind_isolation():
    """同一个群可以同时开猜数字和炸弹，互不覆盖。"""
    ctx = _ctx()
    _run(G._guess_number({"action": "start"}, ctx))
    _run(G._bomb_game({"action": "start"}, ctx))
    assert G._get(ctx, "guess") is not None
    assert G._get(ctx, "bomb") is not None
