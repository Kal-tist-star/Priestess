"""仅对显式指定的临时隔离库预览或补账。"""
import argparse
from itertools import groupby
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from src.services.usage_ledger import MESSAGES, candidates, register


def isolated(path):
    raw = Path(path).absolute()
    db = raw.resolve(strict=True)
    base = Path(tempfile.gettempdir()).resolve()
    actual = ROOT / "data" / "chats.db"
    configured = os.environ.get("PURESIS_DATA_ROOT")
    if configured and db in ((Path(configured) / "data" / "chats.db").resolve(),
                             (Path(configured) / "chats.db").resolve()):
        raise ValueError("拒绝应用正在使用的数据库")
    if (not db.is_relative_to(base) or db.is_relative_to(ROOT / "data")
            or db != raw or not db.is_file() or db.stat().st_nlink != 1
            or (actual.exists() and actual.samefile(db))):
        raise ValueError("仅允许临时目录下的独立隔离库")
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(db) + suffix)
        if side.is_symlink() or (side.exists() and side.stat().st_nlink != 1):
            raise ValueError("拒绝关联文件别名")
    return db


def reconcile(path, apply=False):
    db = isolated(path)
    conn = sqlite3.connect(db.as_uri() + ("?mode=rw" if apply else "?mode=ro"), uri=True)
    conn.row_factory = sqlite3.Row
    stats = dict(registered=0, increment=0, overlap=0, duplicate=0, ambiguous=0)
    try:
        if not apply:
            snapshot = sqlite3.connect(":memory:")
            conn.backup(snapshot)
            conn.close()
            conn = snapshot
            conn.row_factory = sqlite3.Row
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("PRAGMA user_version").fetchone()[0] != 10:
                raise ValueError("需要 v10 隔离副本")
            rows = conn.execute(MESSAGES + " ORDER BY m.session_id,m.timestamp")
            for _, group in groupby(rows, lambda r: (r[0], r[1])):
                msg = next(group)
                if next(group, None) is not None:
                    stats["ambiguous"] += 1
                    continue
                for mid, key, ts, modern in candidates(conn, msg):
                    result = register(conn, mid, key, ts, historical=not modern)
                    stats[result] += 1
                    stats["registered"] += int(result != "duplicate")
        return stats
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print("apply" if args.apply else "preview", reconcile(args.db, args.apply))
