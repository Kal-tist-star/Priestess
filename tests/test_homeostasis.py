"""内稳态（四维身体需求）的行为契约。

这一层最容易出的错不是崩溃，是"数值方向搞反"或"衰减跟着 tick 次数走"——
两者都不会抛异常，只会让她的状态静默失真。所以这里钉的是：
  · 衰减按**真实时间**算，不按 tick 次数（关掉程序三天回来必须一样饿）
  · 疲劳的方向与另外三维相反（越高越差）
  · `needs()` 只报缺口，不缺就闭嘴（否则每句话都提示"她有点饿"）
  · 补算有上限（关机一个月回来不该一睁眼就是 0）
  · 落盘 / 读回 / 坏文件回落三条路径都不炸
"""

from datetime import datetime, timedelta

import pytest

from src.services.homeostasis import (
    HOMEOSTASIS_EVENTS,
    Homeostasis,
)


@pytest.fixture()
def homeo(tmp_path):
    """把落点挪到 tmp —— 低 IL 沙箱里 data_root 是写不进去的。"""
    h = Homeostasis("测试人设")
    h._persistence_path = tmp_path / "homeostasis.json"
    h._values = dict(Homeostasis.SETPOINTS)
    h._last_tick = datetime.now()
    h._dirty = False
    return h


def test_decay_follows_wall_clock_not_tick_count():
    """同样过 1 小时：调 1 次和调 60 次，结果必须一致。

    旧实现的坑（见 MoodEngine 注释）是把速率绑在调用次数上 —— 没人找她说话
    的夜里衰减为零，5 分钟一次的定时器反而在"消耗"她。

    区间刻意取 1 小时且不跨任何速率翻转点（新鲜感自恢复阈值 0.20、睡眠阈值
    0.30）：翻转点附近大步与小步会有一小时级的差异，而实际运行是 20 秒一拍，
    永远走不到那个尺度。钉住的是"按时间不按次数"这条，不是浮点逐位相同。
    """
    base = datetime(2026, 10, 30, 8, 0, 0)

    once = Homeostasis("甲")
    once._persistence_path = None
    once._values = dict(Homeostasis.SETPOINTS)
    once._last_tick = base
    once.tick(base + timedelta(hours=1))

    many = Homeostasis("乙")
    many._persistence_path = None
    many._values = dict(Homeostasis.SETPOINTS)
    many._last_tick = base
    cursor = base
    for _ in range(60):            # 每 1 分钟一次
        cursor += timedelta(minutes=1)
        many.tick(cursor)

    for key in Homeostasis.SETPOINTS:
        assert once.state()[key] == pytest.approx(many.state()[key], abs=1e-6), key


def test_tick_is_idempotent_at_same_moment(homeo):
    now = datetime.now()
    first = homeo.tick(now)
    second = homeo.tick(now)
    assert first == second


def test_night_accelerates_only_vitality_axes():
    """深夜只加速能量与疲劳；社交和新鲜感不该因为她睡了掉得更快。"""
    night = Homeostasis("夜")
    night._persistence_path = None
    night._values = dict(Homeostasis.SETPOINTS)
    night._last_tick = datetime(2026, 10, 30, 2, 0, 0)   # 深夜

    day = Homeostasis("昼")
    day._persistence_path = None
    day._values = dict(Homeostasis.SETPOINTS)
    day._last_tick = datetime(2026, 10, 30, 12, 0, 0)    # 正午

    night.tick(night._last_tick + timedelta(hours=2))
    day.tick(day._last_tick + timedelta(hours=2))

    assert night.state()["energy"] < day.state()["energy"]
    assert night.state()["fatigue"] > day.state()["fatigue"]
    assert night.state()["social"] == pytest.approx(day.state()["social"], abs=1e-9)
    assert night.state()["novelty"] == pytest.approx(day.state()["novelty"], abs=1e-9)


def test_values_stay_inside_unit_interval(homeo):
    homeo.satisfy("chat", amount=100)      # 疯狂喂
    for value in homeo.state().values():
        assert 0.0 <= value <= 1.0
    homeo.tick(homeo._last_tick + timedelta(days=10))   # 疯狂饿
    for value in homeo.state().values():
        assert 0.0 <= value <= 1.0


def test_catch_up_is_capped_at_max_gap(homeo):
    """关机一个月回来，不能按 30 天算 —— 上限是 72 小时。

    判据是"结果与只过 72 小时完全一致"，而不是"值仍大于 0"：能量速率
    -0.012/h，72 小时本来就该见底。
    """
    capped = Homeostasis("甲")
    capped._persistence_path = None
    capped._values = dict(Homeostasis.SETPOINTS)
    capped._last_tick = datetime(2026, 10, 1, 12, 0, 0)
    capped.tick(capped._last_tick + timedelta(hours=Homeostasis.MAX_GAP_HOURS))

    month = Homeostasis("乙")
    month._persistence_path = None
    month._values = dict(Homeostasis.SETPOINTS)
    month._last_tick = capped._last_tick
    month.tick(month._last_tick + timedelta(days=30))

    for key in Homeostasis.SETPOINTS:
        assert month.state()[key] == pytest.approx(capped.state()[key], abs=1e-9), key
        assert month.state()[key] >= 0.0, key


