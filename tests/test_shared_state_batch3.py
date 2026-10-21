"""B 路线第三批门禁：剩余九个人设级服务的跨实例同步。

背景（用户 2026-10-21 的验收标准是"她还是不是同一个人"）：桌面端和 QQ 侧
各持一个 ChatManager，于是每个人设级服务都有两份内存副本。前三批已经让
MoodEngine / LifeSimulator / CoreMemoryBlocks 读磁盘，这批把剩下的九个
（节奏、话题、评分、进化、里程碑、早报、纠错、情感锚点、人格核心）补上。

每条门禁的构造方式统一为"**先起后写**"：先构造两个实例（此时两边都读到
同一份旧文件），再让 A 写，然后断言 B 在不重建的前提下也能看到。
如果反过来先写后构造，B 在构造期就吃到了值，考不到 `_refresh()`。这是
前两批踩过的坑，见 state 文件。

另一类门禁考"写前刷新"：A 写完 → B 也要写 → 两边的内容必须都在。
只做读前同步时，B 攥着旧快照整份覆盖，A 写的就真的没了（不是看不到）。
"""

import json
from datetime import datetime, timedelta

import pytest

from src.models.emotion_state import EmotionState


def _memories_dir(tmp_path, monkeypatch):
    """把各服务模块里的 data_root 换成 tmp 目录。

    九个服务都是模块级 `from ..utils.path_utils import data_root`，
    改 path_utils.data_root 对已导入的名字无效，必须逐个换。
    """
    root = tmp_path / "data"
    (root / "memories").mkdir(parents=True, exist_ok=True)
    root_fn = lambda: root
    for mod in (
        "rhythm_analyzer", "topic_chain", "quality_scorer", "persona_evolution",
        "milestone_service", "daily_briefing", "correction_learner",
        "emotion_anchor", "personality_core",
    ):
        monkeypatch.setattr(f"src.services.{mod}.data_root", root_fn)
    return root / "memories"


