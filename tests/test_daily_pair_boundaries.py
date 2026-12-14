# -*- coding: utf-8 -*-
"""detect_contradiction_pairs 每日配对边界测试（2F 独立样例）。

目标行为：
    list[(old_dict, new_dict, shared_list)]
    * 按 timestamp、id 旧→新
    * 同人设、同非空归属、同可见性
    * 同一个 derive_fact_key 单值键允许不同实体
    * 没有键时允许双方共享有意义的同一实体
    * 每条最多出现一次，最多 min(3, max_pairs) 对，max_pairs<=0 返回空

本文件只新增测试，不触碰生产代码；样例全部是合成数据。
"""

import json
from pathlib import Path

import pytest

from src.services.memory_consolidator import MemoryConsolidator
from src.services.storage_service import StorageService

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "daily_pairs.json"
_DATA = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
SCENARIOS = _DATA["scenarios"]
SCENARIO_IDS = [s["name"] for s in SCENARIOS]
_MARK = "（已记下）"


def _seed(db, scenario):
    """用 save_memory 造行，再校准 timestamp/实体/归属等不可直接传入的列。

    save_memory 的 timestamp 固定为 now()，且同文会被写去重拦住；
    因此插入时给每条一个唯一尾注，随后在同一张表上改回样例文本。
    """
    id_by_alias = {}
    for index, spec in enumerate(scenario["memories"]):
        persona = spec.get("persona", scenario["persona"])
        mid, inserted = db.save_memory(
            persona,
            f"{spec['user_msg']}｜造数{index}",
            spec.get("ai_msg", _MARK),
            keywords=["样本"],
            session_id="daily-pair-boundaries",
            entities=spec.get("entities", {}),
            owner_id=spec.get("owner_id"),
            visibility=spec.get("visibility", "shared"),
            kind=spec.get("kind", "fact"),
        )
        assert mid is not None, f"save_memory 未返回 id: {spec['alias']}"
        id_by_alias[spec["alias"]] = mid

    with db._get_connection() as conn:
        for spec in scenario["memories"]:
            conn.execute(
                "UPDATE memories SET persona_id=?, user_msg=?, ai_msg=?, entity_tags=?, "
                "timestamp=?, kind=?, visibility=?, owner_id=? WHERE id=?",
                (
                    spec.get("persona", scenario["persona"]),
                    spec["user_msg"],
                    spec.get("ai_msg", _MARK),
                    json.dumps(spec.get("entities", {}), ensure_ascii=False),
                    spec["timestamp"],
                    spec.get("kind", "fact"),
                    spec.get("visibility", "shared"),
                    spec.get("owner_id"),
                    id_by_alias[spec["alias"]],
                ),
            )
        conn.commit()

    for spec in scenario["memories"]:
        policy = spec.get("proactive_use", "yes")
        if policy != "yes":
            db.update_memory_policy(id_by_alias[spec["alias"]], proactive_use=policy)
    return id_by_alias


def _spec_by_alias(scenario):
    return {spec["alias"]: spec for spec in scenario["memories"]}


def _order_key(spec, memory_id):
    return (spec["timestamp"], memory_id)


def _signature(pairs, alias_by_id):
    return [
        (alias_by_id[old["id"]], alias_by_id[new["id"]], list(shared))
        for old, new, shared in pairs
    ]


def _describe(pairs, alias_by_id):
    return [
        {
            "old": alias_by_id[old["id"]],
            "old_msg": old.get("user_msg"),
            "new": alias_by_id[new["id"]],
            "new_msg": new.get("user_msg"),
            "shared": list(shared),
        }
        for old, new, shared in pairs
    ]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=SCENARIO_IDS)
def test_daily_pair_boundaries(tmp_path, scenario):
    db = StorageService(tmp_path / "daily_pairs.db")
    id_by_alias = _seed(db, scenario)
    alias_by_id = {mid: alias for alias, mid in id_by_alias.items()}
    specs = _spec_by_alias(scenario)

    pairs = MemoryConsolidator().detect_contradiction_pairs(
        scenario["persona"], db, max_pairs=scenario.get("max_pairs", 3)
    )
    expect = scenario["expect"]
    where = f"[{scenario['name']}] {scenario['why']}"
    actual = _describe(pairs, alias_by_id)

    assert isinstance(pairs, list), f"{where}: 返回值不是 list: {type(pairs)!r}"
    assert len(pairs) == expect["count"], f"{where}\n期望 {expect['count']} 对，实际：{actual}"

    # 结构：每项必须是 (old_dict, new_dict, shared_list)
    for item in pairs:
        assert isinstance(item, tuple) and len(item) == 3, f"{where}: 项不是三元组: {item!r}"
        old, new, shared = item
        assert isinstance(old, dict) and isinstance(new, dict), f"{where}: 端点不是 dict: {item!r}"
        assert isinstance(shared, list), f"{where}: shared 不是 list: {item!r}"
        assert "id" in old and "id" in new, f"{where}: 端点缺少 id: {item!r}"

    if expect.get("pairs") is not None:
        assert _signature(pairs, alias_by_id) == [
            (e["old"], e["new"], e["shared"]) for e in expect["pairs"]
        ], f"{where}\n期望 {expect['pairs']}，实际：{actual}"

    if pairs:
        # 每条最多出现一次
        seen = [old["id"] for old, _, _ in pairs] + [new["id"] for _, new, _ in pairs]
        assert len(seen) == len(set(seen)), f"{where}: 同一条记忆出现了不止一次：{actual}"

        for old, new, _ in pairs:
            old_key = _order_key(specs[alias_by_id[old["id"]]], old["id"])
            new_key = _order_key(specs[alias_by_id[new["id"]]], new["id"])
            assert old_key < new_key, (
                f"{where}: 对 (old={alias_by_id[old['id']]}, new={alias_by_id[new['id']]}) "
                f"不是旧→新：{old_key} !< {new_key}"
            )

    if expect.get("ordered"):
        olds = [
            _order_key(specs[alias_by_id[old["id"]]], old["id"]) for old, _, _ in pairs
        ]
        assert olds == sorted(olds), f"{where}: 结果未按 timestamp、id 旧→新排序：{actual}"

    if expect.get("same_group"):
        for old, new, _ in pairs:
            old_group = specs[alias_by_id[old["id"]]].get("group")
            new_group = specs[alias_by_id[new["id"]]].get("group")
            assert old_group == new_group, (
                f"{where}: 跨组配对 old={alias_by_id[old['id']]}({old_group}) "
                f"new={alias_by_id[new['id']]}({new_group})"
            )

    if expect.get("exclusive"):
        assert len(pairs) == 1, f"{where}: 三条应只出一对，实际：{actual}"
