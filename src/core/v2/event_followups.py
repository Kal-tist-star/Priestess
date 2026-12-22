"""Source-linked followups of user-reported events. No model or external dispatch."""
import json, sqlite3, uuid, re
from datetime import date, datetime, time, timedelta
from .memory_v21 import TOPICS, sensitive_text, time_of
from .domain import Scope

KIND="memory_followup"
# A calendar date is not an appointment time. Check in the next local day,
# rather than assume the event is finished, or fabricate a time.
def window(value, at):
    try:
        day=date.fromisoformat(value)
        due=datetime.combine(day+timedelta(days=1),time(10),tzinfo=at.tzinfo)
        return due,due+timedelta(days=2)
    except (TypeError,ValueError,OverflowError):return None

def source(db,row):
    """Find the actual completed user speech in the same role/contact scope."""
    try:ids=json.loads(row["source_ids"])
    except (TypeError,ValueError):return None
    if not isinstance(ids,list):return None
    for mid in ids[:20]:
        if not isinstance(mid,str):continue
        found=db.execute("""SELECT m.conversation_id,m.id FROM v2_messages m
            JOIN v2_turns t ON t.conversation_id=m.conversation_id AND t.turn_id=m.turn_id
            JOIN v2_conversations c ON c.id=m.conversation_id AND c.character_id=m.character_id AND c.contact_id=m.contact_id
            WHERE m.id=? AND m.character_id=? AND m.contact_id=? AND m.role='user'
              AND t.character_id=m.character_id AND t.contact_id=m.contact_id AND t.status='complete'
              AND NOT EXISTS(SELECT 1 FROM v2_redactions x WHERE x.character_id=m.character_id AND x.contact_id=m.contact_id AND x.source_id=m.id)""",
            (mid,row["character_id"],row["contact_id"])).fetchone()
        if found:return found
    return None

def event_row(db,scope,memory_id):
    return db.execute("""SELECT m.*,e.topic,e.event_state,e.event_date,e.valid_until
        FROM memories m JOIN v21_memory_meta e ON e.memory_id=m.id AND e.character_id=m.character_id AND e.contact_id=m.contact_id
        WHERE m.id=? AND m.character_id=? AND m.contact_id=? AND m.status='confirmed'
          AND m.kind='episode' AND m.origin='user' AND m.sensitive=0 AND e.event_state='open'""",
        (memory_id,scope.character_id,scope.contact_id)).fetchone()

def boundary_blocks(db,row):
    # Reuse P1's confirmed explicit user preference, never infer a durable
    # prohibition from momentary emotion or an assistant suggestion.
    prefs=db.execute("""SELECT f.fact_key FROM v2_fact_index f JOIN memories m ON m.id=f.memory_id
        AND m.character_id=f.character_id AND m.contact_id=f.contact_id
        WHERE f.character_id=? AND f.contact_id=? AND f.fact_key LIKE 'boundary:%'
          AND m.status='confirmed' AND m.origin='user' AND m.sensitive=0""",
        (row["character_id"],row["contact_id"])).fetchall()
    for pref in prefs:
        target=pref[0].split(":",1)[-1]
        if not re.search(r"回访|跟进|追问|问我",target):continue
        if row["topic"] in target or target in {"回访","再回访","主动回访","跟进","再跟进","追问","再追问","问我","再问我"}:return True
    return False

def eligible(db,row,at,*,ignore_boundary=False):
    if row is None or row["topic"] not in TOPICS or sensitive_text(row["text"]):return None
    if not ignore_boundary and boundary_blocks(db,row):return None
    if row["valid_until"] and row["valid_until"]<at.date().isoformat():return None
    bounds=window(row["event_date"],at)
    if not bounds or at>=bounds[1]:return None
    src=source(db,row)
    return (src,*bounds) if src else None

def valid_claim(db,scope,event,at):
    try:row=event_row(db,scope,event["source_id"])
    except sqlite3.OperationalError:return False # unsupported legacy schema
    check=eligible(db,row,at)
    return bool(check and check[0]["conversation_id"]==event["conversation_id"]
                and row["topic"]==event["topic"] and not event["explicit"])

def _insert(db,row,check,state,at):
    src,due,expiry=check
    return db.execute("""INSERT OR IGNORE INTO proactive_events
        (id,character_id,contact_id,conversation_id,kind,topic,source_id,due_at,expires_at,state,explicit,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,0,?)""",
        (str(uuid.uuid4()),row["character_id"],row["contact_id"],src["conversation_id"],KIND,
        row["topic"] if state=="pending" else "",row["id"],due.isoformat(),expiry.isoformat(),state,at.isoformat())).rowcount

def reconcile(workspace,scope,at):
    """Materialize each eligible event once, including after a restart.
    Failed/cancelled turns, manual unsupported sources, and expired plans are excluded.
    """
    if not workspace.option("proactive",False):return 0
    day=at.date().isoformat()
    floor=(at.date()-timedelta(days=3)).isoformat()
    count=0
    with workspace.connect() as db:
        db.execute("BEGIN IMMEDIATE");workspace._must_scope(db,scope)
        # Policy may have changed before acquiring the write lock.
        setting=db.execute("SELECT value FROM v2_settings WHERE key='proactive'").fetchone()
        if not setting or json.loads(setting[0]) is not True:return 0
        rows=db.execute("""SELECT m.*,e.topic,e.event_state,e.event_date,e.valid_until
            FROM v21_memory_meta e JOIN memories m ON e.memory_id=m.id AND e.character_id=m.character_id AND e.contact_id=m.contact_id
            WHERE e.character_id=? AND e.contact_id=? AND e.event_state='open' AND m.kind='episode'
              AND m.status='confirmed' AND m.origin='user' AND m.sensitive=0
              AND e.event_date>=? AND (e.valid_until='' OR e.valid_until>=?)
              AND NOT EXISTS(SELECT 1 FROM proactive_events p WHERE p.character_id=m.character_id
                AND p.contact_id=m.contact_id AND p.kind=? AND p.source_id=m.id)
              ORDER BY e.event_date,m.id LIMIT 100""",(scope.character_id,scope.contact_id,floor,day,KIND)).fetchall()
        for row in rows:
            check=eligible(db,row,at)
            if check:count+=_insert(db,row,check,"pending",at)
    return count