def test_needs_only_reports_real_gaps(homeo):
    assert homeo.needs() == {}                     # 刚好在设定点
    homeo._values["social"] = 0.20                  # 设定点 0.60
    needs = homeo.needs()
    assert "social" in needs
    assert needs["social"] == pytest.approx(0.40, abs=1e-6)
    assert "energy" not in needs


def test_fatigue_direction_is_inverted(homeo):
    """疲劳"高于设定点"才算缺 —— 这条反了会让"她精神很好"被读成"她很累"。"""
    homeo._values["fatigue"] = 0.05                 # 低于设定点 0.10 = 很正常
    assert "fatigue" not in homeo.needs()

    homeo._values["fatigue"] = 0.55                 # 累
    assert "fatigue" in homeo.needs()


def test_dominant_need_none_when_comfortable(homeo):
    assert homeo.dominant_need() is None
    homeo._values["novelty"] = 0.0
    assert homeo.dominant_need() == "novelty"


def test_prompt_text_is_empty_when_comfortable(homeo):
    """没有明显需求时不往 prompt 里塞字 —— 否则模型会开始念"我很好"。"""
    assert homeo.describe_for_prompt() == ""


def test_prompt_text_mentions_the_real_gap(homeo):
    homeo._values["social"] = 0.0
    text = homeo.describe_for_prompt()
    assert text
    assert "说话" in text or "找人" in text


def test_unknown_event_is_silently_ignored(homeo):
    before = homeo.state()
    homeo.satisfy("这不是一个事件")
    after = homeo.state()
    # satisfy 内部会先 tick 一小段（微秒级），所以用近似比较而不是严格相等
    for key in before:
        assert after[key] == pytest.approx(before[key], abs=1e-6), key


def test_satisfy_moves_in_the_declared_direction(homeo):
    homeo._values["social"] = 0.3
    homeo.satisfy("chat")
    assert homeo.state()["social"] > 0.3
    # chat 同时消耗精力
    assert homeo.state()["energy"] < Homeostasis.SETPOINTS["energy"]


def test_flush_writes_and_reloads(homeo, tmp_path):
    homeo._values["social"] = 0.1234
    homeo._dirty = True
    assert homeo.flush() is True
    assert homeo._persistence_path.exists()
    assert homeo.flush() is False               # 不脏就不写

    reborn = Homeostasis("测试人设")
    reborn._persistence_path = homeo._persistence_path
    reborn._load()
    assert reborn.state()["social"] == pytest.approx(0.1234, abs=1e-3)
    assert reborn._last_tick == pytest.approx(homeo._last_tick, abs=1)


def test_broken_file_falls_back_to_setpoints(homeo):
    homeo._persistence_path.write_text("{ 这不是 json", encoding="utf-8")
    assert homeo._load() is False
    assert homeo.state() == Homeostasis.SETPOINTS


def test_every_event_table_key_is_known():
    """表里的键必须是四维之一 —— 拼错一个字母会让喂食静默无效。"""
    for event, deltas in HOMEOSTASIS_EVENTS.items():
        for key in deltas:
            assert key in Homeostasis.SETPOINTS, f"{event} 里的 {key} 不是有效维度"


# ── 两条自恢复：不做的话这两维会永久见底，需求提示变成噪音 ──

def test_novelty_recovers_when_it_starves():
    """新鲜感见底时她会自己找乐子 —— 否则这一维只掉不涨，一周后永远报"缺"。"""
    h = Homeostasis("甲")
    h._persistence_path = None
    h._values = dict(Homeostasis.SETPOINTS)
    h._values["novelty"] = 0.10
    h._last_tick = datetime(2026, 10, 30, 12, 0, 0)
    h.tick(h._last_tick + timedelta(hours=2))
    assert h.state()["novelty"] > 0.10


def test_energy_recovers_when_she_actually_sleeps():
    """深夜 + 能量见底 = 真睡着了：能量回、疲劳降。

    与"深夜加速衰减"并存：在聊天的夜里她在陪你熬，没人理的夜里她会睡。
    两件事靠能量值本身区分。
    """
    h = Homeostasis("乙")
    h._persistence_path = None
    h._values = dict(Homeostasis.SETPOINTS)
    h._values["energy"] = 0.10
    h._values["fatigue"] = 0.60
    h._last_tick = datetime(2026, 10, 30, 3, 0, 0)     # 凌晨
    h.tick(h._last_tick + timedelta(hours=3))
    assert h.state()["energy"] > 0.10
    assert h.state()["fatigue"] < 0.60


def test_daytime_tiredness_still_decays():
    """白天能量低不会触发"睡着" —— 那是偷懒不是休息。"""
    h = Homeostasis("丙")
    h._persistence_path = None
    h._values = dict(Homeostasis.SETPOINTS)
    h._values["energy"] = 0.10
    h._last_tick = datetime(2026, 10, 30, 12, 0, 0)
    h.tick(h._last_tick + timedelta(hours=2))
    assert h.state()["energy"] < 0.10
