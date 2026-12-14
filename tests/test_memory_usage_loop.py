# -*- coding: utf-8 -*-
"""回访闭环门禁（2026-10-27）—— "真用上"才算数

此前强化信号挂在检索上：被检索到就 recall_count+1，检索器按它加分、
遗忘按它放慢 —— 越查越靠前的滚雪球回路，与她有没有真用上无关。
本批把信号换成 used_count（回复里真用上才 +1），本文件钉死：

  G-MU1 检索只记遥测：search_memories 后 used_count 恒 0（recall_count 是遥测，可以动）
  G-MU2 对账只认真用上：回复含独特词 → used_count+1 落库
  G-MU3 宁漏勿误：无关回复 / 单个 2 字短词命中 → 不 +1
  G-MU4 加分换信号：同分量两记忆，used 高者检索在前
  G-MU5 账只对一次：confirm 清台账，二次对账不重复 +1
  G-MU6 episodic 想起不计数：maybe_recall 后两个计数都不动，对账才动
  G-MU7 抗遗忘换信号：get_episodes_for_prompt 按 used_count 放慢衰减
  G-MU8 接线存在：prompt_builder 记账、chat_manager 两条回复路径对账（AST）

变异方式（应让对应条变红）:
  · confirm_reply_usage 里把 UPDATE 目标列改回 recall_count → G-MU2 红
  · is_used 阈值放宽到"1 个短词就算" → G-MU3 红
  · retriever 加分改回 recall_count → G-MU4 红（search 时 recall_count 已 +1，
    两行同升，排序不变——所以 G-MU4 用"检索后未对账"的库，recall_count 相同）
  · confirm 不清 _last_injected / _last_recalled → G-MU5 / G-MU6 红
  · half_life 改回 recalled_count → G-MU7 红
  · 删掉任一接线点 → G-MU8 红
"""

import ast
import asyncio
import os
from pathlib import Path

import pytest

from src.services.episodic_memory import Episode, EpisodicMemory
from src.services.memory_retriever import HybridMemoryRetriever
from src.services.memory_usage import is_used, row_tokens, usage_hits
from src.services.storage_service import StorageService
from src.models.emotion_state import EmotionState

ROOT = Path(__file__).resolve().parent.parent


def _ts(days_ago: float = 0.0) -> str:
    """相对现在的时间戳。

    写死绝对日期会让用例随真实时间腐化：`maybe_recall` 的关联分里时间项占
    10%，半衰期 14 天。本文件的 Episode 曾钉在 2026-10-26T10:00:00，到
    2026-11-26 10:00 之后 days_ago 从 30 变 31，分数由 0.6003 掉到 0.5996，
    正好跌破 `maybe_recall` 的 0.6 阈值 —— 同一份代码，晚一分钟跑就红。
    """
    from datetime import datetime, timedelta
    return (datetime.now() - timedelta(days=days_ago)).replace(
        microsecond=0).isoformat()


def _emotion(intensity=0.2, discrete="中性", valence=0.0):
    return EmotionState(discrete=discrete, valence=valence, intensity=intensity)


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "usage.db"))


@pytest.fixture(autouse=True)
def _sandbox_memory_dir(tmp_path, monkeypatch):
    """EpisodicMemory 直读 data_root() —— 不钉住就会写进真实 data/memories。
    （conftest 只沙箱了日志；记忆落点由本文件的用例自管。）"""
    import src.services.episodic_memory as em_mod
    monkeypatch.setattr(em_mod, "data_root", lambda: tmp_path)
    yield


def _seed(storage, user_msg, keywords, sig=0.8, ts=None):
    storage.save_memory(
        persona_id="大肥鱼", user_msg=user_msg, ai_msg="嗯",
        keywords=keywords, topics=["日常"], category="日常",
        emotion="", significance=sig, entities={},
    )
    if ts:
        import sqlite3
        conn = sqlite3.connect(storage.db_path)
        conn.execute("UPDATE memories SET timestamp = ? WHERE user_msg = ?",
                     (ts, user_msg))
        conn.commit()
        conn.close()


# ── G-MU1 检索只记遥测 ──────────────────────────────────────


def test_retrieval_does_not_touch_used_count(storage):
    _seed(storage, "我把私房钱藏在北极星望远镜的盒子里",
          ["私房钱", "北极星望远镜", "盒子"])
    rows = storage.search_memories("大肥鱼", ["北极星望远镜"], limit=3)
    assert rows, "哨兵词必须命中（否则种子坏了）"
    assert all(r.get("used_count", 0) == 0 for r in rows)
    import sqlite3
    recall_count = sqlite3.connect(storage.db_path).execute(
        "SELECT recall_count FROM memories").fetchone()[0]
    assert recall_count == 1        # 遥测还在记"她想起过"


# ── G-MU2 / G-MU3 对账只认真用上 ─────────────────────────────


