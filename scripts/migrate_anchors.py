"""离线副本专用。显式确认清单 + 同角色唯一的原话记录，默认只预览。"""

import argparse
import base64
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(PROJECT))

from src.services.episodic_memory import Episode
from src.utils.contact_ids import persona_scoped_path


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def fingerprint(anchor):
    return digest(json.dumps(anchor, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode())


def checked(root, name):
    path = root / name
    if path.resolve() != path or path.parent != root:
        raise ValueError("拒绝链接或目录外路径")
    return path


def locations(root, persona):
    root = Path(root).resolve(strict=True)
    if (root.is_relative_to(PROJECT) or not re.fullmatch(r"[\w-]+", persona)
            or not checked(root, ".anchor-sandbox").is_file()):
        raise ValueError("需要项目外的离线副本标记和有效角色")
    return root, checked(root, "memories"), checked(root, f"{persona}.anchor-backup.json")


def target(folder, persona, owner):
    if owner != f"owner:{persona}" and not re.fullmatch(r"qq:(?:group:)?[1-9][0-9]*", owner):
        raise ValueError("联系人无效")
    return checked(folder, persona_scoped_path("{persona}_episodes{suffix}.json", persona, owner))


def confirmed(db, persona, anchor, claims):
    if len(claims) != 1:
        return None
    claim = claims[0]
    user, reply = anchor["user_msg"], anchor["ai_msg"]
    if any(not isinstance(t, str) or not t.strip() or len(t) >= 200 for t in (user, reply)):
        return None  # 旧格式无法区分 200 字原文与截断前缀
    rows = db.execute("""
        SELECT id, owner_id, proactive_use, sensitivity, kind,
               EXISTS (SELECT 1 FROM memory_long_fingerprints WHERE memory_id=memories.id)
        FROM memories
        WHERE persona_id=? AND user_msg=? AND ai_msg=? LIMIT 2
    """, (persona, user, reply)).fetchall()
    if len(rows) != 1:
        return None
    mid, owner, policy, sensitivity, kind, truncated = rows[0]
    if (truncated or not owner or claim.get("contact_id") != owner or claim.get("persona") != persona
            or type(claim.get("memory_id")) is not int or claim["memory_id"] != mid
            or policy != "yes" or sensitivity != 0 or kind != "utterance"):
        return None
    # 与 PromptBuilder 对缺少消息级来源的情景使用相同的保守边界。
    if db.execute("SELECT 1 FROM memory_feedback WHERE persona=? AND owner=? LIMIT 1",
                  (persona, owner)).fetchone():
        return None
    return owner


def merge(episodes, anchor):
    stamp = datetime.fromisoformat(anchor["timestamp"])
    if stamp.tzinfo or stamp > datetime.now():
        return None
    pair = anchor["user_msg"], anchor["ai_msg"]
    existing = [e for e in episodes if (e["user_msg"], e["ai_msg"]) == pair]
    if existing:
        # 只标注唯一同文事件，不改变既有衰减、使用次数或跟进状态。
        if len(existing) != 1 or any(existing[0].get(k) for k in
                ("anchor", "faded", "promoted", "care_only", "follow_up_update", "source_digest")):
            return None
        existing[0]["anchor"] = True
        return "marked"
    if len(episodes) >= 100 or any(e["timestamp"] == anchor["timestamp"] for e in episodes):
        return None
    ep = Episode(timestamp=anchor["timestamp"], user_msg=pair[0], ai_msg=pair[1],
                 emotion_discrete=anchor["emotion_discrete"],
                 emotion_intensity=anchor["emotion_intensity"],
                 emotion_valence=anchor["emotion_valence"], significance=0.9,
                 anchor=True, follow_up_resolved=True)
    episodes.append(ep.to_dict())
    return "added"


def atomic_write(path, blob):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    return path.read_bytes() if path.exists() else None


def encode(data):
    return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False).encode()


