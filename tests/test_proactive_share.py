# -*- coding: utf-8 -*-
"""A 线 P3 门禁 —— 她主动分享自己的生活（G-6）、没人理就收敛（G-7）

背景
----
P1 让她的生活有了时钟，P2 让生活能改心情。但这两步加起来的对外表现
仍然只有一个空壳：用户可以查库看到"她今天赢了一把排位"，却永远收不到
"我刚打完一把排位，手有点热"这句话。

P3 补的是最后一段——**生活要能自己走到用户面前**。它同时要防两件蠢事：

1. 复读：同一件事被分享两次。所以 `_check_share` 只挑不标，投递成功后
   由 `ack_proactive` 打 `shared` 标记（发送失败不该白丢素材）。
2. 刷屏：没人理的时候她越说越起劲，一天发二十条"在吗"。所以引入
   `unanswered_streak`，没人回就拉长冷却、压掉催问、最后给当天封顶。
   用户 46 条主动消息只有 1 条在 10 分钟内被回过——她一直在对着空气说话。

分工说明
--------
`_check_share` 由 GUI 的 QTimer 在**主线程同步**调用，里面不能 `await`，
所以分享文案 `say` 是 `LifeClock` 生成事件时预先写好的，这里只负责挑。
"""

from datetime import datetime, timedelta

import pytest

from src.services.life_simulator import LifeEvent, LifeSimulator
from src.services.proactive_system import ProactiveSystem


@pytest.fixture()
def memories_dir(tmp_path, monkeypatch):
    """把 data_root 钉到 tmp —— 主动系统是模块级 import，必须换模块属性。"""
    root_fn = lambda: tmp_path  # noqa: E731
    monkeypatch.setattr("src.services.proactive_system.data_root", root_fn)
    return tmp_path / "memories"


class FakeMood:
    def __init__(self, mood="calm"):
        self.mood = mood

    def effective_mood(self, now=None):
        return self.mood

    def check_loneliness(self):
        return self.mood == "lonely"


def _sim(tmp_path):
    return LifeSimulator("银狼", path=tmp_path / "life.json")


def _seed_event(sim, *, say="刚打完一把排位，手感还行", hours_ago=0.2,
                shared=False, valence=0.4):
    ts = datetime.now() - timedelta(hours=hours_ago)
    ev = LifeEvent(ts=ts, text="在打排位", activity="打排位", say=say,
                   valence=valence, source="tick", shared=shared)
    assert sim.append_event(ev)
    return sim.data["events"][-1]["id"]


def _quiet(pro):
    """把跟时间有关的触发都关掉，只留被测的那一条。

    不这么做的话 `check()` 的第一命中会随**当前钟点**变（23 点后先中
    `_check_night_care`，12 点先中 `_check_mealtime`），门禁会时灵时不灵。
    """
    for name in ("_check_game_event", "_check_night_care", "_check_morning",
                 "_check_mealtime", "_check_loneliness", "_check_follow_up",
                 "_check_random"):
        setattr(pro, name, lambda *a, **k: None)
    return pro


# ── G-6：分享素材来自事件 ──

def test_g6_share_comes_from_life_event(memories_dir, tmp_path):
    """G-6：有未分享事件 → `check()` 返回 type=="分享"，content 是事件原文。

    变异方式：把 `_check_share` 从 checks 列表里删掉 → 本用例红。
    """
    sim = _sim(tmp_path)
    say = "刚打完一把排位，手感还行"
    _seed_event(sim, say=say)

    pro = _quiet(ProactiveSystem("银狼", life_simulator=sim))
    result = pro.check()

    assert result is not None, "有未分享事件却没分享 —— 她过了日子但没人知道"
    assert result["type"] == "分享"
    assert result["content"] == say, "分享文案必须来自事件预生成的 say，不许现编"
    assert result["event_id"], "没带 event_id，ack 时无从标记"

    # 先问后标：此刻还没发出去，所以不该已经标成 shared
    assert sim.data["events"][-1]["shared"] is False


