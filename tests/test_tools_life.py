# -*- coding: utf-8 -*-
"""生活琐事工具门禁（2026-12-10）

这一批最容易出的不是崩溃，是**说得像真的**：

1. 汇率是离线参考值，回包要是漏了"不是实时行情"，她会当成今天的牌价报给主人。
2. 语录必须带作者和篇目；词库里查不到就得说没有，而不是拿一句网络金句顶替。
3. 番茄钟的剩余时间从**开始时刻**算，不是每次减一 —— 中间断过一轮对话也得对。
"""

from __future__ import annotations

import asyncio
import time

from src.tools import builtin_life as L
from src.tools.spec import ToolContext, build_registry


def _run(coro):
    return asyncio.run(coro)


def _ctx(cid: str = "qq:group:1001:2002", group: bool = True) -> ToolContext:
    return ToolContext(contact_id=cid, is_group=group, persona_name="普瑞赛斯")


# ── 注册 ────────────────────────────────────────────────────────────────

LIFE = ("quote_line", "convert_currency", "pomodoro", "roulette")


def test_all_registered():
    reg = build_registry()
    for name in LIFE:
        assert reg.get(name) is not None, name


def test_descriptions_say_when_to_use():
    reg = build_registry()
    for name in LIFE:
        spec = reg.get(name)
        assert len(spec.description) >= 12, name
        assert spec.group == "qq", name


# ── 语录 ────────────────────────────────────────────────────────────────


def test_quote_has_author_and_source():
    res = _run(L._quote_line({}, _ctx()))
    assert res.ok
    # 「某某《篇目》：……」
    assert "《" in res.text and "：" in res.text
    assert res.data["author"] and res.data["source"] and res.data["line"]


def test_quote_author_filter_hits():
    names = {q[0] for q in L._QUOTES}
    who = sorted(names)[0]
    res = _run(L._quote_line({"author": who}, _ctx()))
    assert res.ok and res.data["author"] == who


def test_unknown_author_says_so_without_inventing():
    res = _run(L._quote_line({"author": "尼古拉斯赵四"}, _ctx()))
    assert not res.ok
    assert "没有" in res.text
    # 必须给出现有作者，模型才不会硬编
    assert "苏轼" in res.text or "泰戈尔" in res.text


def test_every_quote_is_wellformed():
    for author, where, line in L._QUOTES:
        assert author and where.startswith("《") and line.strip(), (author, where)
        assert len(line) >= 6


def test_quote_stable_within_a_day():
    ctx = _ctx()
    a = _run(L._quote_line({}, ctx)).data["line"]
    b = _run(L._quote_line({}, ctx)).data["line"]
    assert a == b


# ── 汇率 ────────────────────────────────────────────────────────────────


def test_usd_to_cny():
    res = _run(L._convert_currency({"amount": 100, "from": "USD", "to": "CNY"}, _ctx()))
    assert res.ok
    assert abs(res.data["result"] - 720.0) < 1e-6


def test_disclaimer_is_in_the_text():
    """最容易翻车的一条：漏了这句，她就敢当实时汇率讲。"""
    res = _run(L._convert_currency({"amount": 1, "from": "USD", "to": "CNY"}, _ctx()))
    assert "不是实时行情" in res.text


def test_round_trip_is_identity():
    a = _run(L._convert_currency({"amount": 250, "from": "CNY", "to": "JPY"}, _ctx()))
    back = _run(L._convert_currency(
        {"amount": a.data["result"], "from": "JPY", "to": "CNY"}, _ctx()))
    assert abs(back.data["result"] - 250) < 1e-6


def test_chinese_currency_names():
    res = _run(L._convert_currency({"amount": 1, "from": "日元", "to": "人民币"}, _ctx()))
    assert res.ok and res.data["src"] == "JPY"


def test_unknown_currency_name():
    res = _run(L._convert_currency({"amount": 1, "from": "越南盾", "to": "CNY"}, _ctx()))
    assert not res.ok and "美元" in res.text and "越南盾" in res.text


