# -*- coding utf-8 -*-
"""记忆召回专项门禁 · Layer 3（批次 1，2026-10-24）

与 test_companion_quality.py 的分工：那边回放到 **prompt 边界**（整条
链），这边把镜头对准**检索器本体**——查询 → 检索器 → 命中排序。
上游任何召回类修复（如「中文短词召回」）从今往后有回归网，不再靠
真机偶遇发现。

口径：FTS 纯词法（PURESIS_SEMANTIC 关死，确定性）；夹具与
test_companion_quality.py 同源（tests/fixtures/quality_replay.json）。

变异方式（应让对应条变红）：
  R-1: prompt_builder 检索段 limit 改 0 / 检索结果不 append
  R-2: HybridMemoryRetriever.retrieve 开头直接 return []
  R-3: 时间衰减常数调大 100 倍（旧记忆全被压死）
"""

import json
from pathlib import Path

import pytest

from src.core.prompt_builder import PromptBuilder
from src.services.memory_retriever import HybridMemoryRetriever
from src.services.storage_service import StorageService

_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "quality_replay.json")
    .read_text(encoding="utf-8"))


@pytest.fixture()
def storage(tmp_path, monkeypatch):
    monkeypatch.delenv("PURESIS_SEMANTIC", raising=False)
    svc = StorageService(db_path=str(tmp_path / "recall.db"))
    for m in _FIXTURE["old_memories"]:
        svc.save_memory(
            persona_id=_FIXTURE["persona"], user_msg=m["user_msg"],
            ai_msg=m["ai_msg"], keywords=m["keywords"], topics=[],
            category=m.get("category", "日常"), emotion=m.get("emotion", ""),
            significance=0.8, entities={},
        )
    return svc


def test_r1_retriever_finds_old_memory_first(storage):
    """三周前量级的话题，检索器必须把它捞进 top（R-2 变异点）。"""
    for case in _FIXTURE["recall_queries"]:
        got = HybridMemoryRetriever(use_semantic=False).retrieve(
            case["query"], _FIXTURE["persona"], storage, limit=5)
        assert got, f"[{case['query']}] 检索器空手而归"
        assert case["expect_contains"] in json.dumps(
            got, ensure_ascii=False), (
            f"[{case['query']}] 预期记忆「{case['expect_contains']}」不在结果里"
        )


def test_r2_prompt_path_actually_injects(storage, memory_prompt_base):
    """检索器捞到了 ≠ prompt 带上了 —— R-1 变异点（整条链回归）。"""
    out = PromptBuilder.build(
        base_prompt=memory_prompt_base, persona_name=_FIXTURE["persona"],
        storage=storage, user_query=_FIXTURE["recall_queries"][0]["query"],
    )
    assert "## 相关的过往记忆" in out
    assert _FIXTURE["recall_queries"][0]["expect_contains"] in out


def test_r3_recall_survives_time_decay(storage):
    """时间衰减不得把唯一相关的旧记忆压到检索线之下（R-3 变异点）。

    夹具记忆都是"近期"写入的，但衰减因子作用于所有候选——把唯一
    命中者的分数压没同样是召回事故，这条用小库直接钉住下限。
    """
    got = HybridMemoryRetriever(use_semantic=False).retrieve(
        "成都出差的事定了吗", _FIXTURE["persona"], storage, limit=5)
    assert any("成都" in (g.get("user_msg") or "") for g in got)
