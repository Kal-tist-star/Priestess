"""回归门禁：摘要串会话、升级重放或反复降权时必须失败。"""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.core.chat_parts.prompt_context import PromptContextMixin
from src.models.chat_message import ChatMessage, ChatSession
from src.services.episodic_memory import Episode, EpisodicMemory
from src.services.storage_memory import _source_weight
from src.services.storage_service import StorageService
from src.services.summary_service import SummaryService
from src.services.write_gate import WriteGate


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr("src.services.episodic_memory.data_root", lambda: tmp_path)
    return StorageService(db_path=str(tmp_path / "lifecycle.db"))


def memories(db):
    with db._get_connection() as c:
        return [dict(r) for r in c.execute("SELECT * FROM memories ORDER BY id")]


def session(db, name="A"):
    s = ChatSession(name, "测试会话", "角色", metadata={"contact_id": "qq:" + name})
    for i in range(30):
        s.add_message(ChatMessage("user" if i % 2 == 0 else "assistant", f"第{i}条青岛旅行计划"))
    assert db.save_session(s)
    return s


SUMMARY = "用户计划去青岛参加读书会，还要带上望远镜。"
PM = SimpleNamespace(get_persona=lambda name: SimpleNamespace())


def test_summary_keeps_original_session_and_scope_after_switch(db):
    first, other = session(db), session(db, "B")
    cm = PromptContextMixin()
    cm.current_session = first
    cm.persona_manager = PM
    cm.api_client = SimpleNamespace(chat=AsyncMock(return_value=SUMMARY))
    task = cm._summarize_conversation("角色", first, db, "qq:A")
    cm.current_session = other
    asyncio.run(task)
    assert db.load_session("A").metadata["summary_offset"] == 15
    assert "summary_text" not in db.load_session("B").metadata
    assert first.metadata["summary_text"] == SUMMARY
    row, = memories(db)
    assert (row["session_id"], row["owner_id"], row["kind"]) == ("A", "qq:A", "summary")
    assert row["significance"] == 0.7
    assert db.search_memories("角色", ["青岛"], owner_id="qq:A")
    assert not db.search_memories("角色", ["青岛"], owner_id="qq:B")


def test_summary_retry_is_idempotent_per_session_and_offset(db):
    gate = WriteGate(db)
    p = dict(persona_id="角色", user_msg=SUMMARY, session_id="A", summary_offset=15)
    for sid, offset in [("A", 15), ("A", 15), ("B", 15), ("A", 35)]:
        args = dict(p, session_id=sid, summary_offset=offset)
        assert gate.admit_memory(args, "qq:A", source="summary")[2]
    assert [r["evidence_count"] for r in memories(db)] == [1, 1, 1]


def test_failed_indexing_preserves_summary_and_stale_response_is_ignored(db, monkeypatch):
    original = session(db)
    api = SimpleNamespace(chat=AsyncMock(return_value=SUMMARY))
    monkeypatch.setattr(db, "save_memory", lambda **kw: (None, False))
    async def run():
        return await SummaryService.summarize(original, api, PM, "角色", storage=db, owner_id="qq:A")
    assert asyncio.run(run())
    assert db.load_session("A").metadata["summary_text"] == SUMMARY
    assert not memories(db)
    original.messages.extend([ChatMessage("user", "新消息")] * 20)

    async def change(**kwargs):
        original.metadata.update(summary_offset=36, summary_text="更新的摘要")
        assert db.save_session(original)
        return "这条过期的摘要不应覆盖新进度。"

    api.chat = change
    assert not asyncio.run(run())
    assert db.load_session("A").metadata["summary_text"] == "更新的摘要"


