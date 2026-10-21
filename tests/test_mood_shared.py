# -*- coding: utf-8 -*-
"""B 路线第一批门禁 —— 心情与主动消息跨实例一致（G-M1 ~ G-M6）

背景
----
桌面端与 QQ 侧各持一个 ``ChatManager``，各自 ``_get_mood_engine(persona)``
出一份 ``MoodEngine``，落盘到同一个 ``data/memories/{persona}_mood.json``。
修之前：内存各算各的，最后写盘的赢；而且衰减挂在"调用次数"上，5 分钟一次的
定时器会替她把心情耗光。修之后：读前同步 + 按真实时间衰减 + 寂寞是纯查询。

这些门禁全部在**同一进程内起两个实例**来验证 —— 这正是生产里两个
ChatManager 的关系，也自带"跨进程"的等价性（唯一共享的是文件）。
"""

import json
from datetime import datetime, timedelta

import pytest

from src.models.emotion_state import EmotionState
from src.services.mood_engine import MoodEngine
from src.services.proactive_system import ProactiveSystem


@pytest.fixture()
def memories_dir(tmp_path, monkeypatch):
    """把 data_root 钉到 tmp —— 三个服务都是模块级 import，必须逐个换。"""
    root_fn = lambda: tmp_path  # noqa: E731
    monkeypatch.setattr("src.services.mood_engine.data_root", root_fn)
    monkeypatch.setattr("src.services.proactive_system.data_root", root_fn)
    return tmp_path / "memories"


def _happy(v=0.8):
    return EmotionState(valence=v, arousal=0.6)


def test_m1_two_instances_see_the_same_mood(memories_dir):
    """G-M1：桌面端把她逗开心，QQ 侧读到的是同一个心情。

    变异方式：把 ``_refresh()`` 里的 ``if sig != self._file_sig`` 去掉
    （改成永不重读）→ 本用例红。
    """
    desktop = MoodEngine("银狼")
    qq_side = MoodEngine("银狼")
    assert desktop.mood == "calm" and qq_side.mood == "calm"

    for _ in range(4):
        desktop.update(_happy(0.9), interaction_quality=1.0)
    assert desktop.mood == "happy"

    # QQ 侧从未被 update 过，但它必须看见这份心情
    assert qq_side.mood == "happy", "同一人设的两个实例必须共享心情"
    assert qq_side.valence == pytest.approx(desktop.valence, abs=0.02)


def test_m2_decay_is_by_time_not_by_call_count(memories_dir):
    """G-M2：读一百次不会把心情读没，过了三小时才会衰减一档。

    变异方式：把 ``_decay_to`` 的指数改回 ``self._mood_valence *= 0.98``
    （每次调用都衰减）→ 本用例红。
    """
    mood = MoodEngine("银狼")
    mood.update(_happy(0.9), interaction_quality=1.0)
    baseline = mood.valence
    assert baseline > 0.3

    for _ in range(100):
        _ = mood.valence          # 读是只读语义，不许有副作用
        _ = mood.mood
        _ = mood.describe_for_prompt()
    assert mood.valence == pytest.approx(baseline, abs=1e-6), "读不该消耗心情"

    now = datetime.now() + timedelta(hours=3)
    mood._decay_to(now)
    # 3 小时 = 一个衰减单位 → ×0.98
    assert mood.valence == pytest.approx(baseline * 0.98, abs=1e-3)


def test_m3_loneliness_is_a_query_not_a_write(memories_dir):
    """G-M3：寂寞是"算出来的"，不落盘、不改状态、不抢写权。

    变异方式：在 ``check_loneliness`` 里恢复
    ``self._mood = "lonely"; self._save()`` → 本用例红（文件 mtime 变了）。

    2026-10-21 P2 补充：寂寞现在有一道"盾"—— ``valence`` 明显为正时，
    一小时没人说话先不算寂寞（她一个人过得好，只是没人分享）。所以这里
    把上次互动推到 4 小时前，越过 ``_LONELY_HARD_GAP``，无论 valence 多高
    都寂寞。这样本用例测的还是"判定不写盘"，而不是顺带测盾的阈值。
    """
    mood = MoodEngine("银狼")
    mood.update(_happy(0.9), interaction_quality=1.0)
    path = memories_dir / "银狼_mood.json"

    # 把"上次互动"推到 4 小时前，写盘（模拟真的过了四小时）
    mood._last_interaction = datetime.now() - timedelta(hours=4)
    mood._save()
    before_mtime = path.stat().st_mtime_ns
    before_text = path.read_text(encoding="utf-8")

    assert mood.check_loneliness() is True
    assert mood.mood == "lonely"
    assert path.stat().st_mtime_ns == before_mtime, "寂寞判定不许写盘"
    assert path.read_text(encoding="utf-8") == before_text

    # 另一个实例读同一个文件，必然得出同一个答案（不再是谁先跑谁定义）
    other = MoodEngine("银狼")
    assert other.check_loneliness() is True