def test_bad_amount():
    assert not _run(L._convert_currency({"amount": "很多", "from": "USD", "to": "CNY"}, _ctx())).ok
    assert not _run(L._convert_currency({"amount": 0, "from": "USD", "to": "CNY"}, _ctx())).ok


# ── 番茄钟 ──────────────────────────────────────────────────────────────


def test_pomodoro_without_start():
    L._TIMERS.clear()
    res = _run(L._pomodoro({"action": "status"}, _ctx()))
    assert not res.ok and "没有" in res.text


def test_pomodoro_start_and_left():
    L._TIMERS.clear()
    res = _run(L._pomodoro({"action": "start", "minutes": 25, "label": "写论文"}, _ctx()))
    assert res.ok and "写论文" in res.text and "25" in res.text

    res = _run(L._pomodoro({"action": "status"}, _ctx()))
    assert res.ok
    assert 24 * 60 <= res.data["left"] <= 25 * 60


def test_pomodoro_left_follows_clock_not_calls():
    """连查十次不该少一分钟 —— 剩余时间只跟开始时刻有关。"""
    L._TIMERS.clear()
    _run(L._pomodoro({"action": "start", "minutes": 10}, _ctx()))
    first = _run(L._pomodoro({"action": "status"}, _ctx())).data["left"]
    for _ in range(10):
        last = _run(L._pomodoro({"action": "status"}, _ctx())).data["left"]
    assert first - last <= 2


def test_pomodoro_clamps_minutes():
    L._TIMERS.clear()
    res = _run(L._pomodoro({"action": "start", "minutes": 999}, _ctx()))
    assert res.ok and res.data["minutes"] == 180


def test_pomodoro_finished_by_rewinding_start():
    L._TIMERS.clear()
    _run(L._pomodoro({"action": "start", "minutes": 5}, _ctx()))
    key = L._key(_ctx(), "pomodoro")
    L._TIMERS[key]["start"] -= 6 * 60          # 假装已经过了 6 分钟
    res = _run(L._pomodoro({"action": "status"}, _ctx()))
    assert res.ok and res.data.get("finished") is True and "时间到了" in res.text
    assert L._get_timer(_ctx()) is None        # 完成后自动清掉


def test_pomodoro_stop():
    L._TIMERS.clear()
    _run(L._pomodoro({"action": "start", "minutes": 30}, _ctx()))
    res = _run(L._pomodoro({"action": "stop"}, _ctx()))
    assert res.ok and "停" in res.text
    assert L._get_timer(_ctx()) is None


def test_pomodoro_isolated_between_groups():
    L._TIMERS.clear()
    _run(L._pomodoro({"action": "start", "minutes": 20}, _ctx("qq:group:1:9")))
    assert not _run(L._pomodoro({"action": "status"}, _ctx("qq:group:2:9"))).ok


# ── 转盘 ────────────────────────────────────────────────────────────────


def test_roulette_picks_from_given_options():
    opts = ["火锅", "烧烤", "面条"]
    res = _run(L._roulette({"options": opts}, _ctx()))
    assert res.ok and res.data["picked"] in opts


def test_roulette_accepts_csv_string():
    res = _run(L._roulette({"options": "火锅、烧烤，面条"}, _ctx()))
    assert res.ok and res.data["options"] == ["火锅", "烧烤", "面条"]


def test_roulette_needs_two_options():
    assert not _run(L._roulette({"options": ["只有一个"]}, _ctx())).ok


def test_roulette_default_wheel():
    res = _run(L._roulette({}, _ctx()))
    assert res.ok and res.data["picked"] in L._DEFAULT_WHEEL


def test_roulette_varies():
    """转盘不能天天给同一个 —— 它和运势不一样，不该按天钉死。"""
    picks = {_run(L._roulette({"options": [str(i) for i in range(12)]},
                              _ctx())).data["picked"] for _ in range(12)}
    assert len(picks) > 1