def test_confirm_bumps_used_count(storage):
    _seed(storage, "我把私房钱藏在北极星望远镜的盒子里",
          ["私房钱", "北极星望远镜", "盒子"])
    rows = storage.search_memories("大肥鱼", ["北极星望远镜"], limit=3)
    storage.note_injection(rows)
    hits = storage.confirm_reply_usage("你之前说北极星望远镜那个盒子，我去看了")
    assert hits and hits[0] == rows[0]["id"]
    import sqlite3
    used = sqlite3.connect(storage.db_path).execute(
        "SELECT used_count FROM memories").fetchone()[0]
    assert used == 1


def test_confirm_ignores_unrelated_reply(storage):
    _seed(storage, "我把私房钱藏在北极星望远镜的盒子里",
          ["私房钱", "北极星望远镜", "盒子"])
    rows = storage.search_memories("大肥鱼", ["北极星望远镜"], limit=3)
    storage.note_injection(rows)
    assert storage.confirm_reply_usage("哈哈好的，我去吃饭了") == []


def test_is_used_threshold_is_conservative():
    toks = ["游戏", "望远镜", "私房钱"]
    assert not is_used("今晚打游戏吗", toks)          # 单个 2 字短词：不算
    assert is_used("你那个望远镜后来怎么样了", toks)   # 单个 ≥3 字长词：算
    assert is_used("聊聊游戏，再看看你的宠物", ["游戏", "宠物", "望远镜"])  # 两个短词命中：算
    assert not is_used("聊聊你家的猫", ["猫", "望远镜"])               # 单字词永不计
    assert not is_used("", toks) and not is_used("嗯", toks)
    assert usage_hits("望远镜和私房钱都在", toks) == ["望远镜", "私房钱"]


def test_row_tokens_parses_columns():
    row = {"keywords": "私房钱,北极星望远镜", "topics": "日常，收纳",
           "entities": {"人名": ["老板"]}}
    toks = row_tokens(row)
    assert "私房钱" in toks and "收纳" in toks and "老板" in toks
    assert len(toks) == len(set(toks))               # 去重保序


# ── G-MU4 加分换信号 ────────────────────────────────────────


def test_used_count_lifts_retrieval_rank(storage):
    _seed(storage, "北极星望远镜一号机放在架子上", ["北极星望远镜"], sig=0.8,
          ts="2026-10-20T10:00:00")
    _seed(storage, "北极星望远镜二号机放在箱子里", ["北极星望远镜"], sig=0.8,
          ts="2026-10-20T10:00:00")
    import sqlite3
    conn = sqlite3.connect(storage.db_path)
    conn.execute("UPDATE memories SET used_count = 5 WHERE user_msg LIKE '%一号机%'")
    conn.commit()
    conn.close()
    got = HybridMemoryRetriever().retrieve(
        "北极星望远镜现在放哪了", "大肥鱼", storage, limit=5)
    assert len(got) >= 2
    assert "一号机" in got[0]["user_msg"], f"used 高者应在前: {got[0]['user_msg']}"


# ── G-MU5 账只对一次 ────────────────────────────────────────


def test_confirm_consumes_the_stash(storage):
    _seed(storage, "我把私房钱藏在北极星望远镜的盒子里",
          ["私房钱", "北极星望远镜", "盒子"])
    rows = storage.search_memories("大肥鱼", ["北极星望远镜"], limit=3)
    storage.note_injection(rows)
    assert storage.confirm_reply_usage("北极星望远镜那个盒子我看了")
    assert storage.confirm_reply_usage("北极星望远镜那个盒子我又看了") == []
    assert storage.confirm_reply_usage("") == []     # 空回复也不对账


# ── G-MU6 episodic 想起不计数 ────────────────────────────────


def _episodic_with_episode():
    em = EpisodicMemory("测试人设", contact_id="owner:测试人设")
    ep = Episode(timestamp=_ts(1),
                 user_msg="我最近在学 Rust 卡在生命周期那儿",
                 ai_msg="加油", emotion_discrete="中性",
                 emotion_valence=0.0, emotion_intensity=0.2,
                 significance=0.6, tags=["学习"])
    em._episodes.append(ep)
    return em, ep


def test_maybe_recall_no_longer_counts(monkeypatch):
    em, ep = _episodic_with_episode()
    monkeypatch.setattr("src.services.episodic_memory.random.random", lambda: 0.1)
    out = em.maybe_recall("学Rust卡在生命周期那儿了", _emotion())
    assert out is not None                       # 强关联命中
    assert ep.recalled_count == 0 and ep.used_count == 0   # 想起≠用上
    assert em._last_recalled is ep               # 挂账等待对账


def test_episodic_confirm_bumps_only_on_use(monkeypatch):
    em, ep = _episodic_with_episode()
    monkeypatch.setattr("src.services.episodic_memory.random.random", lambda: 0.1)
    em.maybe_recall("学Rust卡在生命周期那儿了", _emotion())
    assert em.confirm_usage_reply("你上次说学Rust生命周期卡住，后来呢") is ep
    assert ep.used_count == 1
    em2, ep2 = _episodic_with_episode()
    em2._last_recalled = ep2
    assert em2.confirm_usage_reply("今天天气不错") is None    # 没用上
    assert ep2.used_count == 0


# ── G-MU7 抗遗忘换信号 ──────────────────────────────────────


