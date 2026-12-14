import os
import sqlite3
from datetime import datetime

import pytest

from scripts.memory_usage_backfill import reconcile
from src.models.chat_message import ChatMessage, ChatSession
from src.services.storage_service import StorageService
from src.services.usage_ledger import register, reply_id


def seed(path):
    db = StorageService(str(path))
    for i in (1, 2):
        contact = f"qq:{i}"
        assert db.save_session(ChatSession(contact, "test", "p", metadata={"contact_id": contact}))
        db.save_memory("p", f"这是我的北极星望远镜{i}", "收到", ["北极星望远镜"], owner_id=contact)
    return db


def add(db, i, n, modern=False, **flags):
    sid = f"qq:{i}"
    stamp = datetime(2026, 1, 1, microsecond=n)
    ev = {"memory_ids": [1, 2, 2], "turn_id": str(n)}
    if modern:
        ev["reply_id"] = reply_id(sid, stamp.isoformat())
    assert db.add_message(sid, ChatMessage("assistant", "北极星望远镜", timestamp=stamp,
                          metadata={"reply_evidence": ev, **flags}))


def counts(db):
    with db._get_connection() as c:
        return [r[0] for r in c.execute("SELECT used_count FROM memories ORDER BY id")]


def test_reconcile(tmp_path):
    path = tmp_path / "sample.db"
    db = seed(path)
    with db._get_connection() as c, c:
        c.execute("UPDATE memories SET used_count=id")
    add(db, 1, 1)
    add(db, 2, 1, True)
    add(db, 1, 2)
    add(db, 1, 3, silence=True)
    add(db, 1, 4, interrupted=True)
    add(db, 1, 5, is_error=True)
    add(db, 1, 6, persona="other")
    add(db, 1, 7, contact_id="qq:2")
    add(db, 1, 8, reply_status="partial")
    preview = reconcile(path)
    assert preview == dict(registered=3, increment=2, overlap=1, duplicate=0, ambiguous=0)
    assert counts(db) == [1, 2]
    assert reconcile(path, True) == preview
    assert counts(StorageService(str(path))) == [2, 3]
    assert reconcile(path, True) == dict(registered=0, increment=0, overlap=0, duplicate=3, ambiguous=0)


