"""仅对显式指定的临时隔离库预览或补账。"""
import argparse
import json
import uuid
from contextlib import closing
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


def _folder(db, run):
    if uuid.UUID(hex=run).hex != run:
        raise ValueError("无效批号")
    return db.with_name(db.name + ".usage-" + run)


def rollback(path, run):
    """只撤销该批次，拒绝与后续计数或同一记忆的新账发生冲突。"""
    db = isolated(path)
    folder = _folder(db, run)
    manifest = json.loads(isolated(folder / "run.json").read_text(encoding="utf8"))
    if manifest["run_id"] != run or manifest["db"] != str(db):
        raise ValueError("回滚记录不属于此副本")
    backup = isolated(folder / "before.db")
    with closing(sqlite3.connect(db.as_uri()+"?mode=rw", uri=True, timeout=0)) as c, c:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN EXCLUSIVE")
        with closing(sqlite3.connect(backup.as_uri()+"?mode=ro", uri=True)) as old:
            conflicts, plan = [], []
            for change in manifest["changes"]:
                mid = change["memory_id"]
                query = "SELECT used_count,persona_id,owner_id,timestamp FROM memories WHERE id=?"
                before = old.execute(query, (mid,)).fetchone()
                now = c.execute(query, (mid,)).fetchone()
                ledger = "SELECT reply_id,ts FROM memory_usage_ledger WHERE memory_id=?"
                previous = set(old.execute(ledger, (mid,)))
                added = {tuple(item) for item in manifest["added"][str(mid)]}
                if not now:
                    conflicts.append(f"{mid}: 记忆行已不存在")
                elif not before or before[1:] != now[1:]:
                    conflicts.append(f"{mid}: 无备份或归属已变")
                elif (now[0] or 0) != (before[0] or 0) + change["delta"]:
                    conflicts.append(f"{mid}: used_count 已变")
                elif added & previous or set(c.execute(ledger, (mid,))) != previous | added:
                    conflicts.append(f"{mid}: 账本已变")
                else:
                    plan.append((mid, added, before[0]))
            if conflicts:
                raise ValueError("回填后数据已变化，拒绝覆盖：" + "；".join(conflicts))
            for mid, added, count in plan:
                c.executemany("DELETE FROM memory_usage_ledger WHERE memory_id=? AND reply_id=?",
                              [(mid, key) for key, _ in added])
                c.execute("UPDATE memories SET used_count=? WHERE id=?", (count, mid))
    return {"rolled_back": run}


def reconcile(path, apply=False, *, report=None):
    db = isolated(path)
    conn = sqlite3.connect(db.as_uri() + ("?mode=rw" if apply else "?mode=ro"), uri=True, timeout=0)
    conn.row_factory = sqlite3.Row
    stats = dict(registered=0, increment=0, overlap=0, duplicate=0, ambiguous=0)
    info = dict(run_id=uuid.uuid4().hex, db=str(db), noncanonical=0, unavailable=0,
                changes=[], added={})
    changes = {}
    created = False
    try:
        if apply:
            # 已存在写事务时立即拒绝，避免为已知无法执行的任务创建备份。
            conn.execute("BEGIN EXCLUSIVE")
            conn.rollback()
            # 用相同连接在备份前后检查其他连接提交，拿到独占写锁后再确认一次。
            version = conn.execute("PRAGMA data_version").fetchone()[0]
            folder = _folder(db, info["run_id"])
            folder.mkdir(mode=0o700)
            created = True
            with closing(sqlite3.connect(folder / "before.db")) as dest:
                def check_busy(status, remaining, total):
                    if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise sqlite3.OperationalError("数据库正在使用")
                conn.backup(dest, progress=check_busy)
        else:
            snapshot = sqlite3.connect(":memory:")
            conn.backup(snapshot)
            conn.close()
            conn = snapshot
            conn.row_factory = sqlite3.Row
        with conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN EXCLUSIVE")
            if apply and conn.execute("PRAGMA data_version").fetchone()[0] != version:
                raise sqlite3.OperationalError("备份期间数据库发生变化")
            if conn.execute("PRAGMA user_version").fetchone()[0] != 10:
                raise ValueError("需要 v10 隔离副本")
            rows = conn.execute(MESSAGES + " ORDER BY m.session_id,m.timestamp")
            for _, group in groupby(rows, lambda r: (r[0], r[1])):
                msg = next(group)
                if next(group, None) is not None:
                    stats["ambiguous"] += 1
                    continue
                for mid, key, ts, modern in candidates(conn, msg, report=info):
                    old = conn.execute("SELECT used_count FROM memories WHERE id=?", (mid,)).fetchone()[0]
                    result = register(conn, mid, key, ts, historical=not modern)
                    stats[result] += 1
                    stats["registered"] += int(result != "duplicate")
                    if result != "duplicate":
                        change = changes.setdefault(mid, dict(memory_id=mid, old=old, delta=0))
                        change["delta"] += int(result == "increment")
                        info["added"].setdefault(mid, []).append([key, ts])
            info["changes"] = list(changes.values())
            if apply and changes:
                with (folder / "run.json").open("x", encoding="utf8") as fp:
                    json.dump(info, fp)
        if apply and not changes:
            # 仅清理本次独占创建且没有写操作的临时副本。
            (folder / "before.db").unlink()
            folder.rmdir()
            info["run_id"] = None
        if report is not None:
            report.update({k: v for k, v in info.items() if k not in ("added", "db")})
        return stats
    finally:
        conn.close()
        # 仅清理本次专用目录内未生成回滚清单的失败备份，保留已提交批次。
        if created and folder.is_dir() and not (folder / "run.json").exists():
            (folder / "before.db").unlink(missing_ok=True)
            folder.rmdir()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback")
    args = parser.parse_args()
    if args.rollback:
        print(rollback(args.db, args.rollback))
    else:
        detail = {}
        print("apply" if args.apply else "preview", reconcile(args.db, args.apply, report=detail), detail)
