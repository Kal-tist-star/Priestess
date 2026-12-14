"""正式回复与离线回填共享的校验。调用方负责事务。"""
import json
import logging
from datetime import datetime

from .memory_usage import is_used, row_tokens


def reply_id(session, timestamp):
    return f"{session}:{timestamp}"


MESSAGES = """SELECT m.session_id,m.timestamp,m.content,m.metadata,
                     s.persona_id,s.metadata AS scope
              FROM messages m JOIN sessions s ON s.id=m.session_id
              WHERE m.role='assistant'"""


def formal_body(body, meta):
    return (isinstance(body, str) and body.strip() not in ("", "[已读不回]")
            and isinstance(meta, dict) and meta.get("reply_status", "complete") == "complete"
            and not any(meta.get(k) for k in ("silence", "is_error", "error", "cancelled",
                        "interrupted", "is_interrupted", "is_cancelled", "aborted")))


def freeze(storage, session, message):
    """在正文可被外部渠道改写之前固定已命中集合。空列表表示已判定且无命中。"""
    ev = message.metadata["reply_evidence"]
    if "used_ids" in ev:
        return
    row = (session.id, message.timestamp.isoformat(), message.content,
           json.dumps(message.metadata), session.persona_id, json.dumps(session.metadata or {}))
    with storage._get_connection() as conn:
        ev["used_ids"] = [mid for mid, *_ in candidates(conn, row)]
        ev["usage_owner"] = (session.metadata or {}).get("contact_id") or f"owner:{session.persona_id}"


def candidates(conn, msg, *, persona=None, turn=None, report=None, original=None):
    sid, ts, body, raw, name, scope = msg
    if not isinstance(body, str) or not body.strip() or not sid or not name:
        return
    try:
        if "T" not in ts:
            return
        if datetime.fromisoformat(ts).isoformat() != ts:
            if report is not None:
                report["noncanonical"] += 1
            return
        meta = json.loads(raw)
        session = json.loads(scope if scope is not None else "{}")
    except (ValueError, TypeError, RecursionError):
        return
    if not isinstance(meta, dict) or not isinstance(session, dict):
        return
    if not formal_body(body, meta):
        return
    owner = session.get("contact_id") or f"owner:{name}"
    if not isinstance(owner, str) or not owner.strip():
        return
    if meta.get("persona", name) != name or meta.get("contact_id", owner) != owner:
        return
    ev = meta.get("reply_evidence")
    if not isinstance(ev, dict) or not isinstance(ev.get("memory_ids"), list):
        return
    key = reply_id(sid, ts)
    if ev.get("reply_id", key) != key or ev.get("usage_owner", owner) != owner:
        return
    if persona is not None and (persona != name or ev.get("turn_id") != turn or not turn
                                or "reply_id" not in ev):
        return
    frozen = ev.get("used_ids")
    if "used_ids" in ev and ("reply_id" not in ev or not isinstance(frozen, list)
                             or any(type(i) is not int for i in frozen)):
        return
    if original is not None:
        logging.getLogger(__name__).debug("event=usage_confirm mode=%s",
                                         "frozen" if frozen is not None else "legacy")
        if frozen is None and body != original:
            return
    for mid in dict.fromkeys(i for i in ev["memory_ids"] if type(i) is int and 0 < i < 2**63):
        row = conn.execute("""SELECT * FROM memories WHERE id=? AND persona_id=?
                              AND COALESCE(owner_id,'owner:'||persona_id)=?""",
                           (mid, name, owner)).fetchone()
        if row is None:
            if report is not None:
                report["unavailable"] += 1
            continue
        if (mid in frozen if frozen is not None else is_used(body, row_tokens(dict(row)))):
            yield mid, key, ts, "reply_id" in ev


def register(conn, mid, key, ts, *, historical=False):
    if not conn.execute("SELECT 1 FROM memories WHERE id=?", (mid,)).fetchone():
        raise RuntimeError("missing memory during usage confirmation")
    if not conn.execute("INSERT OR IGNORE INTO memory_usage_ledger VALUES(?,?,?)",
                        (mid, key, ts)).rowcount:
        return "duplicate"
    if historical:
        # 旧计数没有逐条凭据。只补到已证明的独立回复数，不猜哪条已经算过。
        count, proven = conn.execute("""SELECT COALESCE(used_count,0),
            (SELECT COUNT(*) FROM memory_usage_ledger WHERE memory_id=?) FROM memories WHERE id=?""",
                                     (mid, mid)).fetchone()
        if count >= proven:
            return "overlap"
    if conn.execute("UPDATE memories SET used_count=COALESCE(used_count,0)+1 WHERE id=?",
                    (mid,)).rowcount != 1:
        raise RuntimeError("memory disappeared during usage confirmation")
    return "increment"


def confirm(conn, key, persona, turn, text, displayed):
    if not key or not persona:
        return []
    # 会话键和时区偏移都可带冒号，只从 ISO 日期左边拆分。
    sid, _, stamp = key.rpartition("T")
    session, _, date = sid.rpartition(":")
    messages = conn.execute(MESSAGES + " AND m.session_id=? AND m.timestamp=? LIMIT 2",
                            (session, date + "T" + stamp)).fetchall()
    if len(messages) != 1:
        return []
    return [mid for mid, saved, ts, _ in candidates(conn, messages[0], persona=persona, turn=turn, original=text)
            if mid in displayed and saved == key and register(conn, mid, key, ts) == "increment"]