def test_failed_summary_or_wrong_contact_does_not_write(db):
    original = session(db)
    api = SimpleNamespace(chat=AsyncMock(return_value=SUMMARY))
    assert not asyncio.run(SummaryService.summarize(original, api, PM, "角色",
                                                    storage=db, owner_id="qq:B"))
    api.chat.assert_not_awaited()
    api.chat.side_effect = TimeoutError()
    assert not asyncio.run(SummaryService.summarize(original, api, PM, "角色",
                                                    storage=db, owner_id="qq:A"))
    assert not memories(db) and "summary_text" not in original.metadata


def episode(store, hours=25, uses=2):
    ep = Episode(timestamp=(datetime.now() - timedelta(hours=hours)).isoformat(),
                 user_msg="我答应下周带望远镜一起看英仙座流星雨。",
                 ai_msg="我们先找个视野开阔的地方。", used_count=uses, significance=0.9)
    store._episodes.append(ep)
    store._save()
    return ep


def test_short_term_episode_fades_after_72h(db):
    store = EpisodicMemory("角色")
    episode(store, 73, 0)
    episode(store, 71, 0)
    episode(store, 90, 1)
    for _ in range(2):
        loaded = EpisodicMemory("角色")
        assert [ep.significance for ep in loaded._episodes] == [0.45, 0.9, 0.9]


def test_promotion_boundaries_and_restart(db):
    store = EpisodicMemory("角色", "qq:A")
    episode(store, 23, 4)
    episode(store, 50, 1)
    eligible = episode(store)
    assert store.promote_due(db) == 1
    assert eligible.promoted
    assert EpisodicMemory("角色", "qq:A").promote_due(db) == 0
    row, = memories(db)
    assert (row["owner_id"], row["kind"], row["significance"]) == ("qq:A", "promoted", 1.0)


def test_promotion_reuses_only_same_owner_and_survives_missing_json_ack(db, monkeypatch):
    store = EpisodicMemory("角色", "qq:A")
    ep = episode(store)
    payload = dict(persona_id="角色", user_msg=ep.user_msg, ai_msg=ep.ai_msg, significance=0.45)
    for owner in ("qq:B", "qq:A"):
        assert WriteGate(db).admit_memory(payload, owner)[0]
    monkeypatch.setattr(store, "_save", lambda: (_ for _ in ()).throw(OSError("写入失败")))
    assert not store.promote(ep, db)
    assert not ep.promoted
    assert EpisodicMemory("角色", "qq:A").promote_due(db) == 1
    assert [(r["owner_id"], r["evidence_count"], r["significance"]) for r in memories(db)] == [
        ("qq:B", 1, 0.45), ("qq:A", 2, 0.45)]


def test_promotion_retry_and_weights(db, monkeypatch):
    store = EpisodicMemory("角色")
    ep = episode(store)
    with monkeypatch.context() as m:
        m.setattr(db, "save_memory", lambda **kw: (None, False))
        assert not store.promote(ep, db)
    assert not ep.promoted and store.promote(ep, db)
    assert memories(db)[0]["owner_id"] == "owner:角色"
    assert [_source_weight({"kind": k}) for k in ("summary", "fact", "promoted", "utterance")] == [
        0.6, 0.6, 1.0, 1.0]


def test_retrieval_dedup_before_cut_and_protect_corrections():
    """17 条重复不能占完候选池，数字变化和否定句不能当成近重复。"""
    from src.services.memory_retriever import HybridMemoryRetriever
    text = "我已经决定以后每个月都去两次城南新开的游泳馆练习游泳，每次游1000米"
    variants = [text] * 17 + [text + "呀", text.replace("1000", "1500"),
                             text.replace("都去", "不去"), "我还报名了一个游泳训练营"]
    candidates = [dict(id=i, user_msg=v, ai_msg="注意做好热身运动。") for i, v in enumerate(variants)]
    storage = SimpleNamespace(search_memories=lambda *a, limit, **kw: candidates[:limit])
    out = HybridMemoryRetriever().retrieve_with_trace("游泳", "角色", storage, limit=4)
    assert [r["id"] for r in out["rows"]] == [0, 18, 19, 20]
    assert len([x for x in out["trace"]["blocked"] if x["reason"] == "duplicate"]) == 17