def test_g6b_ack_marks_shared_and_stops_repeat(memories_dir, tmp_path):
    """G-6 续：`ack_proactive` 之后同一条事件不会再被分享（防复读）。

    变异方式：`ack_proactive` 里不调 `mark_shared` → 第二次仍然分享 → 红。
    """
    sim = _sim(tmp_path)
    _seed_event(sim, say="刚打完一把排位")

    pro = _quiet(ProactiveSystem("银狼", life_simulator=sim))
    first = pro.check()
    assert first["type"] == "分享"
    assert pro.reserve(first)
    pro.ack_proactive(first)

    assert sim.data["events"][-1]["shared"] is True, "投递成功后必须落 shared 标记"

    # 把 30 分钟发送冷却推开，证明"不再发"是因为标记了，不是因为冷却
    pro._last_proactive = datetime.now() - timedelta(hours=2)
    assert pro.check() is None, "同一件事被分享了两次"


def test_g6c_no_say_means_no_share(memories_dir, tmp_path):
    """没有预生成文案的事件不能分享 —— 否则界面上会出现一句空的主动消息。"""
    sim = _sim(tmp_path)
    _seed_event(sim, say="")
    pro = _quiet(ProactiveSystem("银狼", life_simulator=sim))
    assert pro.check() is None


def test_g6d_old_events_are_not_fresh_news(memories_dir, tmp_path):
    """7 小时前的事不算新鲜事（窗口 6 小时）。"""
    sim = _sim(tmp_path)
    _seed_event(sim, hours_ago=7)
    pro = _quiet(ProactiveSystem("银狼", life_simulator=sim))
    assert pro.check() is None


def test_g6e_stale_material_expires(memories_dir, tmp_path):
    """5 小时前的素材虽然还在 6 小时窗口内，但已过 2 小时时效 → 作废。

    理由：当时场景不合适没发出去，现在再讲就是"讲一件很久以前的事"，
    比不讲更假。
    """
    sim = _sim(tmp_path)
    _seed_event(sim, hours_ago=5)
    pro = _quiet(ProactiveSystem("银狼", life_simulator=sim))
    assert pro.check() is None


def test_g6f_cold_mood_suppresses_share(memories_dir, tmp_path):
    """生气时不分享 —— 她不会一边冷着脸一边兴冲冲讲自己打了什么。"""
    sim = _sim(tmp_path)
    _seed_event(sim)
    pro = _quiet(ProactiveSystem("银狼", mood_engine=FakeMood("cold"),
                                 life_simulator=sim))
    assert pro.check() is None


def test_g6g_share_beats_loneliness(memories_dir, tmp_path):
    """分享排在寂寞前面：她"有事说"应该压过"催你出现"（设计稿 §7.4）。

    两条都"想说话"时看谁先命中。把别的触发静音是为了不受当前钟点影响，
    寂寞那条则手动装回来——被测的正是它与分享的先后。
    """
    sim = _sim(tmp_path)
    _seed_event(sim, say="刚打完一把排位")
    pro = _quiet(ProactiveSystem("银狼", mood_engine=FakeMood("lonely"),
                                 life_simulator=sim))
    pro._check_loneliness = lambda now: {"content": "在吗", "type": "寂寞",
                                         "priority": 0.6}
    result = pro.check()
    assert result["type"] == "分享", "寂寞抢在了分享前面 —— 她又只会说'在吗'了"


# ── G-7：无人回应收敛 ──