def _file(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- G-S7 节奏


def test_gs7_rhythm_is_shared_between_instances(tmp_path, monkeypatch):
    """A 记的那条消息，B 不重建也要算进统计里。"""
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.rhythm_analyzer import RhythmAnalyzer

    a = RhythmAnalyzer("银狼")
    b = RhythmAnalyzer("银狼")
    assert b.get_analysis() == {"status": "数据不足"}

    a.record_user_message("今天好累啊")
    # B 从未重建；走公开 API 读，必须看到 A 刚写的那条
    analysis = b.get_analysis()
    assert analysis.get("total_sessions") == 1, "第二次构造的实例读不到别人的写入"
    assert analysis.get("avg_daily_messages") == 1.0
    assert sum(b._data["hourly_counts"].values()) == 1


def test_gs7b_rhythm_writes_do_not_clobber(tmp_path, monkeypatch):
    """两边各记一条，文件里必须是 2 条，而不是后写的 1 条。"""
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.rhythm_analyzer import RhythmAnalyzer

    a = RhythmAnalyzer("银狼")
    b = RhythmAnalyzer("银狼")

    a.record_user_message("第一条")
    b.record_user_message("第二条")   # 不先刷新就会用旧快照整份覆盖

    data = _file(mem / "银狼_rhythm.json")
    assert sum(data["hourly_counts"].values()) == 2, "写前没刷新：A 记的那条被整份覆盖掉了"


# ---------------------------------------------------------------- G-S8 话题


def test_gs8_topic_chain_is_shared(tmp_path, monkeypatch):
    """A 聊出的话题，B 也要认得，否则她会在 QQ 上问"我们刚才聊到哪了"。"""
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.topic_chain import TopicChain

    a = TopicChain("银狼")
    b = TopicChain("银狼")

    a.update("我今天想去吃火锅")
    assert b.get_current_topic(), "B 看不到 A 聊出的话题"
    assert "美食" in (b.get_context_text() or ""), "B 注入的话题链是空的"


def test_gs8b_topic_writes_do_not_clobber(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.topic_chain import TopicChain

    a = TopicChain("银狼")
    b = TopicChain("银狼")
    a.update("我想吃火锅")
    b.update("明天要下雨")
    chain = _file(mem / "银狼_topics.json")["chain"]
    assert len(chain) == 2, f"两条话题只剩 {len(chain)} 条，写前没刷新"
    assert any("火锅" in c["msg"] for c in chain)


# ---------------------------------------------------------------- G-S9 评分


def test_gs9_quality_scores_are_shared(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.quality_scorer import QualityScorer

    a = QualityScorer("银狼")
    b = QualityScorer("银狼")

    a.score_exchange("你好", "嗯。")
    assert b.get_report(days=7)["total_exchanges"] == 1, "B 看不到 A 评的那一轮"


def test_gs9b_quality_writes_do_not_clobber(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.quality_scorer import QualityScorer

    a = QualityScorer("银狼")
    b = QualityScorer("银狼")
    a.score_exchange("你好", "嗯。")
    b.score_exchange("在吗", "在。")
    data = _file(mem / "银狼_quality.json")
    assert len(data["scores"]) == 2, "写前没刷新：一半的评分记录被覆盖"


# ---------------------------------------------------------- G-S10 人格进化


def test_gs10_evolution_is_shared(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.persona_evolution import PersonaEvolution

    a = PersonaEvolution("银狼")
    b = PersonaEvolution("银狼")

    a.record_interaction("snark")
    # 走公开 API 触发 _refresh，再看内部状态（直接读 _data 不会刷新）
    b.get_evolution_report()
    assert b._data["interaction_stats"]["total_exchanges"] == 1, "B 看不到 A 记的互动"


def test_gs10b_evolution_writes_do_not_clobber(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.persona_evolution import PersonaEvolution

    a = PersonaEvolution("银狼")
    b = PersonaEvolution("银狼")
    a.record_interaction("snark")
    b.record_interaction("care")
    stats = _file(mem / "银狼_evolution.json")["interaction_stats"]
    assert stats["total_exchanges"] == 2, "写前没刷新：一次互动被吞掉"
    assert stats["snark_count"] == 1 and stats["care_count"] == 1


# ------------------------------------------------------------ G-S11 里程碑


def test_gs11_milestone_is_not_unlocked_twice(tmp_path, monkeypatch):
    """"初次相遇"只能庆祝一次：桌面端解锁过，QQ 侧不能再弹一遍。"""
    _memories_dir(tmp_path, monkeypatch)
    from src.services.milestone_service import MilestoneService

    a = MilestoneService("银狼")
    b = MilestoneService("银狼")

    first = a.check(exchange_count=1, current_stage="stranger")
    assert any(m["id"] == "first_chat" for m in first)

    again = b.check(exchange_count=1, current_stage="stranger")
    assert not any(m["id"] == "first_chat" for m in again), \
        "B 没看到 A 解锁过，同一条里程碑庆祝了两遍"


def test_gs11b_milestone_chat_days_are_shared(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.milestone_service import MilestoneService

    a = MilestoneService("银狼")
    b = MilestoneService("银狼")
    a.check(exchange_count=1, current_stage="stranger")
    b.check(exchange_count=2, current_stage="stranger")
    days = _file(mem / "银狼_milestones.json")["chat_days"]
    assert len(days) == 1, "同一天被记成两个聊天日，连续天数会算错"


# -------------------------------------------------------------- G-S12 早报


def test_gs12_briefing_is_not_repeated_same_day(tmp_path, monkeypatch):
    """今天说过开场白，QQ 侧就不能再说一遍 —— 否则同一天被问候两次。"""
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.daily_briefing import DailyBriefing

    a = DailyBriefing("银狼")
    b = DailyBriefing("银狼")
    assert b.should_show_briefing() is True

    text = a.generate()
    assert text, "早报没生成，后面测不到"
    assert b.should_show_briefing() is False, "B 看不到 A 今天已经说过早报"


# ------------------------------------------------------------ G-S13 纠错


def test_gs13_corrections_are_shared(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.correction_learner import CorrectionLearner

    a = CorrectionLearner("银狼")
    b = CorrectionLearner("银狼")

    a.record_edit("我们今天去玩", "我们今天去玩吧")
    assert b.get_stats()["total"] == 1, "B 看不到 A 记的纠错"


def test_gs13b_correction_writes_do_not_clobber(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.correction_learner import CorrectionLearner

    a = CorrectionLearner("银狼")
    b = CorrectionLearner("银狼")
    a.record_edit("a", "b")
    b.record_edit("c", "d")
    data = _file(mem / "银狼_corrections.json")
    assert len(data["corrections"]) == 2, "写前没刷新：一条纠错被覆盖"


# ---------------------------------------------------------- G-S14 情感锚点


def test_gs14_anchors_are_shared(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.emotion_anchor import EmotionAnchor

    a = EmotionAnchor("银狼")
    b = EmotionAnchor("银狼")

    a.check_and_create("我受不了了", "怎么了",
                       emotion_valence=-0.8, emotion_intensity=0.9,
                       emotion_discrete="难过")
    # recall() 内部会 _refresh()，所以用公开 API 探而不是读 _anchors
    found = b.recall("难过", limit=2)
    assert found, "B 回忆不出 A 记下的锚点"
    assert len(b._anchors) == 1, "B 看不到 A 记下的那个时刻"


def test_gs14b_anchor_writes_do_not_clobber(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.emotion_anchor import EmotionAnchor

    a = EmotionAnchor("银狼")
    b = EmotionAnchor("银狼")
    a.check_and_create("我受不了了", "怎么了", -0.8, 0.9, "难过")

    # 1 分钟去重窗口是为了防同一句话连弹两次；这里要考的是"覆盖"，
    # 把已有锚点的时间推到 5 分钟前，让 B 那条走得过去重。
    path = mem / "银狼_anchors.json"
    data = _file(path)
    data["anchors"][0]["timestamp"] = (
        datetime.now() - timedelta(minutes=5)
    ).isoformat()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    b.check_and_create("太开心了", "哈哈", 0.9, 0.9, "开心")
    data = _file(path)
    assert len(data["anchors"]) == 2, "写前没刷新：一个锚点被覆盖"


# ---------------------------------------------------------- G-S15 人格核心


def test_gs15_personality_drives_are_shared(tmp_path, monkeypatch):
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.personality_core import PersonalityCore

    a = PersonalityCore("银狼")
    b = PersonalityCore("银狼")

    happy = EmotionState(valence=0.9, arousal=0.7, dominance=0.2,
                         discrete="开心", intensity=0.9, confidence=0.8)
    a.update(happy, mood="happy", interaction_quality=0.9)
    # 落盘时 to_dict() 会 round(3)，所以比对精度放到 1e-3
    assert b.drives.curiosity == pytest.approx(a.drives.curiosity, abs=1e-3), \
        "B 读到的驱动力还是开局那份"


def test_gs15b_personality_update_accumulates(tmp_path, monkeypatch):
    """两边各更新一次，效果必须叠加 —— 而不是各自从基线重算后覆盖。"""
    mem = _memories_dir(tmp_path, monkeypatch)
    from src.services.personality_core import PersonalityCore

    a = PersonalityCore("银狼")
    b = PersonalityCore("银狼")
    base = a.drives.curiosity

    happy = EmotionState(valence=0.9, arousal=0.7, dominance=0.2,
                         discrete="开心", intensity=0.9, confidence=0.8)
    a.update(happy, mood="happy", interaction_quality=0.9)
    after_a = a.drives.curiosity
    b.update(happy, mood="happy", interaction_quality=0.9)

    assert after_a > base, "前提：一次高质量交互应当抬高好奇心"
    # 判据用 history 条数，不用 curiosity：
    # curiosity 会被 _decay_toward_baseline 往基线拉，B 从旧基线重算也可能
    # 碰巧跨过门槛，测不出"有没有读到对方那条"。history 是纯追加，只增不减。
    data = _file(mem / "银狼_core.json")
    assert len(data["history"]) == 2, (
        "写前没刷新：B 把 A 那条历史覆盖掉了（应为 2 条，实际 %d 条）"
        % len(data["history"])
    )
    assert b.drives.curiosity > base, "B 也应当在自己的基础上往前走"
