# -*- coding: utf-8 -*-
"""写入近似去重门禁（第 1B 批第一刀）

同一段对话重复写入时只保留 1 行，`evidence_count` 累加：
20 次同文写入 = 1 行。去重发生在 `StorageMemoryMixin.save_memory` 的
INSERT 之前，按 `persona_id + owner_id + kind` 圈定最近 `WRITE_DEDUP_WINDOW`
条，内容相似度 > `WRITE_DEDUP_RATIO` 即视为同一条。

变异方式（应让对应条变红）:
  · 把 `> WRITE_DEDUP_RATIO` 改成 `> 1.01` →
    `test_near_duplicate_increments_evidence_not_rows` 红
  · 删掉 `UPDATE evidence_count`（或只 return 不 UPDATE）→
    `test_exact_duplicate_returns_existing_id` 红
"""

import sqlite3

import pytest

from src.services.storage_service import StorageService


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "dedupe.db"))


def _write(storage, persona="大肥鱼", user_msg="今天去海边散步了，风很大。",
           ai_msg="那记得多穿点，别着凉。", owner_id=None, kind="utterance"):
    return storage.save_memory(
        persona_id=persona,
        user_msg=user_msg,
        ai_msg=ai_msg,
        keywords=["海边", "散步"],
        topics=["日常"],
        category="日常",
        emotion="",
        significance=0.5,
        entities={},
        owner_id=owner_id,
        kind=kind,
    )


def _rows(storage):
    conn = sqlite3.connect(storage.db_path)
    try:
        return conn.execute(
            "SELECT id, evidence_count, significance FROM memories ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


def test_near_duplicate_increments_evidence_not_rows(storage):
    """20 次近似同文写入 → 1 行，evidence_count == 20。

    变异：把 `> WRITE_DEDUP_RATIO` 改成 `> 1.01`，本条变红
    （每一条都会 INSERT，行数变 20）。
    """
    base = "今天去海边散步了，风很大，浪也很白。"
    for i in range(20):
        # 每条只差一两个字，相似度仍远高于 0.92
        _write(storage, user_msg=base + ("嗯" if i % 2 else ""),
               ai_msg="那记得多穿点，别着凉。")

    rows = _rows(storage)
    assert len(rows) == 1, f"20 次同文写入应只留 1 行，实际 {len(rows)} 行"
    assert rows[0][1] == 20, f"evidence_count 应累加到 20，实际 {rows[0][1]}"


def test_exact_duplicate_returns_existing_id(storage):
    """两次完全相同的写入返回同一 id，第二次 inserted is False。

    变异：删掉 `UPDATE evidence_count`（只 return 不写库），本条变红
    （第二次返回的 id 虽相同，但 evidence_count 仍是 1）。
    """
    first_id, first_inserted = _write(storage)
    second_id, second_inserted = _write(storage)

    assert first_inserted is True
    assert second_inserted is False
    assert first_id == second_id

    rows = _rows(storage)
    assert len(rows) == 1
    assert rows[0][1] == 2, f"第二次写入应把 evidence_count 累加到 2，实际 {rows[0][1]}"


def test_different_persona_not_deduped(storage):
    """同一段文本写两个 persona → 2 行（去重按 persona 隔离）。"""
    text = "今天去海边散步了，风很大，浪也很白。"
    _write(storage, persona="大肥鱼", user_msg=text)
    _write(storage, persona="凯尔希", user_msg=text)

    rows = _rows(storage)
    assert len(rows) == 2, f"不同 persona 不应互相去重，实际 {len(rows)} 行"
