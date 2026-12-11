# -*- coding: utf-8 -*-
"""S9 检索决策轨迹 + 召回日志 门禁（2026-12-10）

变异点：
  M1 删掉 policy 分支的 blocked 记录 → test_trace_records_why_blocked 红
  M2 删掉 cut 循环 → 红
  M3 retrieve_with_trace 不复用 _retrieve_core（改成独立实现且漏过滤）→
     test_retrieve_and_trace_agree 红
  M4 log_recall 不写 persona → test_log_recall_roundtrip 红
"""
import json

from src.services.memory_recall_log import log_recall
from src.services.memory_retriever import HybridMemoryRetriever


class FakeStorage:
    db_path = ":memory:"

    def __init__(self, rows):
        self.rows = rows

    def search_memories(self, persona, keywords, limit=10,
                        query_entities=None, owner_id=None):
        return [dict(r) for r in self.rows]

    def memory_rules(self, *a):
        return []


def _row(i, **over):
    r = {"id": i, "user_msg": f"我最近在玩银河城 {i}",
         "ai_msg": "好玩吗", "category": "娱乐", "emotion": "中性",
         "timestamp": "2026-12-01T10:00:00", "proactive_use": "yes",
         "significance": 0.5, "sensitivity": 0, "topics": ""}
    r.update(over)
    return r


def test_trace_records_why_blocked():
    storage = FakeStorage([
        _row(1, user_msg="我最近在玩银河城 这条被策略挡下",
             proactive_use="no"),
        _row(2),
        _row(3),
    ])
    out = HybridMemoryRetriever(use_semantic=False).retrieve_with_trace(
        "银河城", "普瑞塞斯", storage, limit=1)
    trace = out["trace"]
    assert trace["candidates"] == 3
    assert trace["paths"]["lexical"] == 3
    assert trace["semantic"] is False
    assert trace["selected"] == [2]
    reasons = {b["reason"] for b in trace["blocked"]}
    assert "policy" in reasons, f"策略挡下的条目没留原因: {trace['blocked']}"
    assert "cut" in reasons, f"超 limit 截断没留原因: {trace['blocked']}"
    blocked_1 = next(b for b in trace["blocked"] if b["id"] == 1)
    assert blocked_1["reason"] == "policy"


def test_retrieve_and_trace_agree():
    storage = FakeStorage([_row(1), _row(2, user_msg="银河城 二周目")])
    r = HybridMemoryRetriever(use_semantic=False)
    plain = r.retrieve("银河城", "普瑞塞斯", storage, limit=2)
    traced = r.retrieve_with_trace("银河城", "普瑞塞斯", storage, limit=2)
    assert plain == traced["rows"]
    assert traced["trace"]["selected"] == [x["id"] for x in plain]


def test_empty_query_returns_empty_trace():
    out = HybridMemoryRetriever(use_semantic=False).retrieve_with_trace(
        "  ", "普瑞塞斯", FakeStorage([]), limit=5)
    assert out["rows"] == []
    assert out["trace"]["selected"] == []


def test_log_recall_roundtrip(tmp_path):
    path = tmp_path / "memory_recall.jsonl"
    log_recall("普瑞塞斯", {"query": "银河城", "selected": [7],
                            "blocked": [{"id": 8, "reason": "policy"}]},
               path=path)
    rec = json.loads(path.read_text(encoding="utf-8").strip())
    assert rec["persona"] == "普瑞塞斯"
    assert rec["selected"] == [7]
    assert rec["blocked"][0]["reason"] == "policy"
    assert rec["ts"]