def test_g7_streak_suppresses_loneliness(memories_dir):
    """G-7：连续 3 条没人回之后，**连问都不去问**"寂寞不寂寞"。

    断言打在"有没有被调用"上而不是"返回值是不是 None"上：后者会被
    任何一条排在寂寞前面的触发（分享/饭点/晚安）意外满足 —— 它们先命中
    了，寂寞自然轮不到，用例就假绿了。调用次数是单调量，只由抑制逻辑决定。

    两个写法上的坑（都真踩过）：
      · 不能换第二个实例来测 streak=3 —— `check()` 成功会 `_save()`，
        新实例 `_load()` 把 `last_proactive` 读回来，于是卡在 30 分钟发送
        冷却上直接返回，压根走不到寂寞那一步，变异自然抓不住。
      · `checks` 是列表字面量，元素**构造时全部求值**；所以"寂寞被调用"
        在变异版本里必然发生，只看返回值会被前面的触发掩盖。

    变异方式：把 checks 里的 `None if streak >= _STREAK_SUPPRESS_LONELY
    else self._check_loneliness(now)` 改回直接调 `_check_loneliness` → 红。
    """
    pro = _quiet(ProactiveSystem("银狼", mood_engine=FakeMood("lonely")))
    calls = []

    def fake(now):
        calls.append(now)
        return {"content": "在吗", "type": "寂寞", "priority": 0.6}

    pro._check_loneliness = fake

    # streak = 0：她还会问一句，此时寂寞是被调用过的
    pro._unanswered_streak = 0
    assert pro.check() is not None, "前提：0 连击时她还会问一句"
    assert len(calls) == 1, "0 连击时寂寞检查必须真的跑过"

    # streak = 3：连问都不许问（推开发送冷却，否则测不到寂寞那一层）
    pro._last_proactive = None
    pro._unanswered_streak = 3
    assert pro.check() is None, "连发 3 条没人理还在催 —— 这就是刷屏"
    assert len(calls) == 1, "抑制生效时寂寞检查连调用都不该发生"


def test_g7b_streak_widens_share_cooldown(memories_dir):
    """没人回时分享冷却 45 → 90 → 135 分钟。"""
    pro = ProactiveSystem("银狼")
    assert pro.share_cooldown_min() == 45
    pro._unanswered_streak = 1
    assert pro.share_cooldown_min() == 90
    pro._unanswered_streak = 3
    assert pro.share_cooldown_min() == 135


def test_g7c_daily_cap_when_ignored(memories_dir, tmp_path):
    """连发 5 条没人回 → 当天主动消息上限 2 条。

    变异方式：`_daily_cap` 恒返回 999 → 第三条照样发 → 红。
    """
    sim = _sim(tmp_path)
    pro = _quiet(ProactiveSystem("银狼", life_simulator=sim))
    pro._check_share = ProactiveSystem._check_share.__get__(pro)

    pro._unanswered_streak = 5
    _seed_event(sim, say="第一件", hours_ago=0.1)
    result = pro.check()
    assert result and pro.reserve(result), "第 1 条该发"
    pro.ack_proactive(result)

    # 推开的是**两条**冷却：30 分钟发送间隔，以及没人理时 135 分钟的分享冷却
    pro._last_proactive = datetime.now() - timedelta(hours=3)
    _seed_event(sim, say="第二件", hours_ago=0.1)
    result = pro.check()
    assert result and pro.reserve(result), "第 2 条该发"
    pro.ack_proactive(result)

    pro._last_proactive = datetime.now() - timedelta(hours=3)
    _seed_event(sim, say="第三件", hours_ago=0.1)
    assert pro.check() is None, "封顶 2 条后还在发 —— 收敛没生效"


def test_g7d_user_reply_resets_streak(memories_dir):
    """用户一说话，连击归零；且落盘（重启不能把"她刚被理了"忘掉）。"""
    pro = ProactiveSystem("银狼")
    pro._unanswered_streak = 4
    pro._save()

    other = ProactiveSystem("银狼")
    assert other._unanswered_streak == 4, "前提：计数是落盘的（人设级状态）"

    pro.note_user_reply()
    assert pro._unanswered_streak == 0
    assert pro._last_user_reply_at is not None
    assert ProactiveSystem("银狼")._unanswered_streak == 0, "归零没落盘"


def test_g7e_day_key_rolls_at_4am(memories_dir):
    """当天上限的换日在凌晨 4 点，不是零点。

    她本来就是深夜活着的人：3:50 说的"还没睡？"和 4:10 说的，人不会觉得
    那是两天。按自然日算会把这两条拆到两天、白白放开上限。
    """
    pro = ProactiveSystem("银狼")
    late = datetime(2026, 10, 21, 3, 50)
    early = datetime(2026, 10, 21, 4, 10)
    assert pro._day_key(late) != pro._day_key(early), "4 点必须换日"
    assert pro._day_key(late) == pro._day_key(datetime(2026, 10, 20, 22, 0)), \
        "凌晨 3:50 属于前一天"
    assert pro._day_key(early) == pro._day_key(datetime(2026, 10, 21, 23, 0))