def migrate(root, persona, claims, *, apply=False):
    root, folder, backup = locations(root, persona)
    source = checked(folder, f"{persona}_anchors.json").read_bytes()
    original = json.loads(source)
    if original["persona"] != persona or not isinstance(original["anchors"], list):
        raise ValueError("旧文件角色或格式不符")
    anchors = original["anchors"]
    result = dict(added=0, marked=0, skipped=len(anchors), applied=False)
    if backup.exists():
        # 一次性回执。即使后来用户删掉了情景也不能借重跑重新引入。
        receipt = json.loads(backup.read_bytes())
        if receipt["persona"] != persona or receipt["source"] != base64.b64encode(source).decode():
            raise ValueError("迁移后源文件发生变化")
        for owner, item in receipt["files"].items():
            current = read(target(folder, persona, owner))
            if current is None or digest(current) != item["after"]:
                raise ValueError("迁移中断或目标已变化，请先核对备份")
        return dict(result, already_applied=True)
    index = {}
    for claim in claims:
        index.setdefault(claim["sha256"], []).append(claim)
    states, before = {}, {}
    snapshot = checked(root, "chats.db")
    if any(checked(root, f"chats.db-{ext}").exists() for ext in ("wal", "journal")):
        raise ValueError("请使用已关闭的完整 SQLite 快照")
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        for anchor in anchors:
            owner = confirmed(db, persona, anchor, index.get(fingerprint(anchor), []))
            if not owner:
                continue
            if owner not in states:
                before[owner] = read(target(folder, persona, owner))
                state = (json.loads(before[owner]) if before[owner] is not None
                         else {"persona": persona, "episodes": []})
                if state["persona"] != persona or not isinstance(state["episodes"], list):
                    raise ValueError("目标角色或格式不符")
                states[owner] = state
            change = merge(states[owner]["episodes"], anchor)
            if change:
                result[change] += 1
                result["skipped"] -= 1
                states[owner]["updated"] = datetime.now().isoformat()
    if not apply:
        return result
    changes = {k: encode(v) for k, v in states.items()
               if before[k] is None or json.loads(before[k]) != v}
    files = {k: dict(before=base64.b64encode(before[k]).decode() if before[k] is not None else None,
                     after=digest(blob)) for k, blob in changes.items()}
    receipt = dict(persona=persona, source=base64.b64encode(source).decode(), files=files)
    with backup.open("xb") as f:
        f.write(encode(receipt))
        f.flush()
        os.fsync(f.fileno())
    for owner, blob in changes.items():
        path = target(folder, persona, owner)
        if read(path) != before[owner]:
            raise ValueError("目标发生变化，已停止")
        atomic_write(path, blob)
    return dict(result, applied=True)


def restore(root, persona):
    _, folder, backup = locations(root, persona)
    receipt = json.loads(backup.read_bytes())
    source = checked(folder, f"{persona}_anchors.json")
    if receipt["persona"] != persona or source.read_bytes() != base64.b64decode(receipt["source"]):
        raise ValueError("备份与源文件不符")
    pending = {}
    for owner, item in receipt["files"].items():
        path = target(folder, persona, owner)
        current = read(path)
        before = base64.b64decode(item["before"], validate=True) if item["before"] is not None else None
        if current == before:
            continue
        if current is None or digest(current) != item["after"]:
            raise ValueError("迁移后目标发生变化，拒绝覆盖")
        pending[path] = before
    for path, blob in pending.items():
        if blob is None:
            path.unlink()
        else:
            atomic_write(path, blob)
    backup.rename(backup.with_suffix(f".restored-{datetime.now():%Y%m%d%H%M%S%f}.json"))
    return {"restored": len(pending)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--persona", required=True)
    parser.add_argument("--manifest", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    if args.restore:
        print(json.dumps(restore(args.root, args.persona)))
    elif args.manifest:
        entries = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
        print(json.dumps(migrate(args.root, args.persona, entries, apply=args.apply)))
    else:
        parser.error("预览与迁移需要 --manifest")