def test_m4_apply_event_is_low_strength_and_weighted(memories_dir):
    """G-M4：生活事件只能轻推心情，补算权重减半。

    变异方式：把 ``_EVENT_GAIN`` 从 0.15 改成 1.0 → 本用例红。
    """
    mood = MoodEngine("银狼")
    mood.update(_happy(0.1), interaction_quality=0.5)   # 先把 valence 摆中间
    start = mood.valence

    mood.apply_event(1.0)
    full = mood.valence - start
    assert full == pytest.approx(0.15, abs=1e-3), "一件小事不该顶掉一场长谈"

    mood.apply_event(1.0, weight=0.5)
    half = mood.valence - start
    assert half - full == pytest.approx(0.075, abs=1e-3), "补算权重减半"


def test_m5_proactive_gap_is_shared_across_instances(memories_dir):
    """G-M5：她刚在桌面端主动说过话，QQ 侧不该在 30 分钟内再说一次。

    变异方式：把 ``check()`` 里的 ``self._refresh()`` 删掉 → 本用例红。
    """
    # 顺序很关键：先起 QQ 侧的实例（此时文件还没写），再让桌面端说话。
    # 否则构造时就已读进 _last_proactive，测不到 check() 里的 _refresh()。
    qq_side = ProactiveSystem("银狼")
    assert qq_side._last_proactive is None

    desktop = ProactiveSystem("银狼")
    desktop._last_proactive = datetime.now()
    desktop._save()

    assert qq_side.check() is None, "30 分钟最少间隔必须跨实例生效"
    assert qq_side._last_proactive is not None, "check() 必须先同步别人的写入"


def test_m7_saved_mood_agrees_with_saved_valence(memories_dir):
    """G-M7：落盘的 mood 字段必须和同一份文件的 valence 自洽。

    真实现场（2026-10-21 跨实例演示）：她刚在 QQ 上被逗笑，文件里
    ``valence=0.35`` 而 ``mood="lonely"`` —— 因为 ``update()`` 先算 mood
    再写 ``last_interaction``，推导时用的还是上一次互动时间。任何读文件的
    人（另一个实例、排障时的我）都只能猜哪个字段算数。

    变异方式：把 ``update()`` 里 ``self._last_interaction = now`` 挪回
    ``_derive_mood`` 之后 → 本用例红。
    """
    memories_dir.mkdir(parents=True, exist_ok=True)
    old = datetime.now() - timedelta(hours=2)     # 上次说话是两小时前
    (memories_dir / "银狼_mood.json").write_text(json.dumps({
        "mood": "lonely",
        "valence": 0.0,
        "last_interaction": old.isoformat(),
        "last_mood_change": old.isoformat(),
        "last_decay_at": old.isoformat(),
    }, ensure_ascii=False), encoding="utf-8")

    mood = MoodEngine("银狼")
    assert mood.effective_mood() == "lonely", "前提：两小时没人说话，她该是寂寞的"
    mood.update(_happy(0.9), interaction_quality=0.9)

    data = json.loads((memories_dir / "银狼_mood.json").read_text(encoding="utf-8"))
    assert data["valence"] > 0.3, "前提：被逗笑后 valence 必须是正的"
    assert data["mood"] == "happy", "刚聊完却把自己写成 lonely，文件自相矛盾"
    # 内存里那份也要一致（别只修了落盘）
    assert mood.effective_mood() == "happy"


def test_m6_old_file_without_decay_field_does_not_jump(memories_dir):
    """G-M6：老文件没有 last_decay_at 时，不能拿"现在"当衰减起点。

    变异方式：把 ``_load`` 里 ``else self._last_interaction`` 改成
    ``else datetime.now()`` → 本用例红（一次白送的衰减把 valence 削掉）。
    """
    memories_dir.mkdir(parents=True, exist_ok=True)
    path = memories_dir / "银狼_mood.json"
    past = datetime.now() - timedelta(minutes=10)
    path.write_text(json.dumps({
        "mood": "happy",
        "valence": 0.5,
        "last_interaction": past.isoformat(),
        "last_mood_change": past.isoformat(),
    }, ensure_ascii=False), encoding="utf-8")

    mood = MoodEngine("银狼")
    # 10 分钟 = 0.0056 个衰减单位，几乎无衰减；若起点误设成 now 也一样，
    # 所以这里直接断言起点被正确还原成 last_interaction。
    assert mood._last_decay_at == past
    assert mood.valence == pytest.approx(0.5, abs=1e-3)