def test_prompt_order_privileges_used_memory():
    """旧的 recalled_count 语义下，年轻的未用记忆会压过年老的常用记忆；
    used_count 语义下反过来 —— 顺序翻转即红。"""
    em = EpisodicMemory("测试人设", contact_id="owner:测试人设")
    old_used = Episode(timestamp=_ts(40),
                       user_msg="说好一起去看英仙座流星雨", ai_msg="好",
                       significance=0.8, used_count=3, tags=[])
    young_fresh = Episode(timestamp=_ts(1),
                          user_msg="随手记一笔今天买了瓶水", ai_msg="哦",
                          significance=0.5, used_count=0, tags=[])
    em._episodes = [old_used, young_fresh]
    text = em.get_episodes_for_prompt(limit=2)
    lines = [ln for ln in text.splitlines() if ln.startswith("- ")]
    assert "流星雨" in lines[0], f"真用上的记忆应在前: {lines}"


# ── G-MU8 接线存在（AST） ───────────────────────────────────


def _call_names(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            names.add(node.func.attr)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            names.add(node.func.id)
    return names


def test_wiring_prompt_builder_notes_injection():
    src = (ROOT / "src/core/prompt_builder.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    assert "note_injection" in _call_names(tree)


def test_wiring_reply_paths_confirm_via_shared_anchor():
    """对账挂在 _note_sticker_usage（三条回复路径唯一共用锚点）——
    chat_manager 有 LOC 棘轮，对账调用不许让它长行。"""
    cm = (ROOT / "src/core/chat_manager.py").read_text(encoding="utf-8")
    assert "_confirm_memory_usage" not in cm, "chat_manager 棘轮内不得直接调用"
    cv = (ROOT / "src/core/chat_parts/contact_view.py").read_text(encoding="utf-8")
    tree = ast.parse(cv)
    assert "_confirm_memory_usage" in _call_names(tree)
    mixin = (ROOT / "src/core/chat_parts/prompt_context.py").read_text(encoding="utf-8")
    assert "def _confirm_memory_usage" in mixin     # 方法本体存在


def test_turn_injection_is_bounded_and_copy_on_write(storage):
    """移除复制或改回单槽，会丢掉父上下文或另一轮的记录。"""
    from contextvars import copy_context
    _seed(storage, "北极星望远镜的盒子", ["北极星望远镜"])
    rows = storage.search_memories("大肥鱼", ["北极星望远镜"], limit=3)
    for i in range(5):
        storage.note_injection(rows, turn_id=str(i))
    reply = "北极星望远镜的盒子"
    assert storage.confirm_reply_usage(reply, turn_id="0") == []
    copy_context().run(storage.note_injection, [], turn_id="1")
    assert storage.confirm_reply_usage(reply, turn_id="1") == [rows[0]["id"]]
    assert storage.confirm_reply_usage(reply, turn_id="1") == []
    assert storage.confirm_reply_usage(reply, turn_id="2") == [rows[0]["id"]]


@pytest.mark.parametrize("with_submission", [True, False])
def test_official_reply_updates_its_prompt_audit(tmp_path, monkeypatch, with_submission):
    """若生成入口没传原轮次，或确认时只更新最后一轮，落盘回读会失败。"""
    from src.core import tool_reply
    from src.core.chat_manager import ChatManager
    from src.models.config import ConfigManager
    from src.models.persona import PersonaManager
    from src.services import prompt_audit_store
    from unittest.mock import Mock
    monkeypatch.setattr(prompt_audit_store, "_DIR", tmp_path)
    db = StorageService(tmp_path / "official.db")
    monkeypatch.setattr("src.core.chat_manager.StorageService", lambda: db)
    cm = ChatManager(Mock(), PersonaManager(), ConfigManager())
    cm.switch_persona("大肥鱼")
    monkeypatch.setattr(cm, "_spawn", lambda coro: coro.close())
    _seed(db, "把备用钥匙放进北极星望远镜的盒子里了", ["北极星望远镜", "备用钥匙"])
    mid, = db.fetch_memory_ids("大肥鱼")
    msg = cm.add_user_message("帮我回忆一下北极星望远镜的盒子里有什么？")
    turn = msg.metadata["submission_id"]
    if not with_submission:
        del msg.metadata["submission_id"]
        turn = f"{cm.current_session.id}:{msg.timestamp.isoformat()}"
    seen = []

    async def answer(manager, persona, messages, **kw):
        seen.append(persona.system_prompt)
        return "北极星望远镜的盒子里放着备用钥匙。"

    monkeypatch.setattr(tool_reply, "reply_with_tools", answer)
    result = asyncio.run(cm.get_ai_response())
    assert seen and "备用钥匙" in seen[0] and result.content
    saved = db.load_session(cm.current_session.id).messages[-1]
    ev = saved.metadata["reply_evidence"]
    entry = prompt_audit_store.latest()
    assert entry["turn_id"] == ev["turn_id"] == turn
    assert entry["memory_injected_ids"] == ev["memory_ids"] == [mid]
    assert entry["memory_hit_ids"] == [mid]