def test_atomic(tmp_path):
    path = tmp_path / "rollback.db"
    db = seed(path)
    add(db, 1, 1)
    add(db, 2, 1)
    with db._get_connection() as c:
        c.execute("""CREATE TRIGGER fail BEFORE UPDATE ON memories WHEN OLD.id=2
                     BEGIN SELECT RAISE(ABORT,'blocked'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            reconcile(path, True)
        assert not list(tmp_path.glob("rollback.db.usage-*"))
        with pytest.raises(RuntimeError), c:
            register(c, 999, "key", "now")
        assert c.execute("SELECT count(*) FROM memory_usage_ledger").fetchone()[0] == 0
        assert counts(db) == [0, 0]


def test_migration_conflict_rolls_back(tmp_path):
    path = tmp_path / "conflict.db"
    db = seed(path)
    with db._get_connection() as c:
        c.executescript("DROP TABLE memory_usage_ledger; CREATE TABLE memory_usage_ledger(bad);"
                        "PRAGMA user_version=9;")
        with pytest.raises(RuntimeError, match="unexpected"):
            StorageService(str(path))
        assert c.execute("PRAGMA user_version").fetchone()[0] == 9
        assert counts(db) == [0, 0]


def test_restart_and_interleaved_contacts(tmp_path):
    path = tmp_path / "replay.db"
    db = seed(path)
    for i in (1, 2):
        add(db, i, 1, True)
    for service, expected in ((db, True), (StorageService(str(path)), False)):
        for i in (2, 1):
            service.note_injection([{"id": 1}, {"id": 2}], turn_id="1")
            key = reply_id(f"qq:{i}", datetime(2026, 1, 1, microsecond=1).isoformat())
            assert service.confirm_reply_usage("北极星望远镜", turn_id="1", reply_id=key,
                                               persona="p") == ([i] if expected else [])
    assert counts(db) == [1, 1]


def test_overlap_floor(tmp_path):
    path = tmp_path / "old.db"
    db = seed(path)
    with db._get_connection() as c, c:
        c.execute("UPDATE memories SET used_count=10 WHERE id=1")
    for n in range(11):
        add(db, 1, n)
    assert reconcile(path, True) == dict(registered=11, increment=1, overlap=10, duplicate=0, ambiguous=0)
    assert counts(db) == [11, 0]
    assert reconcile(path, True)["registered"] == 0


def test_hardlink(tmp_path):
    path = tmp_path / "copy.db"
    path.touch()
    alias = tmp_path / "alias.db"
    os.link(path, alias)
    with pytest.raises(ValueError):
        reconcile(alias, True)


def test_cascade_and_index(tmp_path):
    db = seed(tmp_path / "cascade.db")
    with db._get_connection() as c, c:
        register(c, 1, "key", "now")
        c.execute("DELETE FROM memories WHERE id=1")
        assert not c.execute("SELECT * FROM memory_usage_ledger").fetchall()
        plan = c.execute("EXPLAIN QUERY PLAN SELECT * FROM memory_usage_ledger WHERE reply_id='key'")
        assert "idx_ledger_reply" in plan.fetchone()[3]


def test_exclusive_backup_and_undo(tmp_path):
    path = tmp_path / "undo.db"
    db = seed(path)
    add(db, 1, 1)
    with db._get_connection() as c, c:
        c.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError):
            reconcile(path, True)
    info = {}
    reconcile(path, True, report=info)
    assert counts(db) == [1, 0]
    assert info["changes"] == [{"memory_id": 1, "old": 0, "delta": 1}]
    assert reconcile(path, True)["increment"] == 0
    from scripts.memory_usage_backfill import rollback
    rollback(path, info["run_id"])
    assert counts(db) == [0, 0]
    assert reconcile(path)["increment"] == 1


def test_frozen_hits_survive_body_change(tmp_path):
    path = tmp_path / "changed.db"
    db = seed(path)
    add(db, 1, 1, True)
    add(db, 1, 2, True)
    with db._get_connection() as c, c:
        c.execute("""UPDATE messages SET metadata=json_set(metadata,'$.reply_evidence.used_ids',
                     json(CASE WHEN id=1 THEN '[1]' ELSE '[]' END)),
                     content=CASE WHEN id=1 THEN '改写' ELSE content END""")
    assert reconcile(path, True)["increment"] == 1
    with db._get_connection() as c:
        assert c.execute("SELECT ts FROM memory_usage_ledger").fetchone()[0].endswith("000001")


def test_previous_v10_and_deleted_target(tmp_path):
    path = tmp_path / "legacy.db"
    db = seed(path)
    add(db, 1, 1, True)
    with db._get_connection() as c:
        c.executescript("""DROP TABLE memory_usage_ledger;
            CREATE TABLE memory_usage_ledger(memory_id INTEGER NOT NULL,reply_id TEXT NOT NULL,
                ts TEXT NOT NULL,PRIMARY KEY(memory_id,reply_id));
            INSERT INTO memory_usage_ledger VALUES(1,'old','now'),(999,'missing','now');""")
    with StorageService(path)._get_connection() as c, c:
        assert [r[0] for r in c.execute("SELECT memory_id FROM memory_usage_ledger")] == [1]
        c.execute("DELETE FROM memories WHERE id=1")
    for _ in range(2):
        info = {}
        assert reconcile(path, True, report=info)["registered"] == 0
        assert info["unavailable"] >= 1
    assert counts(db) == [0]


def test_wal_backup_rejects_conflicting_undo(tmp_path):
    from scripts.memory_usage_backfill import rollback
    path = tmp_path / "wal.db"
    db = seed(path)
    with db._get_connection() as c:
        assert c.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        add(db, 1, 1)
        info = {}
        reconcile(path, True, report=info)
        backup = tmp_path / ("wal.db.usage-" + info["run_id"]) / "before.db"
        with sqlite3.connect(backup) as snapshot:
            assert snapshot.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
            assert snapshot.execute("SELECT sum(used_count) FROM memories").fetchone()[0] == 0
        with c:
            c.execute("UPDATE memories SET used_count=4 WHERE id=1")
        with pytest.raises(ValueError):
            rollback(path, info["run_id"])
        assert counts(db) == [4, 0]


@pytest.mark.parametrize("freeze", [True, False])
def test_online_confirmation_after_channel_rewrite(tmp_path, freeze):
    db = seed(tmp_path / "channel.db")
    add(db, 1, 1, True)
    with db._get_connection() as c, c:
        if freeze:
            c.execute("""UPDATE messages SET metadata=json_set(metadata,
                       '$.reply_evidence.used_ids',json('[1]'),'$.reply_evidence.usage_owner','qq:1')""")
        c.execute("UPDATE messages SET content='渠道改写后'")
    key = reply_id("qq:1", datetime(2026,1,1,microsecond=1).isoformat())
    for _ in range(2):
        db.note_injection([{"id":1}], turn_id="1")
        db.confirm_reply_usage("北极星望远镜", turn_id="1", reply_id=key, persona="p")
    assert counts(db) == [int(freeze), 0]


def test_rollback_preflight_reports_all_conflicts(tmp_path):
    from scripts.memory_usage_backfill import rollback
    path = tmp_path / "preflight.db"
    db = seed(path)
    for i in (1, 2):
        add(db, i, 1)
    report = {}
    reconcile(path, True, report=report)
    with db._get_connection() as c, c:
        c.execute("DELETE FROM memories WHERE id=1")
        c.execute("UPDATE memories SET used_count=4 WHERE id=2")
    with pytest.raises(ValueError, match="1: 记忆行已不存在.*2: used_count 已变"):
        rollback(path, report["run_id"])
    assert counts(db) == [4]
