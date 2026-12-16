"""Desktop message cursors. Only edits/deletions invalidate the append-only path."""
from dataclasses import dataclass
from datetime import datetime
import json

from ..models.chat_message import ChatMessage


def init_tables(conn):
    # Triggers cover writers using other connections, including old clients.
    conn.execute("""CREATE TABLE IF NOT EXISTS message_revisions(
        session_id TEXT PRIMARY KEY, revision INTEGER NOT NULL)""")
    for operation in ("UPDATE", "DELETE"):
        conn.execute(f"""
            CREATE TRIGGER IF NOT EXISTS message_revision_{operation}
            AFTER {operation} ON messages
            BEGIN
                INSERT INTO message_revisions VALUES(OLD.session_id, 1)
                ON CONFLICT(session_id) DO UPDATE SET revision=revision+1;
            END""")
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS message_revision_move
        AFTER UPDATE OF session_id ON messages WHEN NEW.session_id != OLD.session_id
        BEGIN
            INSERT INTO message_revisions VALUES(NEW.session_id, 1)
            ON CONFLICT(session_id) DO UPDATE SET revision=revision+1;
        END""")
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS message_revision_cleanup
        AFTER DELETE ON sessions
        BEGIN DELETE FROM message_revisions WHERE session_id=OLD.id; END""")


@dataclass(frozen=True)
class MessageCursor:
    session_id: str
    connection: int
    revision: int
    last_id: int
    count: int


def revision(conn, session_id):
    row = conn.execute("""
        SELECT coalesce(r.revision, 0) FROM sessions s
        LEFT JOIN message_revisions r ON r.session_id=s.id WHERE s.id=?
    """, (session_id,)).fetchone()
    return row[0] if row else -1


def read_page(conn, session, *, force=False):
    """Return a replacement or append-only page and a cursor to publish after display.

    Read the revision first. A concurrent edit after this point invalidates our
    cursor on the next poll, even if the SELECT already saw the new content.
    """
    sid = session.id
    previous = getattr(session, "_message_cursor", None)
    version = revision(conn, sid)
    reset = (force or previous is None or previous.session_id != sid or previous.connection != id(conn)
             or previous.revision != version or previous.count > len(session.messages))
    start = 0 if reset else previous.last_id
    rows = conn.execute("""
        SELECT id, role, content, timestamp, metadata FROM messages
        WHERE session_id=? AND id>? ORDER BY id
    """, (sid, start)).fetchall()
    if not rows and (not reset or previous is None and version < 0 and not force):
        return None

    rows.sort(key=lambda row: (row["timestamp"], row["id"]))
    messages = [ChatMessage(row["role"], row["content"], datetime.fromisoformat(row["timestamp"]),
                            json.loads(row["metadata"] or "{}")) for row in rows]
    for message in messages:
        message._stored_session = sid
    prefix = 0 if reset else previous.count
    local = session.messages[prefix:]
    # Local inputs and completed replies can have been rendered before this poll.
    # Compare the ordered suffix, never a set: equal rows have separate IDs.
    if not reset:
        earlier = prefix and rows[0]["timestamp"] < session.messages[prefix - 1].timestamp.isoformat()
        if earlier or not matches(local, messages):
            return read_page(conn, session, force=True)
    cursor = MessageCursor(sid, id(conn), version, max((r["id"] for r in rows), default=start),
                           prefix + len(messages))
    return reset, messages, cursor


def matches(local, incoming):
    return len(local) <= len(incoming) and all(
        (a.timestamp, a.role, a.content, (a.metadata or {}).get("submission_id")) ==
        (b.timestamp, b.role, b.content, (b.metadata or {}).get("submission_id"))
        for a, b in zip(local, incoming))