def reconcile_all(workspace,at):
    """Discover local eligible scopes on opt-in/restart, including inactive tabs."""
    if not workspace.option("proactive",False):return 0
    floor=(at.date()-timedelta(days=3)).isoformat()
    with workspace.connect() as db:
        scopes=db.execute("""SELECT e.character_id,e.contact_id,MIN(c.id) AS conversation_id
            FROM v21_memory_meta e JOIN memories m ON m.id=e.memory_id AND m.character_id=e.character_id AND m.contact_id=e.contact_id
            JOIN characters k ON k.id=e.character_id AND k.enabled=1
            JOIN v2_conversations c ON c.character_id=e.character_id AND c.contact_id=e.contact_id
            WHERE e.event_state='open' AND e.event_date>=? AND (e.valid_until='' OR e.valid_until>=?)
            AND m.status='confirmed' AND m.sensitive=0 AND m.origin='user'
            AND NOT EXISTS(SELECT 1 FROM proactive_events p WHERE p.character_id=m.character_id AND p.contact_id=m.contact_id
            AND p.kind=? AND p.source_id=m.id)
            GROUP BY e.character_id,e.contact_id LIMIT 64""",
            (floor,at.date().isoformat(),KIND)).fetchall()
    count=0
    for row in scopes:
        count+=reconcile(workspace,Scope(row["character_id"],row["contact_id"],row["conversation_id"]),at)
    return count

def cancel(workspace,scope,mid,at=None):
    """Durable per-memory refusal, even before enabling ordinary accompaniment."""
    at=at or datetime.now().astimezone()
    with workspace.connect() as db:
        db.execute("BEGIN IMMEDIATE");workspace._must_scope(db,scope)
        row=event_row(db,scope,mid)
        if not row:return False
        changed=db.execute("""UPDATE proactive_events SET state='cancelled',topic='',updated_at=?
            WHERE character_id=? AND contact_id=? AND kind=? AND source_id=? AND state IN ('pending','queued')""",
            (at.isoformat(),scope.character_id,scope.contact_id,KIND,mid)).rowcount
        if changed:return True
        check=eligible(db,row,at,ignore_boundary=True)
        return bool(check and _insert(db,row,check,"cancelled",at))

def cancel_open_db(db,scope,at,topics=()):
    """Durable user refusal inside the completed-turn transaction.

    An explicitly named topic suppresses that topic for this role/contact.
    Otherwise suppress only the current conversation's future check-ins.
    Explicit appointments are never touched.
    """
    count=0
    rows=db.execute("""SELECT m.*,e.topic,e.event_date,e.valid_until,e.source_at FROM memories m JOIN v21_memory_meta e ON
        m.id=e.memory_id AND m.character_id=e.character_id AND m.contact_id=e.contact_id
        WHERE m.character_id=? AND m.contact_id=? AND m.status='confirmed' AND m.origin='user' AND m.kind='episode'
        AND m.sensitive=0 AND e.event_state='open' AND e.event_date>=?""",
        (scope.character_id,scope.contact_id,(at.date()-timedelta(days=3)).isoformat())).fetchall()
    for row in rows:
        # During post recovery an older refusal cannot revoke later user speech.
        stated=time_of(row["source_at"])
        if stated is None or stated>at:continue
        check=eligible(db,row,at,ignore_boundary=True)
        if not check:continue
        if topics:
            if row["topic"] not in topics:continue
        elif check[0]["conversation_id"]!=scope.conversation_id:continue
        changed=db.execute("""UPDATE proactive_events SET state='cancelled',topic='',updated_at=?
            WHERE character_id=? AND contact_id=? AND kind=? AND source_id=? AND state IN ('pending','queued')""",
            (at.isoformat(),scope.character_id,scope.contact_id,KIND,row["id"])).rowcount
        count+=changed or _insert(db,row,check,"cancelled",at)
    return count

def projection(workspace,scope):
    """View only, no mutation and no claim. IDs must still belong to scope."""
    with workspace.connect() as db:
        workspace._must_scope(db,scope)
        rows=db.execute("""SELECT p.source_id,p.state,p.due_at,p.expires_at,p.updated_at FROM proactive_events p
            JOIN memories m ON p.source_id=m.id AND p.character_id=m.character_id AND p.contact_id=m.contact_id
            WHERE p.character_id=? AND p.contact_id=? AND p.kind=? AND m.status IN ('confirmed','superseded') AND m.sensitive=0
            ORDER BY p.source_id""",(scope.character_id,scope.contact_id,KIND)).fetchall()
        result={r["source_id"]:dict(r) for r in rows}
        at=datetime.now().astimezone()
        for r in result.values():
            if r["state"] in ("pending","queued") and at>=datetime.fromisoformat(r["expires_at"]):r["state"]="expired"
        return result
