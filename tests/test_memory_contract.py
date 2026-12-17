# -*- coding: utf-8 -*-
"""S8 记忆注入契约 + 三档 门禁（2026-12-10）

变异点（改坏实现，本文件应红）：
  M1 若恢复 JSON 事实或历史注入，会重复 SQL 记忆并绕过联系人过滤。
  M2 旧数据核对时仍要过滤问句和 tone_only，不能作为待补事实。
  M3 format_related_memories 去掉契约行
     → test_retrieval_section_declares_contract 红
  M4 去掉 uncertain 分支（age>30 and sig<0.6）
     → test_old_low_significance_is_marked_uncertain 红
"""
from datetime import datetime, timedelta

from src.core.prompt_builder import format_related_memories
from src.services.memory_service import MEMORY_CONTRACT, MemoryService

NOW = datetime(2026, 12, 10, 12, 0, 0)


def _data(**over):
    d = {"total_exchanges": 42, "bond": 50, "facts": [], "preferences": [],
         "history": [], "topics": [], "ai_insights": []}
    d.update(over)
    return d


def _ctx(monkeypatch, data, query=None):
    ms = MemoryService()
    monkeypatch.setattr(ms, "_load", lambda persona: data)
    return ms.build_context("普瑞塞斯", query=query)


def test_facts_section_declares_contract(monkeypatch):
    data = _data(facts=[{"text": "他在学剪辑", "count": 2,
                         "first_seen": "2026-12-01"}])
    out = _ctx(monkeypatch, data)
    assert "你知道的关于他的事" not in out and "他在学剪辑" not in out
    row = _row(1, .8, kind="fact", user_msg="他在学剪辑")
    assert MEMORY_CONTRACT in format_related_memories([row], now=NOW)
    assert format_related_memories([row], now=NOW).count("他在学剪辑") == 1


def test_tone_facts_are_not_restated(monkeypatch):
    data = _data(facts=[
        {"text": "他在学剪辑", "count": 3, "first_seen": "2026-12-01"},
        {"text": "袜子洗丢了", "count": 1, "tone_only": True,
         "first_seen": "2026-06-01"},
    ])
    out = _ctx(monkeypatch, data)
    mention, tone = MemoryService._split_fact_tiers(data["facts"])
    assert mention == ["他在学剪辑"] and tone == ["袜子洗丢了"]
    assert "他在学剪辑" not in out
    assert "袜子洗丢了" not in out, "tone 档复述了原句 —— 等于编造"
    assert "近日琐事的旧印象" not in out


def test_retrieval_section_declares_contract():
    out = format_related_memories([], now=NOW)
    assert out.startswith("## 相关的过往记忆")
    assert MEMORY_CONTRACT in out


def _row(days_old, sig, **over):
    r = {"user_msg": "我最近在玩银河城", "ai_msg": "好玩吗",
         "category": "娱乐", "emotion": "中性", "proactive_use": "yes",
         "significance": sig,
         "timestamp": (NOW - timedelta(days=days_old)).isoformat()}
    r.update(over)
    return r


def test_old_low_significance_is_marked_uncertain():
    out = format_related_memories([_row(90, 0.3)], now=NOW)
    assert "这条没把握" in out


def test_expired_code_cannot_answer_current_query(monkeypatch, memory_prompt_base):
    from unittest.mock import Mock
    from src.core.prompt_builder import PromptBuilder
    from src.services.memory_retriever import HybridMemoryRetriever

    old = _row(90, .9, id=7, user_msg="四号柜，取件码5271，今晚失效。", ai_msg="记住了5271")
    fresh = _row(0, .5, id=8, user_msg="取件码7390，今天有效。", ai_msg="好",
                 timestamp=datetime.now().isoformat())
    monkeypatch.setattr(HybridMemoryRetriever, "retrieve_with_trace",
                        lambda *a, **kw: dict(rows=[old, fresh], trace={"blocked": []}))
    evidence = {}
    def ask(q):
        return PromptBuilder.build(memory_prompt_base, "银狼", user_query=q, storage=Mock(),
                                   reply_evidence=evidence)

    assert "5271" in ask("以前四号柜那次取件码是多少？")
    out = ask("我今天的取件码是多少？")
    assert "5271" not in out and "7390" in out
    assert evidence["memory_ids"] == [8]
    assert dict(id=7, reason="expired") in evidence["memory_trace"]["blocked"]


def test_recent_or_important_is_not_marked_uncertain():
    out_new = format_related_memories([_row(1, 0.3)], now=NOW)
    out_hi = format_related_memories([_row(90, 0.9)], now=NOW)
    assert "这条没把握" not in out_new
    assert "这条没把握" not in out_hi


# ── 2026-12-11：注入质量（问题单 Q11 两条）────────────────────────────
_NOISE_QUESTIONS = [
    "我平时吃甜点会配什么饮料",              # 疑问词夹在短语中间
    "帮我看看我的星座今天运势",              # 请求句，无问号
    "我今天提到过一个朋友跟我借钱，我当时说不知道怎么拒绝，你觉得我该借吗",
    "我今天给你出过一个谜语，谜底你猜出来了吗",
    "我今天说过一个关于猫的场景，是在哪儿",  # 时间副词插在主语与动词之间
]
_REAL_FACTS = [
    "我最近在学做饭",
    "我养的那盆绿萝又黄了两片叶子",
]


