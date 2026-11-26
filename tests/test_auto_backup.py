# -*- coding: utf-8 -*-
"""自动备份门禁（2026-10-24 修：备份停摆 5 个月 + WAL 下 copy2 丢数据）

背景（都是实测出来的，不是推测）：
· 备份触发点原在 `switch_persona()` 里，而轮次计数由 `_run_post_reply_fanout`
  每轮回复递增 —— 计数在"每轮"、检查在"切人设"，两个时机错位，只要不切人设
  就永远不备份。实测 `data/backups/chats.db` 停更在 2026-05-22。
· 备份方式是 `shutil.copy2(主库文件)`，而本库是 WAL 模式：已提交事务可能还在
  -wal 里没合并。实测 1149 条只拷到 1144 条，缺 5 条。

G1/G2 断行为（备份完整性 + 触发时机），G3/G4 断接线（防回退到旧调用点）。
"""

import inspect
import sqlite3
from pathlib import Path

import pytest

from src.models.chat_message import ChatMessage, ChatSession
from src.services.storage_service import StorageService


def _seed_messages(storage, n=60, session_id="s1"):
    """往库里写 n 条 user 消息。

    ⚠️ 关键：**不**关闭连接、**不** checkpoint —— 要复现真实的 WAL 场景。
    StorageService 的连接是线程级复用的，正常运行时也是长期不关。
    """
    session = ChatSession(id=session_id, title="备份测试", persona_id="银狼")
    storage.save_session(session)
    for i in range(n):
        storage.add_message(session_id, ChatMessage(role="user", content=f"第{i}条消息"))
    return n


def _count_messages(db_file):
    conn = sqlite3.connect(str(db_file))
    try:
        return conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    finally:
        conn.close()


def _wal_size(db_file):
    wal = Path(str(db_file) + "-wal")
    return wal.stat().st_size if wal.exists() else 0


# ── G1: 备份必须拿到 WAL 里未合并的数据 ────────────────────────────────
def test_g1_backup_captures_rows_still_in_wal(tmp_path):
    """备份文件的消息数 == 源库，即使有数据还躺在 -wal 里没合并。

    这条是 copy2 → sqlite3.backup **唯一**的判据：copy2 只拷主库文件，
    没 checkpoint 的行就丢了。变异回 copy2 时本条必须变红。
    """
    db = tmp_path / "chats.db"
    storage = StorageService(db_path=str(db))
    n = _seed_messages(storage)

    # 前提：确实有未合并的 WAL 数据，否则这条测试证明不了任何事
    assert _wal_size(db) > 0, "没能造出 WAL 未合并场景，测试无效"

    backup_dir = tmp_path / "backups"
    storage.auto_backup_all(backup_dir=str(backup_dir))

    backup_db = backup_dir / "chats.db"
    assert backup_db.exists(), "备份库里没有 chats.db"
    assert _count_messages(backup_db) == n, (
        f"备份丢了消息：源 {n} 条，备份只有 {_count_messages(backup_db)} 条"
    )


# ── G2: 触发时机 —— 每满 BACKUP_EVERY 轮才备份，0 轮不备份 ──────────────
def test_g2_backup_fires_on_exchange_count(tmp_path, monkeypatch):
    """49 轮不备份、50 轮备份；0 轮不备份（取模会误中）。"""
    from src.core.chat_parts import session_ops

    storage = StorageService(db_path=str(tmp_path / "chats.db"))
    calls = []

    def _fake_backup(backup_dir=None):
        calls.append(backup_dir)
        return {"saved": 0, "size": 0, "dir": str(backup_dir or "")}

    monkeypatch.setattr(storage, "auto_backup_all", _fake_backup)

    class _Fake(session_ops.SessionOpsMixin):
        def __init__(self):
            self.storage = storage
            self.current_session = None

    mgr = _Fake()
    every = session_ops.BACKUP_EVERY

    assert mgr._auto_backup_if_needed(0) is False
    assert calls == [], "第 0 轮就备份了（取模误中）"

    assert mgr._auto_backup_if_needed(every - 1) is False
    assert calls == [], f"第 {every - 1} 轮就备份了"

    assert mgr._auto_backup_if_needed(every) is True
    mgr._maintenance_worker.join(timeout=5)
    assert len(calls) == 1, f"第 {every} 轮没备份"


# ── G3: switch_persona 不得再触发备份（旧调用点） ──────────────────────
def test_g3_switch_persona_does_not_trigger_backup():
    """备份必须由轮次驱动，不能回到"切人设"那条低频路径上。"""
    from src.core.chat_parts import session_ops

    src = inspect.getsource(session_ops.SessionOpsMixin.switch_persona)
    assert "_auto_backup_if_needed" not in src, (
        "switch_persona 又调备份了 —— 那正是备份停摆 5 个月的原因"
    )


# ── G4: 回复扇出必须调用备份检查（新调用点） ───────────────────────────
def test_g4_post_reply_fanout_calls_backup_check():
    """每轮回复后都要检查一次，且必须在计入轮次之后。"""
    from src.core.chat_parts import post_reply_fanout

    src = inspect.getsource(post_reply_fanout.PostReplyFanoutMixin._run_post_reply_fanout)
    assert "_auto_backup_if_needed" in src, "回复扇出里没有备份检查 —— 又会停摆"
    # 必须在 _exchange_count 自增之后（否则永远差一轮）
    assert src.index("_exchange_count") < src.index("_auto_backup_if_needed")


def test_restore_updates_open_connection_and_keeps_rollback(tmp_path):
    db = tmp_path / "chats.db"
    storage = StorageService(str(db))
    backup = tmp_path / "backup"
    _seed_messages(storage, 2)
    storage.auto_backup_all(backup)
    storage.add_message("s1", ChatMessage(role="user", content="仅在 WAL"))
    with sqlite3.connect(db) as observer:
        assert observer.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
        assert storage.restore_from_backup(backup)
        assert observer.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2
    assert _count_messages(tmp_path / "chats.db.before_restore") == 3
    (backup / "chats.db").write_bytes(b"broken")
    assert not storage.restore_from_backup(backup)
    assert _count_messages(db) == 2 and _count_messages(tmp_path / "chats.db.before_restore") == 3


def test_failed_database_backup_is_reported(tmp_path):
    from types import SimpleNamespace
    from src.gui.health_panel import HealthPanel
    storage = StorageService(str(tmp_path / "live.db"))
    _seed_messages(storage, 1)
    backup = tmp_path / "backup"
    (backup / "chats.db").mkdir(parents=True)
    service = SimpleNamespace(storage=SimpleNamespace(auto_backup_all=lambda: storage.auto_backup_all(backup)))
    ok, detail = HealthPanel._apply_fix(SimpleNamespace(_service=service), "backup_now")
    assert not ok and "失败" in detail
