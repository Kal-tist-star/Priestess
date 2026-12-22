"""Explicit read-only import of a legacy database COPY into the separate v2 workspace.
Unknown or cross-contact records are skipped. No old settings, credentials or media are imported.
"""
import hashlib,json,sqlite3,uuid
from pathlib import Path
from dataclasses import asdict
from .domain import CharacterCard
from .store import now
MAX=128*1024*1024

def _metadata(raw):
    try:
        v=json.loads(raw or "{}");return v if isinstance(v,dict) else None
    except (TypeError,ValueError):return None
def _cols(db,table):
    return {r[1] for r in db.execute("PRAGMA table_info("+table+")")}
def import_legacy(workspace,source):
    source=Path(source).resolve()
    if source==workspace.path.resolve() or not source.is_file() or source.stat().st_size>MAX:
        raise ValueError("请选择 128 MB 以内的旧版 SQLite 副本，不能选择当前 2.0 数据库")
    # A copied standalone DB only. Never read a companion WAL from a live database automatically.
    if Path(str(source)+"-wal").exists():raise ValueError("候选副本存在 WAL，请先通过旧版备份功能生成独立一致的 SQLite 副本")
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    src=sqlite3.connect(source.as_uri()+"?mode=ro",uri=True);src.row_factory=sqlite3.Row
    summary={"characters":0,"conversations":0,"messages":0,"unverified_memories":0,"skipped_sessions":0}
    try:
        src.execute("PRAGMA query_only=ON")
        if src.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("旧版副本完整性检查失败")
        if not {"id","title","persona_id","created_at","updated_at","metadata"}.issubset(_cols(src,"sessions")) or not {"session_id","role","content","timestamp","metadata"}.issubset(_cols(src,"messages")):
            raise ValueError("旧版结构未核实，未导入")
        feedback_personas=set();blocked_sessions=set()
        if {"persona","session_id"}.issubset(_cols(src,"memory_feedback")):
            for row in src.execute("SELECT persona,session_id FROM memory_feedback"):
                feedback_personas.add(row[0]);blocked_sessions.add(row[1])
        with workspace.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM v2_imports WHERE source_fingerprint=?",(digest,)).fetchone():raise ValueError("此副本已导入")
            mapping={}
            for s in src.execute("SELECT id,title,persona_id,created_at,updated_at,metadata FROM sessions ORDER BY created_at,id"):
                md=_metadata(s["metadata"])
                role=str(s["persona_id"] or "")
                # Fail closed for unknown contact identity, group/foreign channel, all sessions with old feedback rules.
                if not role or len(role)>80 or md is None or md.get("contact_id") not in (None,"","owner:"+role) or md.get("channel") in ("qq","wechat","group") or md.get("is_group") or s["id"] in blocked_sessions or role in feedback_personas:
                    summary["skipped_sessions"]+=1;continue
                messages=[]
                for m in src.execute("SELECT role,content,timestamp,metadata FROM messages WHERE session_id=? ORDER BY timestamp,rowid",(s["id"],)):
                    mm=_metadata(m["metadata"])
                    if mm is None or m["role"] not in ("user","assistant") or not m["content"] or mm.get("is_error") or mm.get("silence") or mm.get("reply_status")=="partial":continue
                    if mm.get("is_group") or mm.get("sender_id") or mm.get("source") in ("qq","wechat"):continue
                    if len(str(m["content"]))>12000:continue # don't truncate legacy messages
                    messages.append(m)
                if not messages:summary["skipped_sessions"]+=1;continue
                if role not in mapping:
                    uid=str(uuid.uuid4());mapping[role]=uid
                    card=CharacterCard(uid,role,identity="从旧版导入的角色，具体人设尚未核实；请在角色编辑器中确认。",tone="自然交流")
                    db.execute("INSERT INTO characters(id,card_json,created_at) VALUES(?,?,?)",(uid,json.dumps(asdict(card),ensure_ascii=False),now()))
                    db.execute("INSERT INTO character_state VALUES(?,?,?,?)",(uid,"平静","休息",now()));summary["characters"]+=1
                cid=mapping[role];sid=str(uuid.uuid4())
                db.execute("INSERT INTO v2_conversations VALUES(?,?,?,?,?,?)",(sid,cid,"owner",("[旧版] "+str(s["title"] or "聊天"))[:80],str(s["created_at"] or now()),str(s["updated_at"] or now())))
                summary["conversations"]+=1
                for m in messages:
                    mid=str(uuid.uuid4());tid="legacy:"+str(uuid.uuid4())
                    db.execute("INSERT INTO v2_messages VALUES(?,?,?,?,?,?,?,?,?)",(mid,sid,cid,"owner",tid,m["role"],str(m["content"]),str(m["timestamp"] or now()),json.dumps({"legacy_import":"unverified"})))
                    summary["messages"]+=1
            # Legacy memory provenance is conservative: only exact owner, utterance, nonsensitive.
            if {"id","persona_id","owner_id","user_msg","kind","sensitivity","proactive_use","timestamp"}.issubset(_cols(src,"memories")):
                for m in src.execute("SELECT id,persona_id,owner_id,user_msg,kind,sensitivity,proactive_use,timestamp FROM memories"):
                    role=m["persona_id"];text=str(m["user_msg"] or "").strip()
                    if role not in mapping or role in feedback_personas or m["owner_id"]!="owner:"+role or m["kind"]!="utterance" or m["sensitivity"]!=0 or m["proactive_use"]!="yes" or not 0<len(text)<=500:continue
                    cid=mapping[role];mid=str(uuid.uuid4());t=now()
                    digest_m=hashlib.sha256(("fact\nuser\n"+text).encode()).hexdigest()
                    cur=db.execute("INSERT OR IGNORE INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (mid,cid,"owner",text,json.dumps(["legacy-memory:"+str(m["id"])]),"fact","user","unverified",0,str(m["timestamp"] or t),t,None,digest_m))
                    if cur.rowcount:
                        db.execute("INSERT INTO memory_events(character_id,contact_id,memory_id,action,created_at) VALUES(?,?,?,?,?)",(cid,"owner",mid,"legacy_import",t));summary["unverified_memories"]+=1
            db.execute("INSERT INTO v2_imports VALUES(?,?,?)",(digest,now(),json.dumps(summary)))
        return summary
    finally:src.close()
