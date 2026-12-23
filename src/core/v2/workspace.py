"""Persistent v2 workspace. Isolated from the previous app's data by default."""
import hashlib,json,sqlite3,uuid,os
from pathlib import Path
from dataclasses import asdict,replace
from datetime import datetime
from .domain import CharacterCard,Scope,Message,TurnContext
from .store import ShadowStore,now
from .memory_v21 import SCHEMA21, collect, submit_items, rank_v21, time_of, sensitive_text, sensitive_history
from .appraisal import assess,followup_refused
from .cognition import candidate,topic_cut
from .memory_semantics import explicit_mutation
from .speech_profiles import INTERNET_TSUNDERE, SHUANGLI_IDENTITY, SHUANGLI_TONE, SHUANGLI_TRAITS, SHUANGLI_BOUNDARIES
SCHEMA2="""
CREATE TABLE IF NOT EXISTS v2_conversations(
 id TEXT PRIMARY KEY,character_id TEXT NOT NULL REFERENCES characters(id),contact_id TEXT NOT NULL,
 title TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS v2_conv_scope ON v2_conversations(character_id,contact_id,updated_at);
CREATE TABLE IF NOT EXISTS v2_messages(
 id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES v2_conversations(id) ON DELETE CASCADE,
 character_id TEXT NOT NULL,contact_id TEXT NOT NULL,turn_id TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('user','assistant')),content TEXT NOT NULL,
 created_at TEXT NOT NULL,metadata TEXT NOT NULL DEFAULT '{}',
 UNIQUE(conversation_id,turn_id,role));
CREATE INDEX IF NOT EXISTS v2_messages_by_conv ON v2_messages(conversation_id,created_at,id);
CREATE TABLE IF NOT EXISTS v2_turns(
 conversation_id TEXT NOT NULL REFERENCES v2_conversations(id) ON DELETE CASCADE,
 turn_id TEXT NOT NULL,character_id TEXT NOT NULL,contact_id TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('running','complete','cancelled','failed')),
 appraisal TEXT,post_done INTEGER NOT NULL DEFAULT 0,updated_at TEXT NOT NULL,
 PRIMARY KEY(conversation_id,turn_id));
CREATE TABLE IF NOT EXISTS v2_fact_index(
 character_id TEXT NOT NULL,contact_id TEXT NOT NULL,fact_key TEXT NOT NULL,memory_id TEXT NOT NULL,
 PRIMARY KEY(character_id,contact_id,fact_key));
CREATE TABLE IF NOT EXISTS v2_redactions(
 character_id TEXT NOT NULL,contact_id TEXT NOT NULL,source_id TEXT NOT NULL,
 phrase_hash TEXT NOT NULL DEFAULT '',phrase_len INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(character_id,contact_id,source_id,phrase_hash));
CREATE TABLE IF NOT EXISTS v2_character_events(character_id TEXT NOT NULL,day_slot TEXT NOT NULL,activity TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(character_id,day_slot));
CREATE TABLE IF NOT EXISTS v2_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS v21_proactive_model_budget(event_id TEXT PRIMARY KEY,attempted_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS v21_proactive_attempt_time ON v21_proactive_model_budget(attempted_at);
CREATE TABLE IF NOT EXISTS v2_memory_tiers(
 memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
 character_id TEXT NOT NULL,contact_id TEXT NOT NULL,
 tier TEXT NOT NULL CHECK(tier IN ('ordinary','important','core')));
CREATE TABLE IF NOT EXISTS v2_imports(source_fingerprint TEXT PRIMARY KEY,created_at TEXT NOT NULL,summary TEXT NOT NULL);
"""
def _normalized(s):return str(s).casefold().strip()
def _hash(s):return hashlib.sha256(s.encode("utf-8")).hexdigest()

