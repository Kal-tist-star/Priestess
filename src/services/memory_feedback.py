"""用户对记忆的修订与回复来源。原始聊天只读。"""
import copy
import hashlib
import re


def init_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_origins (
        memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
        message_time TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_origin_time ON memory_origins(message_time)")
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_feedback (
        persona TEXT NOT NULL, owner TEXT NOT NULL, source_key TEXT NOT NULL,
        session_id TEXT NOT NULL, message_time TEXT NOT NULL,
        user_text TEXT NOT NULL, reply_text TEXT NOT NULL, replacement TEXT NOT NULL,
        PRIMARY KEY(persona, owner, source_key))""")


def rules_for(storage, persona, owner):
    with storage._get_connection() as conn:
        return rules_from_connection(conn, persona, owner)


def rules_from_connection(conn, persona, owner):
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM memory_feedback WHERE persona=? AND owner=? ORDER BY rowid",
        (persona, owner or f"owner:{persona}"))]
    for rule in rows:
        rule["memory_ids"] = {r[0] for r in conn.execute(
            """SELECT o.memory_id FROM memory_origins o JOIN memories m ON m.id=o.memory_id
               WHERE o.message_time=? AND m.session_id=? AND m.persona_id=?""",
            (rule["message_time"], rule["session_id"], persona))}
        if rule["source_key"].startswith("mem:"):
            rule["memory_ids"].add(int(rule["source_key"][4:]))
    return rows


def matches(text, rule):
    text = (text or "").casefold().strip()
    for value in (rule["user_text"], rule["reply_text"]):
        fragment = value.strip().casefold()
        if fragment == "（已记下）":
            continue
        if fragment and (len(fragment) >= 4 and fragment in text or
                         not rule["message_time"] and fragment == text):
            return True
    return False


def source_record(storage, persona, owner, mid):
    with storage._get_connection() as conn:
        row = conn.execute("""SELECT m.id, m.user_msg, m.ai_msg, m.session_id,
            m.category, m.owner_id, m.proactive_use, o.message_time
            FROM memories m LEFT JOIN memory_origins o ON m.id=o.memory_id
            WHERE m.id=? AND m.persona_id=? AND
            (m.owner_id=? OR (m.owner_id IS NULL AND ?=?) OR
             (m.owner_id=? AND m.visibility='shared'))""",
            (mid, persona, owner or f"owner:{persona}", owner or f"owner:{persona}",
             f"owner:{persona}", f"world:{persona}")).fetchone()
    return dict(row) if row else None


def save_rule(storage, persona, owner, source_key, session_id, stamp, user, reply, replacement=""):
    if not user.strip():
        raise ValueError("这条记录没有用户原话")
    with storage._get_connection() as conn, conn:
        conn.execute("""INSERT INTO memory_feedback VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(persona,owner,source_key) DO UPDATE SET replacement=excluded.replacement""",
            (persona, owner or f"owner:{persona}", source_key, session_id or "",
             stamp or "", user, reply, replacement.strip()))
        if session_id:
            # 旧摘要可能把待忘内容改写成了别的措辞，不能只做原文子串匹配。
            conn.execute(
                "UPDATE memories SET proactive_use='no' WHERE persona_id=? AND owner_id=? "
                "AND session_id=? AND kind='summary'",
                (persona, owner or f"owner:{persona}", session_id))


def revise_record(storage, persona, owner, mid, replacement=""):
    row = source_record(storage, persona, owner, mid)
    if not row:
        raise ValueError("这条记忆已不可用")
    key = (f"turn:{row['session_id']}:{row['message_time']}"
           if row["message_time"] else f"mem:{mid}")
    save_rule(storage, persona, owner, key, row["session_id"],
              row["message_time"], row["user_msg"], row["ai_msg"], replacement)


def clean_history(messages, rules, current, session_id=None):
    hidden = False
    result = []
    for msg in messages:
        if msg is current:
            result.append(msg)
        elif msg.role == "user":
            hidden = any(matches(msg.content, r) or
                         (r["message_time"] and r["message_time"] == msg.timestamp.isoformat()
                          and (session_id is None or r["session_id"] == session_id))
                         for r in rules)
            if not hidden:
                result.append(msg)
        elif not hidden:
            evidence = (msg.metadata or {}).get("reply_evidence") or {}
            supplied = set(evidence.get("memory_ids", []))
            if not any(matches(msg.content, r) or supplied.intersection(r.get("memory_ids", ()))
                       for r in rules):
                result.append(msg)
    return result


def feedback_version(rules):
    if not rules:
        return ""
    return hashlib.sha256(repr([(r["source_key"], r["replacement"], sorted(r["memory_ids"]))
                                   for r in rules]).encode()).hexdigest()


def summary_view(session, rules, current=None):
    """在原消息坐标上清理摘要输入，旧摘要只在规则版本相同时复用。"""
    if not rules:
        return session
    from ..models.chat_message import ChatMessage
    view = copy.copy(session)
    view.metadata = dict(session.metadata or {})
    version = feedback_version(rules)
    if view.metadata.get("feedback_version") != version:
        view.metadata.pop("summary_text", None)
        view.metadata.pop("summary_offset", None)
    view.metadata["feedback_version"] = version
    visible = {id(m) for m in clean_history(session.messages, rules, current, session.id)}
    view.messages = [m if id(m) in visible else
                     ChatMessage("assistant", "", m.timestamp, {"silence": True})
                     for m in session.messages]
    return view


def forget_command(manager, message, persona, owner):
    if not re.fullmatch(r"(?:请|帮我)?忘掉这件事[。！! ]*", message.content.strip()):
        return None
    from ..models.chat_message import ChatMessage
    session = manager.current_session
    previous = []
    for item in session.messages:
        if item is message:
            break
        if item.role == "user":
            previous = [item]
        elif item.role == "assistant" and previous:
            previous.append(item)
    grouped = bool(owner and owner.startswith("qq:group:"))
    sender = (message.metadata or {}).get("sender_id")
    if not previous or (grouped and (not sender or previous[0].metadata.get("sender_id") != sender)):
        text = "你指的是哪句话？可以在原消息的菜单里选「以后别再用」。"
    else:
        original = previous[0]
        stamp = original.timestamp.isoformat()
        save_rule(manager.storage, persona, owner, f"turn:{session.id}:{stamp}",
                  session.id, stamp, original.content[:200],
                  previous[1].content[:200] if len(previous) > 1 else "")
        text = "记下了，以后聊天会跳过这件事。原话还在聊天记录里。"
    return manager._commit_reply(ChatMessage("assistant", text, metadata={"memory_command": True}))
