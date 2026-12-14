# -*- coding: utf-8 -*-
"""memories.kind 列门禁 —— S1（2026-12-10）

钉三件事：

1. 「这条是事实摘要还是对话原话」的判据是**列**，不是
   ``user_msg.startswith("用户")``。后者是一个跨模块隐式契约：
   ``fact_extractor.build_prompt`` 里那句「以「用户」为主语」改一个字，
   打折规则就静默失效，而当时没有任何测试会红。
2. 老库升级时按旧判据回填 —— **升级前后排序必须一致**（不倒退是硬要求）。
3. 写入方（``save_memory`` / ``save_facts``）显式声明 kind。

变异（应让对应条变红）：
    M-1  ``_source_weight`` 改回 ``startswith("用户")``  → test_source_weight_* 红
    M-2  ``save_facts`` 去掉 ``kind="fact"``            → test_save_facts_* 红
    M-3  迁移不串接（或删掉 UPDATE）                    → test_legacy_* 红
    M-4  ``FACT_AI_MSG_MARK`` 改一个字                  → test_marker_mirrors_* 红
"""

import sqlite3

import pytest

from src.services import fact_extractor
from src.services.storage_memory import _source_weight
from src.services.storage_service import (FACT_AI_MSG_MARK, StorageService,
                                          _M1_KIND_VERSION, SCHEMA_VERSION)

PERSONA = "银狼"


def _insert(svc, user_msg, ai_msg, *, keywords="脚,泡", significance=0.6):
    with svc._get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO memories (persona_id, user_msg, ai_msg, keywords,"
            " topics, category, emotion, significance, timestamp, session_id,"
            " entity_tags, owner_id, visibility, kind)"
            " VALUES (?, ?, ?, ?, '', '日常', '', ?, '2026-12-01T10:00:00',"
            " '', '{}', NULL, 'shared', 'utterance')",
            (PERSONA, user_msg, ai_msg, keywords, significance),
        )
        conn.commit()
        return cur.lastrowid


def _kinds(svc):
    with svc._get_connection() as conn:
        return {r["id"]: r["kind"] for r in
                conn.execute("SELECT id, kind FROM memories ORDER BY id")}


def _user_version(svc):
    with svc._get_connection() as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


# ── 判据是列，不是文本前缀 ───────────────────────────────────────

def test_source_weight_reads_kind_not_prefix():
    """kind='fact' 的行打折，哪怕它不以「用户」开头；反之亦然。

    变异 M-1：改回 ``startswith("用户")`` —— 第一条断言立刻红。
    """
    assert _source_weight({"kind": "fact",
                           "user_msg": "我搬到城西的新公寓了"}) == pytest.approx(0.6)
    assert _source_weight({"kind": "utterance",
                           "user_msg": "用户协议好烦，看不下去"}) == pytest.approx(1.0)
    # 老行没有 kind 键（旧 SELECT 列不全时的兜底）按原话算，不静默打折
    assert _source_weight({"user_msg": "用户说脚疼"}) == pytest.approx(1.0)


def test_marker_mirrors_extractor():
    """存储层的常量是 fact_extractor 的镜像，两边不许漂。

    变异 M-4：任一处改一个字 → 红。存储层不能 import 抽取层（循环），
    所以这条断言就是唯一的粘合剂。
    """
    assert FACT_AI_MSG_MARK == fact_extractor.FACT_AI_MSG


# ── 写入方显式声明 ───────────────────────────────────────────────

def test_save_memory_defaults_to_utterance(tmp_path):
    svc = StorageService(db_path=str(tmp_path / "w.db"))
    mid = _insert(svc, "今天脚底磨了个泡", "疼不疼")
    with svc._get_connection() as conn:
        conn.execute("UPDATE memories SET kind='utterance' WHERE id=?", (mid,))
        conn.commit()
    # 第 1B 批起 save_memory 自带近似去重：这里换一段不同的话，让本条
    # 只验「kind 默认 utterance」，不和上面那条原始 INSERT 撞成一行。
    svc.save_memory(persona_id=PERSONA, user_msg="周末去爬了趟山",
                    ai_msg="腿酸不酸", keywords=["爬山"], topics=[],
                    category="日常", significance=0.6, entities={})
    kinds = list(_kinds(svc).values())
    assert kinds.count("utterance") == 2
    assert "fact" not in kinds


def test_save_facts_writes_kind_fact(tmp_path):
    """走生产写入路径（save_facts）的事实，kind 必须是 fact。

    变异 M-2：去掉 ``kind="fact"`` → 这里读到 utterance，红。
    """
    svc = StorageService(db_path=str(tmp_path / "f.db"))
    saved = fact_extractor.save_facts(
        svc, PERSONA, [{"fact": "用户的生日是4月17号", "significance": 0.8}])
    assert saved, "没有落库就没有可断言的行"
    assert set(_kinds(svc).values()) == {"fact"}


# ── 老库升级：回填且不倒退 ───────────────────────────────────────

def _legacy_db(tmp_path, rows):
    """造一个「v8 老库」：行都在、kind 全是默认值、版本号停在 8。

    不 DROP 列 —— 迁移只看 ``PRAGMA user_version``，版本回到 8 就等价于
    「这些行是在有 kind 列之前写进去的」，这正是升级时要处理的现场。
    """
    path = tmp_path / "legacy.db"
    svc = StorageService(db_path=str(path))
    ids = [_insert(svc, u, a) for u, a in rows]
    with svc._get_connection() as conn:
        conn.execute("UPDATE memories SET kind='utterance'")
        conn.execute("PRAGMA user_version = 8")
        conn.commit()
    return path, svc, ids


def test_legacy_rows_are_backfilled_on_upgrade(tmp_path):
    """旧判据覆盖的两类行（事实标记 / 「用户」开头）升级后都变 fact。

    变异 M-3：删掉 ``_migrate_m1_kind_backfill`` 的 UPDATE 或不让它跑
    → 这三条仍是 utterance，红。
    """
    path, old, ids = _legacy_db(tmp_path, [
        ("用户的部署脚本改了三次", "（已记下）"),     # fact_extractor 写的
        ("用户协议好烦，看不下去", "嗯确实"),           # 「用户」开头但不是事实
        ("今天脚底磨了个泡", "疼不疼"),                 # 真原话
    ])
    upgraded = StorageService(db_path=str(path))      # ← 触发迁移
    kinds = _kinds(upgraded)
    assert kinds[ids[0]] == "fact"
    assert kinds[ids[1]] == "fact"   # 旧判据也给它打折，保持升级前后一致
    assert kinds[ids[2]] == "utterance"
    assert _user_version(upgraded) == SCHEMA_VERSION
    assert _M1_KIND_VERSION == 9


def test_backfill_is_idempotent(tmp_path):
    """重复构造 StorageService 不改动既有 kind，也不改版本号之外的东西。"""
    path, _old, ids = _legacy_db(tmp_path, [
        ("用户的猫叫雪球", "（已记下）"),
        ("今天骑车五十公里", "厉害"),
    ])
    first = StorageService(db_path=str(path))
    after_first = _kinds(first)
    second = StorageService(db_path=str(path))
    assert _kinds(second) == after_first
    assert _user_version(second) == SCHEMA_VERSION
    assert _M1_KIND_VERSION == 9
    assert after_first[ids[1]] == "utterance"