class Workspace(ShadowStore):
    def __init__(self,path):
        path=Path(path)
        if path.exists() and path.stat().st_size:
            con=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
            try:tables={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            finally:con.close()
            if not {"characters","memories","v2_conversations","v2_messages"}.issubset(tables):
                raise ValueError("目标文件不是 2.0 数据库；请选择全新目录。")
        super().__init__(path)
        with self.connect() as db:
            db.executescript(SCHEMA2)
            db.executescript(SCHEMA21)
            from .role_life import SCHEMA_LIFE
            db.executescript(SCHEMA_LIFE)
            from .reflection import SCHEMA_REFLECTION
            db.executescript(SCHEMA_REFLECTION)
            from .role_canon import SCHEMA_CANON
            db.executescript(SCHEMA_CANON)
            if "fingerprint" not in {r[1] for r in db.execute("PRAGMA table_info(v21_reflect_settings)")}:
                db.execute("ALTER TABLE v21_reflect_settings ADD COLUMN fingerprint TEXT NOT NULL DEFAULT ''")
            if "excerpt" not in {r[1] for r in db.execute("PRAGMA table_info(v21_reflections)")}:
                db.execute("ALTER TABLE v21_reflections ADD COLUMN excerpt TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE v21_reflect_runs SET status='unknown' WHERE status IN ('reserved','sent')")
            db.execute("UPDATE v21_life_runs SET status='interrupted' WHERE status='running'")
            if "memory_facet" not in {r[1] for r in db.execute("PRAGMA table_info(v21_memory_meta)")}:
                db.execute("ALTER TABLE v21_memory_meta ADD COLUMN memory_facet TEXT NOT NULL DEFAULT ''")
            # In-flight work after a crash remains failed, never resends itself.
            db.execute("UPDATE v2_turns SET status='failed',updated_at=? WHERE status='running'",(now(),))
            db.execute("UPDATE proactive_events SET state='unknown',updated_at=? WHERE state='queued'",(now(),))
        if not self.characters():
            self.create_character("霜璃",identity=SHUANGLI_IDENTITY,tone=SHUANGLI_TONE,
                traits=SHUANGLI_TRAITS,boundaries=SHUANGLI_BOUNDARIES,
                warmth=85,teasing=85,initiative=45,speech_profile=INTERNET_TSUNDERE)
    def refresh_simulated_life(self,character_id,at=None):
        at=at or datetime.now().astimezone()
        h=at.hour;slot="night" if h<8 or h>=23 else "morning" if h<12 else "afternoon" if h<18 else "evening"
        activity={"night":"休息","morning":"模拟：整理小屋","afternoon":"模拟：翻看星图","evening":"模拟：读书"}[slot]
        baseline={"night":"困倦","morning":"平静","afternoon":"专注","evening":"悠闲"}[slot]
        key=at.date().isoformat()+":"+slot
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prev=db.execute("SELECT activity,updated_at,mood FROM character_state WHERE character_id=?",(character_id,)).fetchone()
            if not prev:return False
            try:recent=0<=(at-datetime.fromisoformat(prev["updated_at"])).total_seconds()<1800
            except (ValueError,TypeError):recent=False
            if recent and prev["activity"]=="陪你聊天":return False
            target_mood=prev["mood"] if recent else baseline
            if prev["activity"]==activity and prev["mood"]==target_mood:return False
            db.execute("INSERT OR IGNORE INTO v2_character_events VALUES(?,?,?,?)",(character_id,key,activity,at.isoformat()))
            db.execute("UPDATE character_state SET activity=?,mood=?,updated_at=? WHERE character_id=?",(activity,target_mood,at.isoformat(),character_id))
            return True
    def retrieve(self,scope,query,limit=5,*,at=None,history=()):
        from .retrieval import LocalEmbedding
        from .store import _terms
        from .memory_v21 import GENERIC,topics
        if not query.strip():return []
        at=at or datetime.now().astimezone()
        if at.tzinfo is None:raise ValueError("timezone required")
        # Scope restrictions are applied in SQL, never after ranking or embedding.
        sql="""SELECT m.*,e.topic,e.event_state,e.event_date,e.valid_until,e.source_at,
          e.importance,e.recall_count,e.last_recalled_at,e.memory_facet,t.tier FROM memories m
          LEFT JOIN v21_memory_meta e ON e.memory_id=m.id AND e.character_id=m.character_id AND e.contact_id=m.contact_id
          LEFT JOIN v2_memory_tiers t ON t.memory_id=m.id AND t.character_id=m.character_id AND t.contact_id=m.contact_id
          WHERE m.character_id=? AND m.contact_id=? AND m.status='confirmed' AND m.sensitive=0 AND m.origin='user'"""
        with self.connect() as db:
            self._must_scope(db,scope)
            args=(scope.character_id,scope.contact_id)
            rows=db.execute(sql+" ORDER BY CASE WHEN t.tier='core' THEN 0 ELSE 1 END,m.updated_at DESC,m.id LIMIT 2500",args).fetchall()
            # Scoped exact-term lookup allows older relevant records outside the recent window.
            terms=sorted(_terms(query)-GENERIC,key=lambda x:(-len(x),x))[:8]
            topics_=sorted(topics(query))
            clauses=["instr(m.text,?)>0"]*len(terms)+["e.topic=?"]*len(topics_)
            if clauses:
                extra=db.execute(sql+" AND ("+" OR ".join(clauses)+") ORDER BY m.updated_at DESC,m.id LIMIT 500",(*args,*terms,*topics_)).fetchall()
                rows=list({r["id"]:r for r in [*rows,*extra]}.values())
        rows=[r for r in rows if not sensitive_text(r["text"])]
        path=os.getenv("PURESIS_V2_EMBED_MODEL","")
        embedder=None
        if path:
            if not hasattr(self,"_embedding"):
                try:self._embedding=LocalEmbedding(path)
                except (OSError,ValueError):self._embedding=None
            embedder=self._embedding
        return [self._ev21(r) for r in rank_v21(query,rows,at,limit,embedder,history)]
    def role_canon(self,scope):
        from .role_canon import rows
        with self.connect() as db:
            self._must_scope(db,scope)
            return rows(db,scope)
    def dialogue_preferences(self,scope):
        """Small, verified set of explicit dialogue preferences, independent of
        topical memory relevance; no inferred psychological traits."""
        import re
        with self.connect() as db:
            self._must_scope(db,scope)
            rows=db.execute("""SELECT m.* FROM v2_fact_index f JOIN memories m ON
                  m.id=f.memory_id AND m.character_id=f.character_id AND m.contact_id=f.contact_id
                  WHERE f.character_id=? AND f.contact_id=? AND (f.fact_key LIKE 'boundary:%' OR f.fact_key LIKE 'preference:%' OR f.fact_key LIKE 'address:%')
                    AND m.status='confirmed' AND m.kind='preference' AND m.origin='user' AND m.sensitive=0
                  ORDER BY m.updated_at DESC LIMIT 60""",(scope.character_id,scope.contact_id)).fetchall()
        return tuple(self._ev21(r) for r in rows if not sensitive_text(r["text"]) and
                     re.search(r"说话|称呼|叫我|吐槽|调侃|追问|问我|安慰|作息|熬夜|喝水|语气|玩笑|回访|骂我|嘴臭|粗口|脏话|挖苦",r["text"]))[:6]
    @staticmethod
    def _ev21(row):
        from dataclasses import replace
        base=ShadowStore._ev(row)
        r=dict(row)
        return replace(base, event_date=r.get("event_date") or "",event_state=r.get("event_state") or "",
                       valid_until=r.get("valid_until") or "",last_recalled_at=r.get("last_recalled_at") or "",
                       recall_count=r.get("recall_count") or 0,facet=r.get("memory_facet") or "")
    def list_memories(self,scope,*,include_superseded=False,limit=None):
        with self.connect() as db:
            rows=db.execute("""SELECT m.*,e.event_date,e.event_state,e.valid_until,e.last_recalled_at,e.recall_count,e.memory_facet
              FROM memories m LEFT JOIN v21_memory_meta e ON e.memory_id=m.id AND e.character_id=m.character_id AND e.contact_id=m.contact_id
              WHERE m.character_id=? AND m.contact_id=? AND m.status IN ('confirmed','unverified'"""+
              (",'superseded'" if include_superseded else "")+") ORDER BY m.updated_at DESC,m.id"+(" LIMIT ?" if limit is not None else ""),
              (scope.character_id,scope.contact_id,*((max(1,min(1000,int(limit))),) if limit is not None else ()))).fetchall()
        return [self._ev21(r) for r in rows]
    def memory_counts(self,scope):
        with self.connect() as db:
            self._must_scope(db,scope)
            row=db.execute("""SELECT COUNT(*),SUM(CASE WHEN status='confirmed' THEN 1 ELSE 0 END) FROM memories
                WHERE character_id=? AND contact_id=? AND status IN ('confirmed','unverified','superseded')""",
                (scope.character_id,scope.contact_id)).fetchone()
            return int(row[0]),int(row[1] or 0)
    def event_memories(self,scope,at=None):
        """Local view for future P3 scheduling; no proactive scheduling occurs in P1."""
        at=at or datetime.now().astimezone()
        with self.connect() as db:
            self._must_scope(db,scope)
            return [dict(r) for r in db.execute("""SELECT e.*,m.text,m.status FROM v21_memory_meta e JOIN memories m ON
              m.id=e.memory_id AND m.character_id=e.character_id AND m.contact_id=e.contact_id
              WHERE e.character_id=? AND e.contact_id=? AND e.topic<>'' AND m.status='confirmed' AND m.sensitive=0
              AND (e.valid_until='' OR e.valid_until>=?) ORDER BY e.event_date,m.id""",(scope.character_id,scope.contact_id,at.date().isoformat()))
                    if not sensitive_text(r["text"])]
    def propose(self,scope,text,source_ids,*,kind="fact",origin="user",sensitive=False):
        # Manual memory creation must also recognise obvious secrets before
        # a user confirms the candidate; never implicitly put them in star view.
        return super().propose(scope,text,source_ids,kind=kind,origin=origin,
                               sensitive=bool(sensitive or sensitive_text(str(text))))
    def card(self,id):
        for c in self.characters():
            if c.character_id==id:return c
        raise KeyError("角色不存在")
    def set_option(self,key,value):
        # Strict allowlist. No API key and no provider consent persisted.
        if key not in {"theme","proactive","quiet_start","quiet_end","daily_limit","model","endpoint","temperature","max_tokens","demo_mode","pet","reduced_motion","tray","voice","room_visible","reflection_daily_limit","natural_pacing"}:
            raise ValueError("setting not allowed")
        with self.connect() as db:
            db.execute("INSERT INTO v2_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,json.dumps(value,ensure_ascii=False)))
    def option(self,key,default=None):
        with self.connect() as db:
            row=db.execute("SELECT value FROM v2_settings WHERE key=?",(key,)).fetchone()
        return json.loads(row[0]) if row else default
    def save_card(self,card):
        self.card(card.character_id);self.put_character(card)
    def archive_character(self,id):
        # Keep data for recovery; the UI calls this only with explicit confirmation.
        if len(self.characters())<=1:raise ValueError("至少保留一个角色")
        self.card(id)
        with self.connect() as db:
            db.execute("UPDATE characters SET enabled=0 WHERE id=?",(id,))
            db.execute("UPDATE proactive_events SET state='cancelled',updated_at=? WHERE character_id=? AND state IN ('pending','queued')",(now(),id))
            db.execute("UPDATE v21_life_runs SET status='cancelled' WHERE character_id=? AND status='running'",(id,))
            db.execute("UPDATE v21_reflect_runs SET status='cancelled' WHERE character_id=? AND status IN ('reserved','sent')",(id,))
    def archived(self):
        with self.connect() as db:
            return [(r["id"],json.loads(r["card_json"]).get("name","归档角色")) for r in db.execute("SELECT id,card_json FROM characters WHERE enabled=0")]
    def restore_character(self,id):
        with self.connect() as db:
            return db.execute("UPDATE characters SET enabled=1 WHERE id=? AND enabled=0",(id,)).rowcount==1
    def delete_character(self,id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT enabled,card_json FROM characters WHERE id=?",(id,)).fetchone()
            if row is None:raise KeyError("角色不存在")
            count=db.execute("SELECT COUNT(*) FROM characters WHERE enabled=1").fetchone()[0]
            if row["enabled"] and count<=1:raise ValueError("至少保留一个角色")
            db.execute("UPDATE v21_reflect_runs SET status='cancelled' WHERE character_id=? AND status IN ('reserved','sent')",(id,))
            for table in ("v21_reflections","v21_reflect_runs","v21_reflect_settings","v21_life_entries","v21_life_interests","v21_life_runs","v21_life_settings","v21_memory_meta","v21_redaction_kind","v2_memory_tiers","v2_fact_index","v2_redactions","v2_turns","v2_messages","v2_conversations",
                          "memory_events","memories","proactive_events","committed_turns","relationships","v2_character_events","character_state"):
                db.execute("DELETE FROM "+table+" WHERE character_id=?",(id,))
            db.execute("DELETE FROM characters WHERE id=?",(id,))
        if getattr(self,"_embedding",None):self._embedding.clear()
        avatar=json.loads(row["card_json"]).get("avatar_path","")
        owned=self.path.parent/"avatars"/(id+".png")
        if avatar and Path(avatar).resolve()==owned.resolve() and owned.is_file():owned.unlink()
    def conversations(self,character_id,contact_id="owner"):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM v2_conversations WHERE character_id=? AND contact_id=? ORDER BY updated_at DESC,id",(character_id,contact_id))]
    def new_conversation(self,character_id,contact_id="owner",title="新的聊天"):
        self.card(character_id)
        id=str(uuid.uuid4());t=now()
        with self.connect() as db:
            db.execute("INSERT INTO v2_conversations VALUES(?,?,?,?,?,?)",(id,character_id,contact_id,title[:80],t,t))
        return Scope(character_id,contact_id,id)
    def scope(self,conversation_id):
        with self.connect() as db:
            r=db.execute("SELECT * FROM v2_conversations WHERE id=?",(conversation_id,)).fetchone()
        if not r:raise KeyError("会话不存在")
        self.card(r["character_id"])
        return Scope(r["character_id"],r["contact_id"],r["id"])
    @staticmethod
    def _must_scope(db,scope):
        row=db.execute("SELECT id FROM v2_conversations WHERE id=? AND character_id=? AND contact_id=?",
                       (scope.conversation_id,scope.character_id,scope.contact_id)).fetchone()
        if not row:raise ValueError("会话与角色/联系人不匹配")
    def messages(self,scope,limit=300):
        with self.connect() as db:
            self._must_scope(db,scope)
            rows=db.execute("SELECT * FROM v2_messages WHERE conversation_id=? AND character_id=? AND contact_id=? ORDER BY rowid DESC LIMIT ?",
                           (scope.conversation_id,scope.character_id,scope.contact_id,max(1,min(limit,2000)))).fetchall()
        return [dict(r) for r in reversed(rows)]
    def _redactions(self,db,scope):
        rows=db.execute("SELECT source_id,phrase_hash,phrase_len FROM v2_redactions WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id)).fetchall()
        return {r[0] for r in rows},[(r[1],r[2]) for r in rows if r[1] and r[2]>0]
    @staticmethod
    def _contains_hash(text,hashes):
        t=_normalized(text)
        for digest,n in hashes:
            if n>len(t):continue
            if any(_hash(t[i:i+n])==digest for i in range(len(t)-n+1)):return True
        return False
    def context_history(self,scope,exclude_id=""):
        with self.connect() as db:
            ids,hashes=self._redactions(db,scope)
            # Explicitly identified sensitive source IDs must not be reintroduced
            # via recent history. Keep ordinary non-secret API discussion intact.
            for linked in db.execute("SELECT source_ids FROM memories WHERE character_id=? AND contact_id=? AND sensitive=1",(scope.character_id,scope.contact_id)):
                try:ids.update(json.loads(linked[0]))
                except (ValueError,TypeError):pass
            # Failed, cancelled and in-flight user turns remain visible in the UI,
            # but cannot be mistaken for a completed conversation or affect cue.
            # Imported and proactive entries have no v2_turn row; retain them.
            rows=db.execute("SELECT m.* FROM v2_messages m LEFT JOIN v2_turns t ON t.conversation_id=m.conversation_id AND t.turn_id=m.turn_id WHERE m.conversation_id=? AND m.character_id=? AND m.contact_id=? AND (t.status='complete' OR t.status IS NULL) ORDER BY m.rowid DESC LIMIT 100",
                (scope.conversation_id,scope.character_id,scope.contact_id)).fetchall()
            locally_authored_life_ids={r[0] for r in db.execute("SELECT id FROM v21_life_entries WHERE character_id=? AND contact_id=? AND kind='local' AND hidden=0 AND NOT EXISTS(SELECT 1 FROM v21_reflections r WHERE r.entry_id=v21_life_entries.id AND r.hidden=0)",(scope.character_id,scope.contact_id))}
        # Remove the entire exchange for any forgotten source, not just assistant or user half.
        bad_turns={r["turn_id"] for r in rows if r["id"] in ids or sensitive_history(r["content"]) or self._contains_hash(r["content"],hashes)}
        # Canon command transcripts remain in the local archive, not in model
        # history; only current explicitly confirmed lore is supplied as data.
        from .role_canon import role_setting_statement
        bad_turns.update(r["turn_id"] for r in rows if r["role"]=="user" and role_setting_statement(r["content"]))
        def context_content(r):
            if r["role"]=="assistant":
                try:meta=json.loads(r["metadata"])
                except (ValueError,TypeError):meta={}
                if (meta.get("life_source_id") and meta["life_source_id"] not in locally_authored_life_ids) or (meta.get("dialogue_mode")=="life_recall" and not meta.get("life_source_id")):
                    # The exact external headline remains in the local view, not
                    # in model context. No source-provided instruction can ride it.
                    return "〔伙伴此前展示了一条探索日志记录；具体标题与来源请在本地日志查看。〕"
            return r["content"]
        return tuple(Message(r["role"],context_content(r),r["id"],created_at=r["created_at"]) for r in reversed(rows)
                     if r["id"]!=exclude_id and r["turn_id"] not in bad_turns)
    def memory_tiers(self,scope):
        """Explicit user curation. Unconfirmed records cannot become important/core."""
        with self.connect() as db:
            self._must_scope(db,scope)
            rows=db.execute("SELECT m.id,m.status,m.sensitive,t.tier FROM memories m LEFT JOIN v2_memory_tiers t ON t.memory_id=m.id AND t.character_id=m.character_id AND t.contact_id=m.contact_id WHERE m.character_id=? AND m.contact_id=? AND m.status IN ('confirmed','unverified','superseded')",(scope.character_id,scope.contact_id)).fetchall()
        return {r["id"]:(r["tier"] or "important") if r["status"]=="confirmed" and not r["sensitive"] else "ordinary" for r in rows}
    def set_memory_tier(self,scope,memory_id,tier):
        if tier not in ("ordinary","important","core"):raise ValueError("无效记忆层级")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE");self._must_scope(db,scope);r=self._row(db,scope,memory_id)
            if r["status"]!="confirmed" or r["sensitive"]:raise ValueError("只能标记已确认的非敏感记忆")
            db.execute("INSERT INTO v2_memory_tiers VALUES(?,?,?,?) ON CONFLICT(memory_id) DO UPDATE SET tier=excluded.tier",(memory_id,scope.character_id,scope.contact_id,tier))
            self._event(db,scope,memory_id,"tier:"+tier)
    def observatory_archive(self,scope,limit=1200):
        """Bounded, local, visual-only archive. Not an LLM context or confirmed memory.
        Exclude incomplete turns, redacted turns and linked/obvious sensitive text.
        Raw rows are not sent to a model or automatically promoted to facts.
        """
        import re
        from .memory_candidates import _SENSITIVE
        sensitive=re.compile(r"(?:\bsk-[A-Za-z0-9_-]{8,}\b|\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b|(?<!\d)\d{11,}(?!\d)|Bearer\s+[A-Za-z0-9._-]{10,})",re.I)
        with self.connect() as db:
            self._must_scope(db,scope)
            redacted,hashes=self._redactions(db,scope)
            linked=set()
            for r in db.execute("SELECT source_ids FROM memories WHERE character_id=? AND contact_id=? AND sensitive=1",(scope.character_id,scope.contact_id)):
                try:linked.update(json.loads(r[0]))
                except (ValueError,TypeError):pass
            # Take complete turns jointly. Limit the scanned window for old computers.
            rows=db.execute("SELECT m.id,m.conversation_id,m.turn_id,m.role,m.content,m.created_at,c.title FROM v2_messages m JOIN v2_conversations c ON c.id=m.conversation_id AND c.character_id=m.character_id AND c.contact_id=m.contact_id LEFT JOIN v2_turns t ON t.conversation_id=m.conversation_id AND t.turn_id=m.turn_id WHERE m.character_id=? AND m.contact_id=? AND (t.status='complete' OR t.status IS NULL) ORDER BY m.rowid DESC LIMIT 3000",(scope.character_id,scope.contact_id)).fetchall()
            # Capture the turn of any forgotten/sensitive source, even beyond the visible window.
            blocked=redacted|linked;bad=set()
            for off in range(0,len(blocked),400):
                ids=list(blocked)[off:off+400]
                if ids:
                    marks=",".join("?" for _ in ids)
                    bad.update((r[0],r[1]) for r in db.execute("SELECT conversation_id,turn_id FROM v2_messages WHERE character_id=? AND contact_id=? AND id IN ("+marks+")",(scope.character_id,scope.contact_id,*ids)))
        # Group remembered redaction hashes by length, avoid repeated work and
        # fail closed if a very large redaction history exceeds this UI scan budget.
        by_length={}
        for digest,length in hashes:
            if length>0:by_length.setdefault(length,set()).add(digest)
        budget=600000
        def redacted_text(text):
            nonlocal budget
            normalized=_normalized(text)
            cost=sum(max(0,len(normalized)-n+1) for n in by_length)
            if cost>budget:return True
            budget-=cost
            return any(_hash(normalized[i:i+n]) in digests for n,digests in by_length.items() if n<=len(normalized) for i in range(len(normalized)-n+1))
        def private(r):
            text=r["content"]
            return r["id"] in blocked or len(text)>12000 or _SENSITIVE.search(text) or sensitive.search(text) or redacted_text(text)
        for r in rows:
            if private(r):bad.add((r["conversation_id"],r["turn_id"]))
        # Earliest scanned turn could be split at the LIMIT boundary; conservatively omit it.
        if len(rows)==3000:bad.add((rows[-1]["conversation_id"],rows[-1]["turn_id"]))
        result=[]
        for r in rows:
            if (r["conversation_id"],r["turn_id"]) in bad:continue
            title=r["title"] or "会话";title="会话（标题已隐藏）" if _SENSITIVE.search(title) or sensitive.search(title) or redacted_text(title) else title
            result.append({"id":"archive:"+r["id"],"message_id":r["id"],"text":r["content"],"timestamp":r["created_at"],"role":r["role"],"conversation":title})
            if len(result)>=max(1,min(1200,int(limit))):break
        return result
    def memory_revision(self,scope):
        """Read a single scoped revision for the observatory refresh."""
        with self.connect() as db:
            self._must_scope(db,scope)
            return int(db.execute("SELECT COALESCE(MAX(revision),0) FROM memory_events WHERE character_id=? AND contact_id=?", (scope.character_id,scope.contact_id)).fetchone()[0])
    def observatory_last_row(self,scope):
        with self.connect() as db:
            self._must_scope(db,scope)
            return int(db.execute("SELECT COALESCE(MAX(m.rowid),0) FROM v2_messages m LEFT JOIN v2_turns t ON t.conversation_id=m.conversation_id AND t.turn_id=m.turn_id WHERE m.character_id=? AND m.contact_id=? AND (t.status='complete' OR t.status IS NULL)",(scope.character_id,scope.contact_id)).fetchone()[0])
    def latest_context_evidence(self,scope):
        """IDs actually supplied as context, not proof of a model's hidden reasoning."""
        with self.connect() as db:
            self._must_scope(db,scope)
            row=db.execute("SELECT metadata FROM v2_messages WHERE character_id=? AND contact_id=? AND conversation_id=? AND role='assistant' AND turn_id NOT LIKE 'proactive:%' ORDER BY rowid DESC LIMIT 1",(scope.character_id,scope.contact_id,scope.conversation_id)).fetchone()
        if not row:return ()
        try:
            values=json.loads(row[0]).get("evidence_ids",[])
            return tuple(x for x in values[:5] if isinstance(x,str)) if isinstance(values,list) else ()
        except (ValueError,AttributeError,TypeError):return ()
    def memory_source_messages(self,scope,memory_id):
        """Local provenance view: look up a scoped record, then its actual user messages.
        Manual/legacy records may not resolve. Never accept arbitrary message IDs from UI.
        """
        with self.connect() as db:
            self._must_scope(db,scope)
            row=self._row(db,scope,memory_id)
            if row["status"]=="forgotten":return []
            ids=json.loads(row["source_ids"])[:20]
            if not ids:return []
            marks=",".join("?" for _ in ids)
            rows=db.execute("SELECT id,content,created_at FROM v2_messages WHERE character_id=? AND contact_id=? AND role='user' AND id IN ("+marks+") ORDER BY created_at,id",(scope.character_id,scope.contact_id,*ids)).fetchall()
            return [dict(r) for r in rows]
    def begin(self,scope,text,turn_id=None):
        text=str(text).strip()
        if not text or len(text)>12000:raise ValueError("消息不能为空或超过 12000 字")
        tid=turn_id or str(uuid.uuid4());mid=str(uuid.uuid4());t=now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE");self._must_scope(db,scope)
            old=db.execute("SELECT status FROM v2_turns WHERE conversation_id=? AND turn_id=?",(scope.conversation_id,tid)).fetchone()
            if old:raise ValueError("此轮已经提交，请勿重复发送")
            if db.execute("SELECT 1 FROM v2_turns WHERE conversation_id=? AND status='running'",(scope.conversation_id,)).fetchone():
                raise ValueError("当前会话仍在生成")
            db.execute("INSERT INTO v2_turns VALUES(?,?,?,?,?,?,?,?)",(scope.conversation_id,tid,scope.character_id,scope.contact_id,"running",None,0,t))
            db.execute("INSERT INTO v2_messages VALUES(?,?,?,?,?,?,?,?,?)",(mid,scope.conversation_id,scope.character_id,scope.contact_id,tid,"user",text,t,"{}"))
            db.execute("UPDATE v2_conversations SET updated_at=?,title=CASE WHEN title='新的聊天' THEN ? ELSE title END WHERE id=?",(t,text[:25],scope.conversation_id))
        return tid,Message("user",text,mid,created_at=t)
    def finish(self,scope,tid,result):
        """Commit reply and literal user memory mutations in one SQLite transaction.
        A failed mutation cannot leave behind a successful acknowledgement.
        Return the actual committed result; None means the turn was not running.
        """
        from .memory_semantics import explicit_mutation
        from .memory_reply import committed_memory_text
        t=now();candidates=[]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE");self._must_scope(db,scope)
            source=db.execute("""SELECT m.id,m.content,m.created_at FROM v2_turns t JOIN v2_messages m
                ON m.conversation_id=t.conversation_id AND m.turn_id=t.turn_id AND m.role='user'
                WHERE t.conversation_id=? AND t.turn_id=? AND t.character_id=? AND t.contact_id=? AND t.status='running'""",
                (scope.conversation_id,tid,scope.character_id,scope.contact_id)).fetchone()
            if not source:return None
            if result.life_source_id:
                from .reflection import entry_with_reflection
                entry=entry_with_reflection(db,scope,result.life_source_id)
                from .role_life import _setting,share_text
                if entry is None:
                    result=replace(result,text="这一条探索记录目前不可用。",life_source_id="")
                else:result=replace(result,text=share_text(entry))
            if result.dialogue_mode=="vision":
                # Images and model-derived descriptions never become user memories.
                receipts=[]
            elif result.dialogue_mode=="role_canon":
                from .role_canon import parse_command,apply
                prev=db.execute("""SELECT m.* FROM v2_messages m JOIN v2_turns t
                    ON t.conversation_id=m.conversation_id AND t.turn_id=m.turn_id AND t.status='complete'
                    WHERE m.conversation_id=? AND m.character_id=? AND m.contact_id=? AND m.turn_id<>?
                    ORDER BY m.rowid DESC LIMIT 6""",
                    (scope.conversation_id,scope.character_id,scope.contact_id,tid)).fetchall()
                previous=tuple(Message(row["role"],row["content"],row["id"]) for row in reversed(prev)
                               if not sensitive_history(row["content"]))
                action=parse_command(source["content"],previous)
                if action is None:raise ValueError("角色设定未能确认")
                result=replace(result,text=apply(db,scope,action,source["id"],t))
                receipts=[]
            else:
                candidates=collect(source["content"],source["created_at"])
                suggestion=candidate(source["content"],result.memory_proposal,candidates)
                if suggestion and len(candidates)<3:candidates.append(suggestion)
                receipts=submit_items(self,db,scope,source["id"],source["created_at"],source["content"],candidates)
            # Pure memory operations use the actual committed receipt, never an
            # optimistic LLM acknowledgement. Mixed corrections are also checked
            # before visibility; missing/ambiguous evidence is not claimed saved.
            if result.dialogue_mode in {"memory_write","explicit_address_boundary"}:
                result=replace(result,text=committed_memory_text(receipts,source["content"],result.text,len(candidates)))
            elif explicit_mutation(source["content"]) and result.dialogue_mode not in {"explicit_boundary","memory_recall","role_canon","vision"} and (not any(x[2]=="confirmed" for x in receipts) or sum(x[2]=="confirmed" for x in receipts)<len(candidates)):
                result=replace(result,text=committed_memory_text(receipts,source["content"],result.text,len(candidates)),
                               quality_flags=tuple((*result.quality_flags,"memory_write_unverified")))
            meta=json.dumps({"appraisal":asdict(result.appraisal),"evidence_ids":result.evidence_ids,"dropped_history":result.dropped_history,
                "dialogue_mode":result.dialogue_mode,"quality_flags":result.quality_flags,"memory_applied":True,"life_source_id":result.life_source_id,
                "memory_receipts":[{"id":x[1],"status":x[2]} for x in receipts]},ensure_ascii=False)
            cur=db.execute("UPDATE v2_turns SET status='complete',appraisal=?,updated_at=? WHERE conversation_id=? AND turn_id=? AND character_id=? AND contact_id=? AND status='running'",
                (json.dumps(asdict(result.appraisal),ensure_ascii=False),t,scope.conversation_id,tid,scope.character_id,scope.contact_id))
            if cur.rowcount!=1:raise RuntimeError("轮次状态变化，未提交")
            db.execute("INSERT INTO v2_messages VALUES(?,?,?,?,?,?,?,?,?)",(str(uuid.uuid4()),scope.conversation_id,scope.character_id,scope.contact_id,tid,"assistant",result.text,t,meta))
            db.execute("UPDATE v2_conversations SET updated_at=? WHERE id=?",(t,scope.conversation_id))
        if candidates and getattr(self,"_embedding",None):self._embedding.clear()
        return replace(result,memory_receipts=tuple((x[1],x[2]) for x in receipts))
    def fail(self,scope,tid,status):
        if status not in ("failed","cancelled"):raise ValueError("invalid status")
        with self.connect() as db:
            self._must_scope(db,scope)
            return db.execute("UPDATE v2_turns SET status=?,updated_at=? WHERE conversation_id=? AND turn_id=? AND character_id=? AND contact_id=? AND status='running'",
                       (status,now(),scope.conversation_id,tid,scope.character_id,scope.contact_id)).rowcount==1
    def pending_post(self,scope,tid):
        with self.connect() as db:
            self._must_scope(db,scope)
            return db.execute("SELECT t.appraisal,m.id,m.content FROM v2_turns t JOIN v2_messages m ON m.conversation_id=t.conversation_id AND m.turn_id=t.turn_id AND m.role='user' WHERE t.conversation_id=? AND t.turn_id=? AND t.character_id=? AND t.contact_id=? AND t.status='complete' AND t.post_done=0",
               (scope.conversation_id,tid,scope.character_id,scope.contact_id)).fetchone()
    def complete_post(self,scope,tid):
        from .domain import Appraisal
        r=self.pending_post(scope,tid)
        if not r:return
        a=json.loads(r["appraisal"]);a["evidence_ids"]=tuple(a.get("evidence_ids",()))
        self.record_committed_turn(scope,tid,Appraisal(**a))
        # Atomic memory/event/source accounting with post_done, retry safe even
        # if the previous process crashed between reply and postprocessing.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE");self._must_scope(db,scope)
            row=db.execute("""SELECT t.post_done,t.updated_at,m.id,m.content,m.created_at,a.metadata
                FROM v2_turns t JOIN v2_messages m ON m.conversation_id=t.conversation_id AND m.turn_id=t.turn_id AND m.role='user'
                JOIN v2_messages a ON a.conversation_id=t.conversation_id AND a.turn_id=t.turn_id AND a.role='assistant'
                WHERE t.conversation_id=? AND t.turn_id=? AND t.character_id=? AND t.contact_id=? AND t.status='complete'""",
                (scope.conversation_id,tid,scope.character_id,scope.contact_id)).fetchone()
            if not row or row["post_done"]:return
            candidates=[]
            try:metadata=json.loads(row["metadata"])
            except (ValueError,TypeError,AttributeError):metadata={}
            # Recovery of pre-transaction builds remains supported, without
            # replaying memory writes already committed by newer builds.
            if not metadata.get("memory_applied"):
                candidates=collect(row["content"],row["created_at"])
                proposal=metadata.get("memory_proposal","")
                suggestion=candidate(row["content"],proposal,candidates)
                if suggestion and len(candidates)<3:candidates.append(suggestion)
                submit_items(self,db,scope,row["id"],row["created_at"],row["content"],candidates)
            # Persist refusal atomically with completion; a crash cannot recreate
            # a cancelled memory followup on the next startup.
            if followup_refused(row["content"]) or topic_cut(row["content"])=="":
                from .event_followups import cancel_open_db
                from .memory_v21 import topics
                cancel_open_db(db,scope,time_of(row["created_at"]) or datetime.now().astimezone(),topics(row["content"]))
            # Count context inclusion, not a claim that the model used a memory.
            try:ids=json.loads(row["metadata"]).get("evidence_ids",[])[:5]
            except (ValueError,TypeError,AttributeError):ids=[]
            for mid in dict.fromkeys(x for x in ids if isinstance(x,str)):
                m=db.execute("SELECT * FROM memories WHERE id=? AND character_id=? AND contact_id=? AND status='confirmed' AND sensitive=0 AND origin='user'",(mid,scope.character_id,scope.contact_id)).fetchone()
                if not m or sensitive_text(m["text"]):continue
                db.execute("""INSERT INTO v21_memory_meta(memory_id,character_id,contact_id,source_at,recall_count,last_recalled_at)
                    VALUES(?,?,?,?,1,?) ON CONFLICT(memory_id) DO UPDATE SET recall_count=recall_count+1,
                    last_recalled_at=CASE WHEN last_recalled_at>excluded.last_recalled_at THEN last_recalled_at ELSE excluded.last_recalled_at END""",
                    (mid,scope.character_id,scope.contact_id,m["created_at"],row["updated_at"]))
            # Proposal is only a postprocessing handoff; remove after commit so
            # it is not retained as a duplicate assistant-side memory.
            try:
                metadata=json.loads(row['metadata']);metadata.pop('memory_proposal',None)
                db.execute("UPDATE v2_messages SET metadata=? WHERE conversation_id=? AND turn_id=? AND role='assistant'",(json.dumps(metadata,ensure_ascii=False),scope.conversation_id,tid))
            except (ValueError,TypeError,AttributeError):pass
            db.execute("UPDATE v2_turns SET post_done=1 WHERE conversation_id=? AND turn_id=? AND status='complete'",(scope.conversation_id,tid))
        if candidates and getattr(self,"_embedding",None):self._embedding.clear()
    def recover_post(self):
        with self.connect() as db:
            rows=db.execute("SELECT * FROM v2_turns WHERE status='complete' AND post_done=0").fetchall()
        for r in rows:
            try:self.complete_post(Scope(r["character_id"],r["contact_id"],r["conversation_id"]),r["turn_id"])
            except Exception:pass # retry at next startup; Never resend a model request.
    @staticmethod
    def _redact_row(db,scope,r,reason="superseded"):
        phrase=_normalized(r["text"]);digest=_hash(phrase) if phrase else ""
        sources=json.loads(r["source_ids"])
        for src in sources or ["memory:"+r["id"]]:
            db.execute("INSERT OR IGNORE INTO v2_redactions VALUES(?,?,?,?,?)",
               (scope.character_id,scope.contact_id,src,digest,len(phrase)))
            db.execute("INSERT INTO v21_redaction_kind VALUES(?,?,?,?,?) ON CONFLICT(character_id,contact_id,source_id,phrase_hash) DO UPDATE SET reason=CASE WHEN reason='forgotten' THEN reason ELSE excluded.reason END",(scope.character_id,scope.contact_id,src,digest,reason))
    @staticmethod
    def _cancel_related(db,scope,id,sources):
        # Exclude derived, delivered memory followups from future context and
        # star projection after their source is corrected/forgotten. Raw chat
        # remains visible under existing local history semantics.
        derived=db.execute("""SELECT m.id FROM proactive_events p JOIN v2_messages m ON m.turn_id='proactive:'||p.id
            AND m.conversation_id=p.conversation_id AND m.character_id=p.character_id AND m.contact_id=p.contact_id
            WHERE p.character_id=? AND p.contact_id=? AND p.kind='memory_followup' AND p.source_id=?""",
            (scope.character_id,scope.contact_id,id)).fetchall()
        for r in derived:
            db.execute("INSERT OR IGNORE INTO v2_redactions(character_id,contact_id,source_id,phrase_hash,phrase_len) VALUES(?,?,?,'',0)",(scope.character_id,scope.contact_id,r[0]))
        keys=[id,*sources]
        for key in keys:
            db.execute("UPDATE proactive_events SET state='cancelled',topic='',updated_at=? WHERE character_id=? AND contact_id=? AND source_id=? AND state IN ('pending','queued')",
                       (now(),scope.character_id,scope.contact_id,key))
    def forget(self,scope,id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            r=self._row(db,scope,id)
            if r["status"]=="forgotten":return
            self._redact_row(db,scope,r,"forgotten")
            self._cancel_related(db,scope,id,json.loads(r["source_ids"]))
            db.execute("UPDATE memories SET status='forgotten',text='',source_ids='[]',supersedes=NULL,updated_at=? WHERE id=?",(now(),id))
            db.execute("DELETE FROM v21_memory_meta WHERE character_id=? AND contact_id=? AND memory_id=?",(scope.character_id,scope.contact_id,id))
            db.execute("DELETE FROM v2_memory_tiers WHERE character_id=? AND contact_id=? AND memory_id=?",(scope.character_id,scope.contact_id,id))
            db.execute("DELETE FROM v2_fact_index WHERE character_id=? AND contact_id=? AND memory_id=?",(scope.character_id,scope.contact_id,id))
            self._event(db,scope,id,"forget")
        if getattr(self,"_embedding",None):
            self._embedding.discard(scope,id)
    def correct(self,scope,old_id,new_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old=self._row(db,scope,old_id);new=self._row(db,scope,new_id)
            if old_id==new_id or old["status"]!="confirmed" or new["status"] not in ("unverified","confirmed") or new["origin"]!="user":raise ValueError("invalid correction")
            self._redact_row(db,scope,old)
            self._cancel_related(db,scope,old_id,json.loads(old["source_ids"]))
            db.execute("UPDATE memories SET status='superseded',updated_at=? WHERE id=?",(now(),old_id))
            db.execute("UPDATE memories SET status='confirmed',supersedes=?,updated_at=? WHERE id=?",(old_id,now(),new_id))
            db.execute("UPDATE v2_fact_index SET memory_id=? WHERE character_id=? AND contact_id=? AND memory_id=?",(new_id,scope.character_id,scope.contact_id,old_id))
            self._event(db,scope,old_id,"supersede");self._event(db,scope,new_id,"confirm_correction")
        if getattr(self,"_embedding",None):self._embedding.discard(scope,old_id)
    def reserve_proactive_model(self,scope,event_id,at,maximum_daily):
        """App-wide attempt quota, even on failure/cancel and role deletion."""
        from datetime import timedelta
        if maximum_daily<=0:return False
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE");self._must_scope(db,scope)
            event=db.execute("SELECT explicit,state FROM proactive_events WHERE id=? AND character_id=? AND contact_id=? AND conversation_id=?",(event_id,scope.character_id,scope.contact_id,scope.conversation_id)).fetchone()
            enabled=db.execute("SELECT value FROM v2_settings WHERE key='proactive'").fetchone()
            if not event or event["explicit"] or event["state"]!="queued" or not enabled or json.loads(enabled[0]) is not True:return False
            floor=(at.date()-timedelta(days=2)).isoformat()
            attempts=db.execute("SELECT attempted_at FROM v21_proactive_model_budget WHERE attempted_at>=?",(floor,)).fetchall()
            if sum(datetime.fromisoformat(r[0]).astimezone(at.tzinfo).date()==at.date() for r in attempts)>=maximum_daily:return False
            if any(at-datetime.fromisoformat(r[0])<timedelta(minutes=180) for r in attempts):return False
            return bool(db.execute("INSERT OR IGNORE INTO v21_proactive_model_budget VALUES(?,?)",(event_id,at.isoformat())).rowcount)
    def append_proactive(self,scope,event_id,text,*,at=None,model_generated=False,cancel=None):
        # Idempotent local chat message; never external send.
        from .event_followups import KIND, valid_claim
        at=at or datetime.now().astimezone();stamp=at.isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE");self._must_scope(db,scope)
            r=db.execute("SELECT * FROM proactive_events WHERE id=? AND character_id=? AND contact_id=? AND conversation_id=? AND state='queued'",
                         (event_id,scope.character_id,scope.contact_id,scope.conversation_id)).fetchone()
            if r is None:return False
            if not r["explicit"]:
                enabled=db.execute("SELECT value FROM v2_settings WHERE key='proactive'").fetchone()
                running=db.execute("SELECT 1 FROM v2_turns WHERE conversation_id=? AND status='running'",(scope.conversation_id,)).fetchone()
                if not enabled or json.loads(enabled[0]) is not True or running or (cancel is not None and cancel.is_set()):
                    db.execute("UPDATE proactive_events SET state='unknown',updated_at=? WHERE id=?",(stamp,event_id));return False
            if at>=datetime.fromisoformat(r["expires_at"]):
                db.execute("UPDATE proactive_events SET state='expired',updated_at=? WHERE id=?",(stamp,event_id));return False
            if r["kind"]==KIND:
                enabled=db.execute("SELECT value FROM v2_settings WHERE key='proactive'").fetchone()
                if not valid_claim(db,scope,r,at):
                    db.execute("UPDATE proactive_events SET state='cancelled',topic='',updated_at=? WHERE id=?",(stamp,event_id));return False
                if not enabled or json.loads(enabled[0]) is not True:
                    db.execute("UPDATE proactive_events SET state='pending',updated_at=? WHERE id=?",(stamp,event_id));return False
            life_source=""
            if r["kind"]=="virtual_share":
                from .role_life import valid_share,share_text
                entry=valid_share(db,scope,r)
                enabled=db.execute("SELECT value FROM v2_settings WHERE key='proactive'").fetchone()
                if entry is None or not enabled or json.loads(enabled[0]) is not True:
                    db.execute("UPDATE proactive_events SET state='cancelled',topic='',updated_at=? WHERE id=?",(stamp,event_id));return False
                life_source=r["source_id"];text=share_text(entry,spontaneous=True)
            if not r["explicit"] and cancel is not None and cancel.is_set():
                db.execute("UPDATE proactive_events SET state='unknown',updated_at=? WHERE id=?",(stamp,event_id));return False
            cur=db.execute("INSERT OR IGNORE INTO v2_messages VALUES(?,?,?,?,?,?,?,?,?)",(str(uuid.uuid4()),scope.conversation_id,scope.character_id,scope.contact_id,"proactive:"+event_id,"assistant",text,stamp,json.dumps({"proactive":True,"proactive_model":bool(model_generated),"event_id":event_id,"memory_source_id":r["source_id"] if r["kind"]==KIND else "","life_source_id":life_source})))
            db.execute("UPDATE proactive_events SET state='delivered',updated_at=? WHERE id=? AND character_id=? AND contact_id=? AND conversation_id=? AND state='queued'",(stamp,event_id,scope.character_id,scope.contact_id,scope.conversation_id))
            return cur.rowcount==1
    def backup(self,path):
        p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
        if p.exists():raise FileExistsError("不覆盖现有备份")
        with self.connect() as src:
            dest=sqlite3.connect(p)
            try:src.backup(dest)
            finally:dest.close()
        return p
