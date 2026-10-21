# -*- coding: utf-8 -*-
"""A 线 P2 门禁 —— 心情由事件推导，不由定时器写（G-4 / G-5）

背景
----
A 线 P1 让她有了自己的时钟（``life_clock.py`` 按时产出生活事件），
但那些事件当时对心情**毫无影响**：``MoodEngine._derive_mood`` 里
"超过 1 小时没人说话 → lonely" 排在 valence 之前，所以她赢了排位、
心情 valence 被推到 0.45，只要一小时没人搭话，推导出来的心情还是
"寂寞"。生活于是又退化成"皮"：有记录，没有因果。

P2 补的就是这条因果，并把两处会**悄悄抹掉**因果的旧代码拆掉：

1. ``_load()`` 里"超过 6 小时没互动就把 valence 归零"—— 她一个人过了
   三天、中间赢了几把，一重启心情就被清零。衰减本来已经按真实时间做了。
2. ``_derive_mood()`` 里 lonely 的绝对优先 —— 加一道"盾"和一道"硬上限"。

为什么要有硬上限
----------------
只有盾的话（valence 正就不寂寞），"有自己的生活"会滑成"不需要用户"：
她可以一辈子忙自己的事，从不主动找人。寂寞是关系状态，不该因为她一个人
过得好就永久消失。所以超过 3 小时没人说话，再开心也寂寞。
"""

import json
from datetime import datetime, timedelta

import pytest

from src.models.emotion_state import EmotionState
from src.services.mood_engine import MoodEngine
from src.services.proactive_system import ProactiveSystem


@pytest.fixture()
def memories_dir(tmp_path, monkeypatch):
    """把 data_root 钉到 tmp —— 两个服务都是模块级 import，必须逐个换。"""
    root_fn = lambda: tmp_path  # noqa: E731
    monkeypatch.setattr("src.services.mood_engine.data_root", root_fn)
    monkeypatch.setattr("src.services.proactive_system.data_root", root_fn)
    return tmp_path / "memories"


def _happy(v=0.8):
    return EmotionState(valence=v, arousal=0.6)


def test_g4_proactive_polling_does_not_touch_mood(memories_dir):
    """G-4：定时器轮询不许改心情，也不许写心情文件。

    这是 P2 的验收口径原文："``last_mood_change`` 不再跟随 5 分钟轮询"。
    桌面端每 5 分钟跑一次 ``ProactiveSystem.check()``，旧实现里
    ``_check_loneliness`` 会经 ``check_loneliness()`` 把 mood 赋成 lonely
    并落盘 —— 于是"谁先跑定时器谁定义她的心情"，一天能改 288 次。

    断言直接打在 ``check_loneliness()`` 上而不是整个 ``check()``：
    ``check()`` 的第一命中会随**当前钟点**变（23 点后先中 ``_check_night_care``，
    12 点先中 ``_check_mealtime``），那样这道门禁会在不同时段时灵时不灵。
    而"轮询最终会不会碰到 mood"这件事，对每个走上来的路径都是同一个方法。

    变异方式：在 ``check_loneliness`` 里恢复
    ``self._mood = "lonely"; self._save()`` → 本用例红。
    """
    mood = MoodEngine("银狼")
    mood.update(_happy(0.9), interaction_quality=1.0)
    path = memories_dir / "银狼_mood.json"
    assert path.exists(), "前提：mood 已经落过盘"

    # 摆成"真的寂寞了"：4 小时没人说话（越过硬上限，不管 valence 多高）
    mood._last_interaction = datetime.now() - timedelta(hours=4)
    mood._mood_valence = 0.0
    mood._save()
    assert mood.check_loneliness() is True, "前提：此刻她确实在寂寞态"

    before_bytes = path.read_bytes()
    before_mtime = path.stat().st_mtime_ns
    before_last_change = mood._last_mood_change

    # 模拟一小时的轮询（5 分钟一次）
    for _ in range(12):
        assert mood.check_loneliness() is True

    assert path.read_bytes() == before_bytes, "轮询不许改心情文件（一个字节都不行）"
    assert path.stat().st_mtime_ns == before_mtime, "轮询不许碰 mood 文件 mtime"
    assert mood._last_mood_change == before_last_change, \
        "last_mood_change 不该跟随轮询时间走"
    assert mood.mood == "lonely"

    # 集成层面：主动消息系统跑一趟之后，心情文件仍然一个字节都没动
    ProactiveSystem("银狼", mood_engine=mood).check()
    assert path.read_bytes() == before_bytes, "check() 跑完也不许碰 mood 文件"
    assert mood._last_mood_change == before_last_change