def test_short_query_only_borrows_current_contact_topics(db):
    from src.services.memory_retriever import HybridMemoryRetriever
    for owner, topic in (("qq:A", "长笛"), ("qq:B", "陶笛"), ("qq:A", "竖琴"), ("qq:A", "古琴")):
        payload = dict(persona_id="角色", user_msg=f"我上周开始和老师学习演奏{topic}。",
                       ai_msg="练习的时候要放松。", topics=[topic], keywords=[topic])
        assert WriteGate(db).admit_memory(payload, owner)[0]
    out = HybridMemoryRetriever().retrieve_with_trace("那个呢", "角色", db, owner_id="qq:A")
    assert out["trace"]["context_topics"] == ["古琴", "竖琴"]
    assert all("陶笛" not in r["user_msg"] for r in out["rows"])


def test_retrieval_budget_reports_only_rendered_rows():
    from src.core.prompt_builder import estimate_tokens, format_related_memories
    rows = [dict(id=i, user_msg=f"原话{i}" + "长" * 70, ai_msg="答" * 70) for i in range(12)]
    shown = []
    text = format_related_memories(rows, max_tokens=550, included=shown)
    assert 3 <= len(shown) <= 8 and estimate_tokens(text) <= 550
    assert shown == rows[:len(shown)]
    assert all((f"原话{r['id']}长" in text) == (r in shown) for r in rows)
    assert format_related_memories(rows, max_tokens=2) == ""


def test_summary_not_presented_as_a_quote():
    from src.core.prompt_builder import format_related_memories
    text = format_related_memories([dict(kind="summary", user_msg=SUMMARY, ai_msg="")])
    assert "摘要" in text and "他曾经说" not in text and "你回" not in text


def test_feedback_blocks_old_summary_late_index_and_episode(db):
    from src.services.memory_feedback import save_rule
    first = session(db)
    api = SimpleNamespace(chat=AsyncMock(return_value=SUMMARY))
    assert asyncio.run(SummaryService.summarize(first, api, PM, "角色",
                                                storage=db, owner_id="qq:A"))
    store = EpisodicMemory("角色", "qq:A")
    ep = episode(store)
    save_rule(db, "角色", "qq:A", "turn:A:test", "A", "test", ep.user_msg, ep.ai_msg)
    assert memories(db)[0]["proactive_use"] == "no"
    late = dict(persona_id="角色", session_id="A", summary_offset=20, user_msg=SUMMARY)
    assert not WriteGate(db).admit_memory(late, "qq:A", source="summary")[2]
    assert not store.promote(ep, db)
    assert len(memories(db)) == 1
    assert asyncio.run(SummaryService.summarize(first, api, PM, "角色",
                                                storage=db, owner_id="qq:A"))
    assert len(memories(db)) == 2


def test_promotion_distinguishes_long_text_with_same_prefix(db, monkeypatch):
    store = EpisodicMemory("角色", "qq:A")
    monkeypatch.setattr(store, "_calculate_significance", lambda *a: 0.8)
    monkeypatch.setattr(store, "_auto_tag", lambda *a: [])
    emotion = SimpleNamespace(discrete="开心", valence=0.7, intensity=0.6)
    text = "我去参加了这个月的合唱比赛，" * 18
    for ending in ("拿了金奖", "拿了银奖"):
        payload = dict(persona_id="角色", user_msg=text + ending, ai_msg="真不错！")
        assert WriteGate(db).admit_memory(payload, "qq:A")[0]
    ep = store.try_encode(text + "拿了金奖", "真不错！", emotion)
    ep.timestamp = (datetime.now() - timedelta(hours=30)).isoformat()
    ep.used_count = 2
    store._save()
    assert store.promote_due(db) == 1
    assert [r["evidence_count"] for r in memories(db)] == [2, 1]