def test_questions_never_reach_the_facts_section(monkeypatch):
    """问句/请求句不能进「你知道的关于他的事」—— 念出来就是无中生有。

    这五条是 2026-12-11 从真实 `data/memories/大肥鱼.json` 里抓到的实际漏判，
    当时 17 行注入里有 5 行是问句（29%）。
    """
    facts = ([{"text": t, "count": 1, "first_seen": "2026-12-01"}
              for t in _NOISE_QUESTIONS]
             + [{"text": t, "count": 2, "first_seen": "2026-12-01"}
                for t in _REAL_FACTS])
    out = _ctx(monkeypatch, _data(facts=facts))
    for noise in _NOISE_QUESTIONS:
        assert noise not in out, f"问句进了事实段：{noise}"
    ranked = MemoryService._rank_facts(facts)
    assert [r["text"] for r in ranked] == _REAL_FACTS
    for real in _REAL_FACTS:
        assert real not in out


def test_duplicate_history_lines_are_injected_once(monkeypatch, tmp_path, memory_prompt_base):
    """同一轮被记两次（重试/双写）时，注入段不许出现两行一模一样的「他: …」。"""
    line = {"user": "电梯停了一层，门开了却没有人进来。",
            "ai": "这我听见了。", "emotion": "中性"}
    other = {"user": "以后闲聊别接梗了。", "ai": "这我听见了。", "emotion": "中性"}
    from src.core.prompt_builder import PromptBuilder
    from src.services.storage_service import StorageService
    history = [line, other, dict(line)]
    ms = MemoryService()
    monkeypatch.setattr(ms, "_load", lambda persona: _data(history=history))
    db = StorageService(tmp_path / "test.db")
    for entry in history:
        db.save_memory("角色", entry["user"], entry["ai"], ["电梯", "接梗"], significance=.9)
    out = PromptBuilder.build(memory_prompt_base, "角色", mem=ms, storage=db, user_query="电梯接梗")
    assert out.count("电梯停了一层") == 1
    assert out.count("以后闲聊别接梗了") == 1




def test_single_context_does_not_reread_history_or_repeat_legacy(monkeypatch):
    """撤回入口合并会读取整库并把旧偏好/原话带回提示词。"""
    from unittest.mock import Mock
    ms = MemoryService()
    data = _data(facts=[{"text": "他住在旧城"}], topics=["星空"],
                 history=[dict(user="旧原话", ai="旧回复")],
                 preferences=[dict(key="喜欢", value="旧偏好")])
    monkeypatch.setattr(ms, "_load", lambda persona: data)
    store = Mock()
    out = ms.build_context("角色")
    assert "旧" not in out and "42轮" in out and "星空" in out
    assert ms.build_deep_context("角色", "旧", store) == out
    store.get_all_messages_for_learning.assert_not_called()
    assert data["history"][0]["user"] == "旧原话"


def test_legacy_coverage_reports_unmatched_without_importing_it(tmp_path, memory_prompt_base):
    """恢复 JSON 注入会重复画像/SQL，去掉归属过滤会把他人私聊算作可用来源。"""
    from src.core.prompt_builder import PromptBuilder
    from src.services.storage_service import StorageService
    from src.services.user_profile import UserProfile
    ms = MemoryService()
    profile = UserProfile("角色", path=tmp_path / "profile.json")
    profile.update_from_message("我住在杭州。我喜欢摄影。")
    ms._dir = tmp_path
    ms._save("角色", _data(facts=[dict(text="他住在杭州"), dict(text="给小猫取名豆包"),
                                  dict(text="仅旧文件"), dict(text="其他联系人")],
                         preferences=[dict(key="喜欢", value="摄影")],
                         history=[dict(user="给小猫取名豆包", ai="记住了")]))
    before = ms._path("角色").read_bytes()
    db = StorageService(tmp_path / "case.db")
    db.save_memory("角色", "给小猫取名豆包", "记住了", ["小猫", "豆包"], owner_id="owner:角色")
    db.save_memory("角色", "其他联系人", "好的", ["小猫"], owner_id="qq:B")
    assert ms.legacy_coverage("角色", profile=profile, storage=db) == {
        "facts": {"total": 4, "unmatched": 2}, "preferences": {"total": 1, "unmatched": 0},
        "history": {"total": 1, "unmatched": 0}}
    prompt = PromptBuilder.build(memory_prompt_base, "角色", user_profile=profile, mem=ms,
                                 user_query="小猫豆包", storage=db)
    for text in ("他住在杭州", "摄影", "给小猫取名豆包"):
        assert prompt.count(text) == 1
    assert "仅旧文件" not in prompt and "其他联系人" not in prompt
    assert ms._path("角色").read_bytes() == before
    assert len(db.fetch_memory_ids("角色")) == 2


def test_profile_fact_is_not_repeated_or_charged_to_sql(monkeypatch, memory_prompt_base):
    """恢复双重来源后同一事实会出现两次，画像还会被误记为 SQL 使用。"""
    from types import SimpleNamespace
    from unittest.mock import Mock
    from src.core.prompt_builder import PromptBuilder
    from src.services.memory_retriever import HybridMemoryRetriever
    row = _row(0, .9, kind="fact", user_msg="他住在杭州", ai_msg="（已记下）", id=7)
    monkeypatch.setattr(HybridMemoryRetriever, "retrieve_with_trace",
                        lambda *a, **kw: dict(rows=[row], trace={"blocked": []}))
    db, evidence = Mock(), {}
    out = PromptBuilder.build(memory_prompt_base, "银狼", user_query="杭州", storage=db,
                              user_profile=SimpleNamespace(get_profile_text=lambda: "- 他住在杭州"),
                              reply_evidence=evidence)
    assert out.count("他住在杭州") == 1 and not evidence["memory_ids"]
    assert evidence["memory_trace"]["blocked"] == [dict(id=7, reason="duplicate")]
    db.note_injection.assert_called_once_with([])
