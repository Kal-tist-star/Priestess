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
