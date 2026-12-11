# -*- coding: utf-8 -*-
"""S3 门禁：读取侧取代（2026-12-10，Q1 拍板）。

同一 `derive_fact_key` 分组下，最新一条按原分排序，旧值降权但**不删**。
键不落库、不加列 —— 分组用的键是运行时从 `user_msg` 现算的。

变异：
  M1 `SUPERSEDED_FACTOR = 1.0` → test_new_value_ranks_above_old 红
  M2 删掉降权循环（旧值不降权）→ 同一条测试红
     （为此第 2 个用例故意把「旧值」做成原始分更高、
      只有乘了 0.6 之后才会排到新值后面 —— 否则该测试不测降权）
"""
from src.services.memory_retriever import SUPERSEDED_FACTOR, HybridMemoryRetriever


class FakeStorage:
    """只实现词法路需要的 search_memories / memory_rules。"""

    def __init__(self, rows):
        self.rows = rows

    def search_memories(self, persona, keywords, limit=5, query_entities=None,
                        owner_id=None):
        return list(self.rows)[:limit]

    def memory_rules(self, persona, owner_id=None):
        return []


def _row(rid, user_msg, ts, keyword="搬家", significance=0.7, used=0):
    return {
        "id": rid,
        "user_msg": user_msg,
        "ai_msg": "嗯",
        "keywords": keyword,
        "topics": "",
        "category": "日常",
        "emotion": "",
        "significance": significance,
        "used_count": used,
        "timestamp": ts,
        "proactive_use": "yes",
        "sensitivity": 0,
    }


OLD = _row(1, "我要搬家了，搬去朝阳", "2026-12-01T10:00:00")
NEW = _row(2, "我又搬家了，这次在海淀", "2026-12-08T10:00:00")
OTHER = _row(3, "我在学剪辑，挺费时间", "2026-12-05T10:00:00")

# 「旧」但原始分更高：只有降权才会让它排到新值后面
STRONG_OLD = _row(1, "我要搬家了，搬去朝阳", "2026-12-01T10:00:00",
                  significance=0.9, used=3)
WEAK_NEW = _row(2, "我又搬家了，这次在海淀", "2026-12-09T10:00:00",
                significance=0.5, used=0)


def test_both_values_are_still_recalled():
    out = HybridMemoryRetriever(use_semantic=False).retrieve(
        "我最近怎么样", "普瑞塞斯", FakeStorage([OLD, NEW, OTHER]), limit=3)
    ids = [m["id"] for m in out]
    assert 1 in ids and 2 in ids, "旧值不能因为被取代就消失"


def test_new_value_ranks_above_old():
    out = HybridMemoryRetriever(use_semantic=False).retrieve(
        "我最近怎么样", "普瑞塞斯", FakeStorage([STRONG_OLD, WEAK_NEW]), limit=2)
    ids = [m["id"] for m in out]
    assert ids.index(2) < ids.index(1), "降权后新值必须排在旧值前面"
    assert SUPERSEDED_FACTOR < 1.0


def test_trace_names_the_superseded_id():
    res = HybridMemoryRetriever(use_semantic=False).retrieve_with_trace(
        "我最近怎么样", "普瑞塞斯", FakeStorage([OLD, NEW]), limit=2)
    assert res["trace"].get("superseded") == [1]


def test_different_keys_are_not_demoted():
    """年龄/生日是不同键 —— 只降同键旧值，别的一条不动。"""
    a = _row(10, "我今年 30 岁了", "2026-12-02T10:00:00")
    b = _row(11, "我生日是 8 月 12 号", "2026-12-03T10:00:00")
    res = HybridMemoryRetriever(use_semantic=False).retrieve_with_trace(
        "介绍下你自己", "普瑞塞斯", FakeStorage([b, a]), limit=2)
    assert "superseded" not in res["trace"]
