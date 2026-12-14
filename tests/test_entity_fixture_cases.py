"""实体抽取样例的合成数据门禁。

样例是**外部模型输出**的替身：mock_response 必须与用户原话一致，测试只验证
抽取管线（parse → grounding → 回填）是否忠实执行，不代表真实模型准确率。

每条样例独立建临时库：save_facts 有每日 8 条配额，共用库会让后面的样例被
`daily_cap` 静默截断。
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services.fact_extractor import (
    FACT_AI_MSG, maybe_extract_and_save,
)
from src.services.keyword_extractor import ENTITY_TYPES, meaningful_entity
from src.services.storage_service import StorageService
from src.services.write_gate import WriteGate

_FIXTURE = Path(__file__).parent / "fixtures" / "entity_extraction_cases.json"
_CASES = json.loads(_FIXTURE.read_text(encoding="utf-8"))
_PERSONA = "银狼"
_OWNER = "qq:entity-fixture"


def _visible_len(text):
    return len("".join(text.split()))


def _grounded(case):
    """用户原话里逐字出现的实体（按 mock 里的类别与顺序），即管线该回填的集合。"""
    result = {}
    for category in ENTITY_TYPES:
        values = []
        for value in case["mock_response"]["entities"].get(category, []):
            if value in case["user_msg"] and value not in values:
                values.append(value)
        if values:
            result[category] = values
    return result


def _read_row(db, memory_id):
    with db._get_connection() as conn:
        return conn.execute(
            "SELECT entity_tags, owner_id, kind FROM memories WHERE id=?",
            (memory_id,),
        ).fetchone()


def _read_fact_rows(db):
    with db._get_connection() as conn:
        return conn.execute(
            "SELECT user_msg, ai_msg, owner_id FROM memories "
            "WHERE persona_id=? AND owner_id=? AND kind='fact' ORDER BY id",
            (_PERSONA, _OWNER),
        ).fetchall()


def _run_extraction(case, db, memory_id):
    api = AsyncMock()
    api.chat.return_value = json.dumps(case["mock_response"], ensure_ascii=False)

    persona = SimpleNamespace(system_prompt="", temperature=0.7)
    manager = SimpleNamespace(get_persona=lambda name: persona)

    saved = asyncio.run(maybe_extract_and_save(
        api, manager, _PERSONA, case["user_msg"], case["ai_msg"], db,
        owner_id=_OWNER, memory_id=memory_id,
    ))
    api.chat.assert_awaited_once()
    return saved


@pytest.mark.parametrize("case", _CASES, ids=[c["id"] for c in _CASES])
def test_fixture_case_entities_backfill_the_original_memory(case, tmp_path):
    db = StorageService(db_path=str(tmp_path / "fixture.db"))
    gate = WriteGate(db)

    ok, reason, memory_id = gate.admit_memory(
        dict(persona_id=_PERSONA, user_msg=case["user_msg"], ai_msg=case["ai_msg"]),
        _OWNER,
    )
    assert ok, f"{case['id']} 原话入库失败: reason={reason}"
    assert memory_id is not None

    saved = _run_extraction(case, db, memory_id)

    row = _read_row(db, memory_id)
    assert row is not None
    assert row[1] == _OWNER, f"{case['id']} 回填归属错误: {row[1]}"
    assert row[2] == "utterance"

    tags = json.loads(row[0] or "{}")
    expected = _grounded(case)

    # 按集合核对每个分类标签，另核「不该出现的词一个都没进来」
    for category in ENTITY_TYPES:
        assert set(tags.get(category, [])) == set(expected.get(category, [])), (
            f"{case['id']} {category} 期望 {expected.get(category, [])} "
            f"实际 {tags.get(category, [])}"
        )
    flat = {value for values in tags.values() for value in values}
    for excluded in case["excluded_entities"]:
        assert excluded not in flat, f"{case['id']} 排除项 {excluded} 被写进标签"

    # 事实落库：条数、归属、正文
    fact_rows = _read_fact_rows(db)
    facts = case["mock_response"]["facts"]
    assert len(fact_rows) == len(facts), f"{case['id']} 事实条数不符"
    assert len(saved) == len(facts)

    if facts:
        assert [r[0] for r in fact_rows] == [f["fact"] for f in facts]
        assert {r[1] for r in fact_rows} == {FACT_AI_MSG}
        assert {r[2] for r in fact_rows} == {_OWNER}
        # 有事实时，原话的实体回填同样要发生（不是只写事实行）
        assert tags, f"{case['id']} 原话实体未回填"
    else:
        # 空事实：不回写事实行，但实体仍要回填到原话
        assert saved == []
        assert tags == expected, f"{case['id']} 空事实时实体回填不完整"


def test_expected_entities_follow_first_occurrence_order_in_user_text():
    """样例期望必须是「按用户原话首次出现顺序去重」的 grounded 结果。"""
    for case in _CASES:
        grounded = [
            value
            for category in ENTITY_TYPES
            for value in case["mock_response"]["entities"].get(category, [])
            if value in case["user_msg"]
        ]
        ordered = list(dict.fromkeys(grounded))
        ordered = sorted(ordered, key=case["user_msg"].index)
        assert case["expected_entities"] == ordered, case["id"]
        assert len(set(case["expected_entities"])) == len(case["expected_entities"])


def test_fixture_shape_and_coverage():
    """编号、长度、事实边界、类别覆盖与「助手独有名字」的硬约束。"""
    assert [c["id"] for c in _CASES] == [f"entity_{i:02d}" for i in range(1, 21)]

    covered = {category: 0 for category in ENTITY_TYPES}
    empty_facts = 0
    assistant_only_case_ids = set()
    name_contexts = {}

    for case in _CASES:
        assert _visible_len(case["user_msg"] + case["ai_msg"]) >= 24, case["id"]

        facts = case["mock_response"]["facts"]
        assert 0 <= len(facts) <= 3, case["id"]
        if not facts:
            empty_facts += 1
        for item in facts:
            fact = item["fact"]
            assert fact.startswith("用户"), f"{case['id']} 事实主语不是用户: {fact}"
            assert 5 <= len(fact) <= 120, f"{case['id']} 事实长度越界: {fact}"
            assert 0 <= item["significance"] <= 1, case["id"]

        entities = case["mock_response"]["entities"]
        only_assistant = []
        for category in ENTITY_TYPES:
            values = entities.get(category, [])
            assert len(values) <= 5, f"{case['id']} {category} 超过 5 个值"
            if values:
                covered[category] += 1
            for value in values:
                assert meaningful_entity(value, category), (
                    f"{case['id']} {category} 含无意义实体: {value}"
                )
                if category == "人名" and value in case["user_msg"]:
                    name_contexts.setdefault(value, set()).add(case["user_msg"])
                if value not in case["user_msg"]:
                    only_assistant.append(value)
                    if category == "人名" and value in case["ai_msg"]:
                        assistant_only_case_ids.add(case["id"])
                        for item in facts:
                            assert value not in item["fact"], (
                                f"{case['id']} 助手提到的 {value} 被写进用户事实"
                            )
        if only_assistant:
            for value in only_assistant:
                assert value in case["excluded_entities"], (
                    f"{case['id']} 助手独有实体 {value} 未登记为排除项"
                )

        expected = case["expected_entities"]
        excluded = case["excluded_entities"]
        assert not (set(expected) & set(excluded)), case["id"]
        flat_mock = {v for values in entities.values() for v in values}
        for value in expected:
            assert value in case["user_msg"], f"{case['id']} 期望不在原话: {value}"
            assert value in flat_mock, f"{case['id']} 期望不在模拟返回: {value}"
            assert value not in ENTITY_TYPES and value != "用户", case["id"]

    assert empty_facts >= 4, f"空事实样例只有 {empty_facts} 条"
    assert len(assistant_only_case_ids) >= 2, (
        f"助手独有名字必须分布在至少两条不同样例: {assistant_only_case_ids}"
    )
    repeated_names = [name for name, contexts in name_contexts.items() if len(contexts) >= 2]
    assert len(repeated_names) >= 2, f"不同语境同名不足两组: {repeated_names}"
    for category in ENTITY_TYPES:
        assert covered[category] >= 5, f"{category} 覆盖不足: {covered[category]}"
