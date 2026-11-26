"""跨设备同步使用的一致快照和追加事务。"""
from contextlib import closing
from datetime import datetime
import hashlib
import logging
import os
import shutil
from ..utils.state_lock import state_lock
import sqlite3
from uuid import uuid4

log = logging.getLogger(__name__)


def install_new_snapshot(incoming, local):
    """同目录里原子发布新文件，若有另一方先创建则保留其内容。"""
    if os.name == "nt":
        os.rename(incoming, local)  # Windows 的 rename 遇到现有目标会报错
    else:
        os.link(incoming, local)


def export_snapshot(source, destination):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        with closing(sqlite3.connect(destination)) as snapshot:
            db.backup(snapshot)
            snapshot.execute("PRAGMA journal_mode=DELETE")


def append_snapshot(local, incoming, backup_dir):
    """在同一写事务验证共同记录并追加，任何旧行不同都保留冲突副本。"""
    with closing(sqlite3.connect(local)) as db:
        db.execute("ATTACH DATABASE ? AS incoming", (str(incoming),))
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("PRAGMA defer_foreign_keys=ON")
        schema = ("SELECT type,name,sql FROM {}.sqlite_master "
                  "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name")
        local_schema = db.execute(schema.format("main")).fetchall()
        if local_schema != db.execute(schema.format("incoming")).fetchall():
            return False
        if db.execute("PRAGMA main.user_version").fetchone() != db.execute("PRAGMA incoming.user_version").fetchone():
            return False
        # FTS 外部内容索引由 memories 的触发器维护，不直接复制影子表。
        base_tables = {r[1] for r in db.execute("PRAGMA main.table_list") if r[2] == "table"}
        additions = []
        session_update = None
        for kind, name, _ in local_schema:
            if kind != "table" or name not in base_tables:
                continue
            table = '"' + name.replace('"', '""') + '"'
            columns = db.execute(f"PRAGMA main.table_info({table})").fetchall()
            fields = ", ".join('"' + c[1].replace('"', '""') + '"' for c in columns)
            if name == "sessions" and {"id", "updated_at"} <= {c[1] for c in columns}:
                # 追加消息同时推进 updated_at。其他字段必须一致。
                same = " AND ".join('l."' + c[1] + '" IS r."' + c[1] + '"'
                                    for c in columns if c[1] != "updated_at")
                if db.execute(f"SELECT 1 FROM main.sessions l WHERE NOT EXISTS "
                              f"(SELECT 1 FROM incoming.sessions r WHERE {same} "
                              "AND r.updated_at >= l.updated_at) LIMIT 1").fetchone():
                    return False
                if db.execute("SELECT 1 FROM main.sessions l JOIN incoming.sessions r USING(id) "
                              "WHERE r.updated_at > l.updated_at LIMIT 1").fetchone():
                    session_update = ("UPDATE main.sessions AS l SET updated_at=r.updated_at "
                                      "FROM incoming.sessions AS r WHERE l.id=r.id AND r.updated_at>l.updated_at")
                delta = f"SELECT {fields} FROM incoming.sessions WHERE id NOT IN (SELECT id FROM main.sessions)"
                if db.execute(delta + " LIMIT 1").fetchone():
                    additions.append(f"INSERT INTO main.sessions ({fields}) {delta}")
                continue
            old = f"SELECT {fields}, count(*) FROM main.{table} GROUP BY {fields}"
            new = old.replace("FROM main.", "FROM incoming.", 1)
            if db.execute(f"{old} EXCEPT {new} LIMIT 1").fetchone():
                return False
            delta = f"SELECT {fields} FROM incoming.{table} EXCEPT SELECT {fields} FROM main.{table}"
            if db.execute(delta + " LIMIT 1").fetchone():
                if not any(c[5] for c in columns):
                    # 无主键表还要保留重复行。仅复制本地尚无的整组。
                    delta = (f"SELECT {fields} FROM incoming.{table} AS r WHERE NOT EXISTS "
                             f"(SELECT 1 FROM main.{table} AS l WHERE " +
                             " AND ".join('l."' + c[1].replace('"','""') + '" IS r."' +
                                          c[1].replace('"','""') + '"' for c in columns) + ")")
                additions.append(f"INSERT INTO main.{table} ({fields}) {delta}")
        if session_update:
            additions.append(session_update)
        if additions:
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex
            export_snapshot(local, backup_dir / f"{local.name}.pre-pull-{stamp}")
            for sql in additions:
                db.execute(sql)
        db.commit()
        return True


def keep_conflict(staging, local, backup_dir):
    backup_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(staging.read_bytes()).hexdigest()[:16]
    copy = backup_dir / f"{local.name}.remote-{digest}"
    staging.replace(copy)
    log.warning("同步有分歧，保留本地数据。远端副本 %s", copy)


def install_memory_snapshot(local, incoming, backups, base, *, pulling=False):
    """只有共同版本仍是本地现状时才替换。拉取到原版本说明只有本地改过。"""
    with state_lock(local):
        if not local.exists():
            install_new_snapshot(incoming, local)
            return True
        remote_hash = hashlib.sha256(incoming.read_bytes()).hexdigest()
        local_hash = hashlib.sha256(local.read_bytes()).hexdigest()
        if local_hash == remote_hash or (pulling and remote_hash == base):
            return True
        if local_hash != base:
            keep_conflict(incoming, local, backups)
            return False
        backups.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, backups / f"{local.name}.pre-sync")
        os.replace(incoming, local)
        return True
