"""情感趋势接口门禁 —— QQ 路径把 `EmotionTracker` 当 `emotion_trend` 传进提示构建

真实事故（2026-10-23 00:14 真机，B3 群聊自由发言首轮验证）
------------------------------------------------------------
群里说了一句「在吗」，她完全没回。`logs/` 里只有一行：

    QQ 回复生成失败（qq:group:1129168602）: 'EmotionTracker' object has no attribute 'describe_trend'

链路是这样断的：

1. `chat_parts/contact_view.py` 的 `build_contact_context()` 把
   **`EmotionTracker`**（有状态的追踪器）放进 `ContactContext.emotion_trend`；
2. `prompt_builder.py` 在 `contact_context is not None` 时用它覆盖掉传进来的
   `EmotionTrend`（那才是 `describe_trend()` 的宿主）；
3. 桌面路径不传 `contact_context`，所以覆盖不到 —— **整整一条 B 线都没暴露过**；
4. QQ 路径传了。新群会话的 tracker 历史为空，`get_prompt_text()` 返回空串，
   于是走 fallback 调 `describe_trend()` → AttributeError。

同一处还有第二颗雷：`emotion_trend.current.discrete`（情感锚点那段）。`EmotionTracker`
本来也没有 `.current`，只是那句在 `try` 里被 `except Exception: pass` 吞了 —— 表现是
「情绪标签永远是空串」，不报错，所以更难发现。

判据（改坏任一条都必须变红）
------------------------------
A. `EmotionTracker` 具备提示构建会用到的**全部**三个成员：`current` / `get_prompt_text` / `describe_trend`
B. 空历史的 tracker 走 `contact_context` 进 `PromptBuilder.build()` **不抛异常**
C. 空历史时不出「只有标题没有内容」的空段
D. `current` 空历史给中性默认值，有历史给最后一条
E. 拼提示**不得污染**轨迹（`snapshot()` 只读）
"""

import pytest

from src.core.contact_context import ContactContext, TIER_UNKNOWN
from src.core.prompt_builder import PromptBuilder
from src.models.emotion_state import EmotionState, EmotionTrend
from src.services.emotion_tracker import EmotionTracker


def _state(discrete="开心", valence=0.6):
    return EmotionState(valence=valence, arousal=0.4, dominance=0.2, discrete=discrete)


# ══════════════════════════════════════════════════════════
#  A 段：接口齐全
#  改坏方式：删掉 EmotionTracker.describe_trend / current / snapshot
# ══════════════════════════════════════════════════════════

def test_tracker_exposes_the_members_prompt_builder_uses():
    """提示构建只认这三个名字，缺一个就是运行时 AttributeError。"""
    tracker = EmotionTracker()
    assert hasattr(tracker, "current"), "PromptBuilder 用 emotion_trend.current.discrete"
    assert callable(getattr(tracker, "get_prompt_text", None)), "首选路径"
    assert callable(getattr(tracker, "describe_trend", None)), "fallback 路径"


def test_trend_and_tracker_are_shape_compatible():
    """两个实现必须能互换 —— 这正是覆盖那几行存在的前提。"""
    trend = EmotionTrend(current=_state())
    tracker = EmotionTracker()
    for obj in (trend, tracker):
        assert hasattr(obj, "current")
        assert isinstance(obj.get_prompt_text(), str)
        assert isinstance(obj.describe_trend(), str)


# ══════════════════════════════════════════════════════════
#  B 段：真机那条链路不许抛
#  改坏方式：把 prompt_builder 的 fallback 改回单行 f-string
# ══════════════════════════════════════════════════════════

def test_fresh_tracker_via_contact_context_does_not_raise():
    """事故现场的最小复现：空历史 tracker + contact_context。

    注意这里**不能**只测 tracker 自己 —— 事故是两者组合出来的。
    """
    ctx = ContactContext(
        contact={"display_name": "ㅤ"},
        trust_tier=TIER_UNKNOWN,
        emotion_trend=EmotionTracker(),          # ← 就是它，不是 EmotionTrend
    )
    out = PromptBuilder.build("BASE", "银狼", contact_context=ctx)
    assert isinstance(out, str)
    assert out.strip(), "整段提示不该空掉"


def test_tracker_with_history_via_contact_context_does_not_raise():
    tracker = EmotionTracker()
    tracker.update(_state("平静", 0.1))
    tracker.update(_state("开心", 0.7))
    ctx = ContactContext(trust_tier=TIER_UNKNOWN, emotion_trend=tracker)
    out = PromptBuilder.build("BASE", "银狼", contact_context=ctx)
    assert "## 用户情感趋势" in out


# ══════════════════════════════════════════════════════════
#  C 段：不留空段
#  改坏方式：fallback 无条件 append，不判 describe_trend() 是否为空
# ══════════════════════════════════════════════════════════

def test_empty_history_adds_no_heading_without_body():
    """历史不足两条时说不出走势，就别留一个只有标题的空段。"""
    tracker = EmotionTracker()
    assert tracker.describe_trend() == "", "空历史没有走势可言"
    out = PromptBuilder.build(
        "BASE", "银狼",
        contact_context=ContactContext(trust_tier=TIER_UNKNOWN, emotion_trend=tracker),
    )
    assert "## 用户的情感状态" not in out


def test_single_point_history_also_stays_silent():
    """一条也算不出走势（`_calculate_trend` 需要 ≥3，`get_prompt_text` 需要 ≥2）。"""
    tracker = EmotionTracker()
    tracker.update(_state())
    assert tracker.describe_trend() == ""


# ══════════════════════════════════════════════════════════
#  D 段：current 的语义
#  改坏方式：current 在空历史时抛 IndexError，或恒返回默认值
# ══════════════════════════════════════════════════════════

def test_current_defaults_to_neutral_when_empty():
    assert EmotionTracker().current.discrete == "中性"


def test_current_follows_the_latest_update():
    tracker = EmotionTracker()
    tracker.update(_state("沮丧", -0.6))
    tracker.update(_state("开心", 0.8))
    assert tracker.current.discrete == "开心"
    assert tracker.current.valence == pytest.approx(0.8)


# ══════════════════════════════════════════════════════════
#  E 段：拼提示是只读的
#  改坏方式：describe_trend 里调 update()/append 历史
# ══════════════════════════════════════════════════════════

def test_building_a_prompt_does_not_pollute_history():
    """系统提示每轮都构建，构建本身不能往轨迹里塞状态。"""
    tracker = EmotionTracker()
    tracker.update(_state("平静", 0.0))
    tracker.update(_state("开心", 0.5))
    before = [e.discrete for e in tracker.get_recent(10)]

    for _ in range(5):
        PromptBuilder.build(
            "BASE", "银狼",
            contact_context=ContactContext(trust_tier=TIER_UNKNOWN, emotion_trend=tracker),
        )

    after = [e.discrete for e in tracker.get_recent(10)]
    assert after == before, "拼提示不许改轨迹"


def test_snapshot_does_not_append():
    tracker = EmotionTracker()
    tracker.update(_state("平静", 0.0))
    tracker.update(_state("平静", 0.0))
    tracker.update(_state("平静", 0.0))
    n_before = len(tracker.get_recent(100))
    snap = tracker.snapshot()
    assert len(tracker.get_recent(100)) == n_before
    assert isinstance(snap, EmotionTrend)
    assert snap.current.discrete == "平静"