def test_g5_events_move_the_mood(memories_dir):
    """G-5：她自己经历的事能改变心情，且方向正确。

    强度口径（设计稿 §5.1）：单条事件最多推 ±0.15。
      · ``apply_event(+1.0)`` × 3 → valence +0.45 → happy（阈值 >0.3）
      · ``apply_event(-0.5)`` × 3 → valence -0.225 → annoyed（>-0.4）

    注意这里是"刚聊完"的状态（``last_interaction`` 是现在），
    所以不涉及寂寞盾 —— 那些另有用例守。

    变异方式：把 ``apply_event`` 短路成 ``return`` → 本用例红。
    """
    mood = MoodEngine("银狼")
    mood.update(_happy(0.1), interaction_quality=0.5)   # 把 valence 摆到中间
    start = mood.valence
    assert -0.05 < start < 0.05

    for _ in range(3):
        mood.apply_event(1.0)
    assert mood.valence == pytest.approx(start + 0.45, abs=1e-3)
    assert mood.mood == "happy", "连赢三把该是高兴的"

    # 反向：三件坏事把她推到烦躁。
    # 换个人设名，避免第二个实例构造时读到上一段刚写的 0.45（同一人设
    # 共用一个文件是人设级状态的设计，不是 bug —— 但那会污染本段起点）。
    mood2 = MoodEngine("银狼_neg")
    mood2.update(_happy(0.1), interaction_quality=0.5)
    start2 = mood2.valence
    for _ in range(3):
        mood2.apply_event(-0.5)
    assert mood2.valence == pytest.approx(start2 - 0.225, abs=1e-3)
    assert mood2.mood == "annoyed", "连着三件不顺心该是烦躁"


def test_g5b_good_day_shields_loneliness_but_only_for_three_hours(memories_dir):
    """寂寞的"盾"与"硬上限" —— P2 新增规则的两面。

    盾：valence 明显为正时，一小时没人说话先不算寂寞。
        否则赢了排位也没用，一小时后就盖成 lonely（旧行为）。
    硬上限：超过 3 小时没人说话，再开心也寂寞。
        否则她会"一个人过得很好"到永远不需要用户。

    变异方式：删掉 ``_LONELY_SHIELD`` 判断 → 第 1 段红；
              删掉 ``_LONELY_HARD_GAP`` 判断 → 第 2 段红。
    """
    mood = MoodEngine("银狼")
    now = datetime.now()
    mood._mood_valence = 0.5
    mood._last_decay_at = now

    # 1.5 小时没人，但她心情好 → 不是 lonely
    mood._last_interaction = now - timedelta(hours=1.5)
    assert mood.effective_mood(now) == "happy", "一个人过得好，不该一小时就寂寞"

    # 4 小时没人，心情还是好 → 寂寞（关系状态不因充实而消失）
    mood._last_interaction = now - timedelta(hours=4)
    assert mood.effective_mood(now) == "lonely", "太久没人说话，再开心也会想找人"

    # 心情中性时，一小时就该寂寞（旧口径没被盾吃掉）
    mood._mood_valence = 0.0
    mood._last_interaction = now - timedelta(hours=1.5)
    assert mood.effective_mood(now) == "lonely"


def test_g5c_restart_does_not_erase_what_her_own_life_built(memories_dir):
    """重启不许把她独自过日子攒下的心情清零。

    旧 ``_load()`` 里超过 6 小时没互动就把 ``valence`` 归零。P2 之后
    valence 还承载生活事件的意义：她一个人过了 7 小时、中间赢了几把，
    一构造实例就被抹平，等于生活对心情的影响每次启动都作废一次。

    变异方式：在 ``_load()`` 里恢复 ``self._mood_valence = 0.0`` → 本用例红。
    """
    memories_dir.mkdir(parents=True, exist_ok=True)
    old = datetime.now() - timedelta(hours=7)
    (memories_dir / "银狼_mood.json").write_text(json.dumps({
        "mood": "calm",
        "valence": 0.225,
        "last_interaction": old.isoformat(),
        "last_mood_change": old.isoformat(),
        "last_decay_at": old.isoformat(),
        "consecutive_positive": 3,
    }, ensure_ascii=False), encoding="utf-8")

    mood = MoodEngine("银狼")
    assert mood._mood_valence == pytest.approx(0.225, abs=1e-3), \
        "重启不该抹掉生活事件攒下的 valence"
    # 但"连续正面互动"这种短期计数该清（它记的是那场对话的节奏）
    assert mood._consecutive_positive == 0
    # 衰减仍按真实时间走：7 小时 ≈ 2.3 个衰减单位，几乎无损
    assert mood.valence == pytest.approx(0.225 * 0.98 ** (7 / 3), abs=1e-3)