def test_progress_favors_recent_update_without_reordering_ordinary_question():
    from src.services.memory_retriever import HybridMemoryRetriever
    rows = [dict(id=i, user_msg=text, ai_msg="收到", significance=score,
                 timestamp=(datetime.now() - timedelta(days=days)).isoformat())
            for i, text, score, days in [(1, "陶艺比赛准备报名", 1, 8), (2, "陶艺比赛入围了", 0.3, 1)]]
    storage = SimpleNamespace(search_memories=lambda *a, **kw: rows)
    retriever = HybridMemoryRetriever()
    assert retriever.retrieve("陶艺比赛", "角色", storage)[0]["id"] == 1
    assert retriever.retrieve("陶艺比赛后来怎么样了", "角色", storage)[0]["id"] == 2
    rows[0]["used_count"] = 1
    for query in ("陶艺比赛最近怎么样", "近期陶艺比赛有什么进展"):
        assert retriever.retrieve(query, "角色", storage)[0]["id"] == 2
    assert retriever.retrieve("陶艺比赛", "角色", storage)[0]["id"] == 1


def test_desktop_prompt_excludes_other_contacts_summary_and_keeps_legacy_rows(db, monkeypatch, memory_prompt_base):
    from src.core.prompt_builder import PromptBuilder
    monkeypatch.delenv("PURESIS_SEMANTIC", raising=False)
    db.save_memory("角色", "青岛旧记录里的风筝", "风筝很好看", ["青岛"])
    payload = dict(persona_id="角色", session_id="A", summary_offset=5, user_msg=SUMMARY,
                   keywords=["青岛"])
    mid = WriteGate(db).admit_memory(payload, "qq:A", source="summary")[2]
    assert mid
    evidence = {}
    prompt = PromptBuilder.build(base_prompt=memory_prompt_base, persona_name="角色", storage=db,
                                 user_query="青岛旅行", reply_evidence=evidence)
    assert "风筝" in prompt
    assert "读书会" not in prompt and mid not in evidence["memory_ids"]
    assert not db.search_memories("角色", ["青岛"], owner_id="qq:B")


def test_private_prompt_uses_captured_contact_even_for_trusted_speaker(db, monkeypatch, memory_prompt_base):
    from src.core.contact_context import ContactContext
    from src.core.prompt_builder import PromptBuilder
    monkeypatch.delenv("PURESIS_SEMANTIC", raising=False)
    payload = dict(persona_id="角色", session_id="A", summary_offset=5, user_msg=SUMMARY,
                   keywords=["青岛"])
    mid = WriteGate(db).admit_memory(payload, "qq:A", source="summary")[2]
    payload.update(session_id="B", user_msg="用户曾在青岛参加沙滩排球比赛。")
    assert WriteGate(db).admit_memory(payload, "qq:B", source="summary")[2]
    evidence = {}
    prompt = PromptBuilder.build(base_prompt=memory_prompt_base, persona_name="角色", storage=db,
                                 user_query="青岛旅行", reply_evidence=evidence,
                                 contact_context=ContactContext(owner_id="qq:A", trust_tier=0))
    assert "读书会" in prompt and "排球" not in prompt
    assert evidence["memory_ids"] == [mid]
    assert evidence["excerpts"][str(mid)].startswith("会话摘要")


def test_background_maintenance_retries_after_worker_failure(db, monkeypatch):
    store = EpisodicMemory("角色", "qq:A")
    episode(store)
    assert store.needs_maintenance() is True
    with monkeypatch.context() as m:
        m.setattr(store, "promote_due", lambda *_: (_ for _ in ()).throw(OSError("忙")))
        asyncio.run(store.maintain_in_background(db))
    assert store.needs_maintenance() is True
    asyncio.run(store.maintain_in_background(db))
    assert not store.needs_maintenance()
    assert len(memories(db)) == 1
