"""Shadow SQLite state for v2. Never opens or migrates the production database.
All memory access is character+contact scoped; graphs are projections, not facts.
"""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import json, re, sqlite3, uuid, hashlib
from .domain import CharacterCard, Evidence, Scope
SCHEMA = """
CREATE TABLE IF NOT EXISTS characters(
  id TEXT PRIMARY KEY, card_json TEXT NOT NULL, created_at TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS memories(
  id TEXT PRIMARY KEY, character_id TEXT NOT NULL REFERENCES characters(id),
  contact_id TEXT NOT NULL, text TEXT NOT NULL, source_ids TEXT NOT NULL,
  kind TEXT NOT NULL, origin TEXT NOT NULL, status TEXT NOT NULL
    CHECK(status IN ('confirmed','unverified','superseded','forgotten')),
  sensitive INTEGER NOT NULL CHECK(sensitive IN(0,1)),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, supersedes TEXT,
  digest TEXT NOT NULL, UNIQUE(character_id,contact_id,digest));
CREATE INDEX IF NOT EXISTS memory_scope ON memories(character_id,contact_id,status,updated_at);
CREATE TABLE IF NOT EXISTS memory_events(
  revision INTEGER PRIMARY KEY AUTOINCREMENT,
  character_id TEXT NOT NULL,contact_id TEXT NOT NULL,memory_id TEXT NOT NULL,
  action TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS event_scope ON memory_events(character_id,contact_id,revision);
CREATE TABLE IF NOT EXISTS character_state(
  character_id TEXT PRIMARY KEY REFERENCES characters(id), mood TEXT NOT NULL,
  activity TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS relationships(
  character_id TEXT NOT NULL REFERENCES characters(id), contact_id TEXT NOT NULL,
  interactions INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
  PRIMARY KEY(character_id,contact_id));
CREATE TABLE IF NOT EXISTS committed_turns(
  character_id TEXT NOT NULL REFERENCES characters(id), contact_id TEXT NOT NULL,
  conversation_id TEXT NOT NULL, turn_id TEXT NOT NULL, committed_at TEXT NOT NULL,
  PRIMARY KEY(character_id,contact_id,conversation_id,turn_id));
CREATE TABLE IF NOT EXISTS proactive_events(
  id TEXT PRIMARY KEY, character_id TEXT NOT NULL REFERENCES characters(id),
  contact_id TEXT NOT NULL, conversation_id TEXT NOT NULL, kind TEXT NOT NULL, topic TEXT NOT NULL, source_id TEXT NOT NULL,
  due_at TEXT NOT NULL, expires_at TEXT NOT NULL, state TEXT NOT NULL
    CHECK(state IN ('pending','queued','delivered','cancelled','expired','unknown')),
  explicit INTEGER NOT NULL CHECK(explicit IN (0,1)), updated_at TEXT NOT NULL,
  UNIQUE(character_id,contact_id,kind,source_id));
CREATE INDEX IF NOT EXISTS proactive_scope ON proactive_events(character_id,contact_id,state,due_at);
"""
def now():
    return datetime.now().astimezone().isoformat()
def _terms(t):
    # deterministic language-agnostic lexical fallback; characters/bigrams for CJK
    return set(re.findall(r"[a-z0-9]+", t.lower())) | {t[i:i+2] for i in range(len(t)-1) if all("\u4e00"<=c<="\u9fff" for c in t[i:i+2])}
class ShadowStore:
    def __init__(self,path):
        self.path=Path(path)
        if self.path.name.lower() in ("chats.db","chats.sqlite","chats.sqlite3"):
            raise ValueError("refusing to open legacy chat database as v2 shadow")
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript(SCHEMA)
            if "conversation_id" not in {r[1] for r in db.execute("PRAGMA table_info(proactive_events)")}:
                db.execute("ALTER TABLE proactive_events ADD COLUMN conversation_id TEXT NOT NULL DEFAULT ''")
                db.execute("UPDATE proactive_events SET state='unknown' WHERE state IN ('pending','queued')")
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=5)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA journal_mode=WAL")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    def put_character(self,card:CharacterCard):
        with self.connect() as db:
            db.execute("INSERT INTO characters(id,card_json,created_at) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET card_json=excluded.card_json",
                       (card.character_id,json.dumps(asdict(card),ensure_ascii=False),now()))
            db.execute("INSERT OR IGNORE INTO character_state VALUES(?,?,?,?)",(card.character_id,"平静","休息",now()))
    def create_character(self,name,**kwargs):
        card=CharacterCard(str(uuid.uuid4()),name,**kwargs)
        self.put_character(card);return card
    def characters(self):
        with self.connect() as db:
            rows=db.execute("SELECT card_json FROM characters WHERE enabled=1 ORDER BY created_at,id").fetchall()
        cards=[]
        for row in rows:
            data=json.loads(row[0])
            for k in ("traits","examples","boundaries"):data[k]=tuple(data.get(k,()))
            cards.append(CharacterCard(**data))
        return cards
    @staticmethod
    def _event(db,scope,id,action):
        db.execute("INSERT INTO memory_events(character_id,contact_id,memory_id,action,created_at) VALUES(?,?,?,?,?)",
                   (scope.character_id,scope.contact_id,id,action,now()))
    @staticmethod
    def _row(db,scope,id):
        row=db.execute("SELECT * FROM memories WHERE id=? AND character_id=? AND contact_id=?",
                       (id,scope.character_id,scope.contact_id)).fetchone()
        if row is None: raise KeyError("memory is not in this scope")
        return row
    def propose(self,scope:Scope,text,source_ids,*,kind="fact",origin="user",sensitive=False):
        """Only creates an unverified candidate; confirmation is an explicit separate action."""
        if not isinstance(text,str) or not 0<len(text.strip())<=500 or not source_ids:
            raise ValueError("invalid memory or missing provenance")
        if kind not in ("fact","episode","preference","promise","virtual_life"):
            raise ValueError("unknown memory kind")
        if origin not in ("user","inference","simulation"):
            raise ValueError("invalid origin")
        if kind=="virtual_life" and origin!="simulation":
            raise ValueError("virtual life must be labelled simulation")
        sources=tuple(dict.fromkeys(str(x) for x in source_ids if str(x).strip()))
        if not sources:raise ValueError("missing source")
        text=text.strip()
        digest=hashlib.sha256((kind+"\n"+origin+"\n"+text).encode()).hexdigest()
        id=str(uuid.uuid4());t=now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old=db.execute("SELECT id,status FROM memories WHERE character_id=? AND contact_id=? AND digest=?",
                           (scope.character_id,scope.contact_id,digest)).fetchone()
            if old:return old["id"] # forgotten candidates cannot silently resurrect
            db.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (id,scope.character_id,scope.contact_id,text,json.dumps(sources,ensure_ascii=False),
                        kind,origin,"unverified",int(bool(sensitive)),t,t,None,digest))
            self._event(db,scope,id,"propose")
        return id
    def confirm(self,scope,id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=self._row(db,scope,id)
            if row["status"]=="confirmed":return
            if row["status"]!="unverified" or row["origin"]!="user":
                raise ValueError("only user-sourced candidates can be confirmed")
            db.execute("UPDATE memories SET status='confirmed',updated_at=? WHERE id=?",(now(),id))
            self._event(db,scope,id,"confirm")
    def supersede(self,scope,old_id,new_id):
        if old_id==new_id:raise ValueError("identical memories")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old,new=self._row(db,scope,old_id),self._row(db,scope,new_id)
            if old["status"]!="confirmed" or new["status"] not in ("unverified","confirmed") or new["origin"]!="user":
                raise ValueError("invalid correction")
            db.execute("UPDATE memories SET status='superseded',updated_at=? WHERE id=?",(now(),old_id))
            db.execute("UPDATE memories SET status='confirmed',supersedes=?,updated_at=? WHERE id=?",(old_id,now(),new_id))
            self._event(db,scope,old_id,"supersede");self._event(db,scope,new_id,"confirm_correction")
    def forget(self,scope,id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=self._row(db,scope,id)
            if row["status"]=="forgotten":return
            # Keep opaque tombstone/digest for deduplication, scrub content and source references.
            db.execute("UPDATE memories SET status='forgotten',text='',source_ids='[]',supersedes=NULL,updated_at=? WHERE id=?",(now(),id))
            # Pending follow-ups keyed to this memory must not survive it.
            db.execute("UPDATE proactive_events SET state='cancelled',topic='',updated_at=? WHERE character_id=? AND contact_id=? AND source_id=? AND state IN ('pending','queued')",
                       (now(),scope.character_id,scope.contact_id,id))
            self._event(db,scope,id,"forget")
    @staticmethod
    def _ev(row):
        return Evidence(id=row["id"],character_id=row["character_id"],contact_id=row["contact_id"],
                        text=row["text"],source_ids=tuple(json.loads(row["source_ids"])),
                        status=row["status"],sensitive=bool(row["sensitive"]),kind=row["kind"],
                        timestamp=row["created_at"],origin=row["origin"])
    def list_memories(self,scope,*,include_superseded=False):
        with self.connect() as db:
            rows=db.execute("SELECT * FROM memories WHERE character_id=? AND contact_id=? AND status IN ('confirmed','unverified'"+(",'superseded'" if include_superseded else "")+") ORDER BY updated_at DESC,id",
                           (scope.character_id,scope.contact_id)).fetchall()
        return [self._ev(r) for r in rows]
    def retrieve(self,scope,query,limit=5):
        q=_terms(query)
        if not q:return []
        with self.connect() as db:
            rows=db.execute("SELECT * FROM memories WHERE character_id=? AND contact_id=? AND status='confirmed' AND sensitive=0 AND origin='user' LIMIT 10000",
                           (scope.character_id,scope.contact_id)).fetchall()
        ranked=[]
        for r in rows:
            terms=_terms(r["text"]);score=len(q&terms)
            if score:ranked.append((score,r["updated_at"],self._ev(r)))
        ranked.sort(key=lambda x:(x[0],x[1],x[2].id),reverse=True)
        return [x[2] for x in ranked[:max(0,min(limit,5))]]
    def graph(self,scope):
        # Same read transaction captures revision and nodes consistently.
        with self.connect() as db:
            db.execute("BEGIN")
            revision=db.execute("SELECT COALESCE(MAX(revision),0) FROM memory_events WHERE character_id=? AND contact_id=?",
                                (scope.character_id,scope.contact_id)).fetchone()[0]
            rows=db.execute("SELECT * FROM memories WHERE character_id=? AND contact_id=? AND status IN ('confirmed','unverified','superseded') AND sensitive=0 ORDER BY updated_at DESC LIMIT 500",
                            (scope.character_id,scope.contact_id)).fetchall()
        root="character:"+scope.character_id
        nodes=[{"id":root,"type":"character","label":"角色核心","status":"confirmed"}]
        edges=[]
        for r in rows:
            ev=self._ev(r);node="memory:"+ev.id
            nodes.append({"id":node,"type":ev.kind,"label":ev.text[:80],"status":ev.status,"sources":list(ev.source_ids)})
            edges.append({"from":root,"to":node,"type":"has_memory"})
        return {"character_id":scope.character_id,"contact_id":scope.contact_id,
                "revision":revision,"nodes":nodes,"edges":edges}
    def changes(self,scope,after=0):
        with self.connect() as db:
            rows=db.execute("SELECT revision,memory_id,action,created_at FROM memory_events WHERE character_id=? AND contact_id=? AND revision>? ORDER BY revision LIMIT 500",
                            (scope.character_id,scope.contact_id,after)).fetchall()
        return [dict(r) for r in rows]
    def record_committed_turn(self,scope,turn_id,appraisal):
        # Called only after authoritative message commit. Retry safe.
        t=now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur=db.execute("INSERT OR IGNORE INTO committed_turns VALUES(?,?,?,?,?)",(scope.character_id,scope.contact_id,scope.conversation_id,turn_id,t))
            if cur.rowcount==0:return False
            # Simulated mood reflects interaction, never punishes absence.
            explicit={"celebrate":"开心","comfort":"关心","listen":"关心","support":"关心","stay":"关心","space":"平静","recovered":"平静","banter":"俏皮"}
            prev=db.execute("SELECT mood,updated_at FROM character_state WHERE character_id=?",(scope.character_id,)).fetchone()
            mood=explicit.get(appraisal.mode)
            if mood is None:
                try: same_period=prev and (datetime.fromisoformat(t)-datetime.fromisoformat(prev["updated_at"])).total_seconds()<1800
                except (ValueError,TypeError):same_period=False
                mood=prev["mood"] if same_period else "平静"
            db.execute("UPDATE character_state SET mood=?,activity=?,updated_at=? WHERE character_id=?",(mood,"陪你聊天",t,scope.character_id))
            db.execute("INSERT INTO relationships VALUES(?,?,1,?) ON CONFLICT(character_id,contact_id) DO UPDATE SET interactions=interactions+1,updated_at=excluded.updated_at",
                       (scope.character_id,scope.contact_id,t))
        return True
    def state(self,scope):
        with self.connect() as db:
            s=db.execute("SELECT mood,activity,updated_at FROM character_state WHERE character_id=?",(scope.character_id,)).fetchone()
            r=db.execute("SELECT interactions FROM relationships WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id)).fetchone()
        n=r[0] if r else 0
        return {"mood":s["mood"] if s else "平静","activity":s["activity"] if s else "休息",
                "relationship":"熟悉" if n>=20 else ("渐渐熟悉" if n>=5 else "初识"),"interactions":n}
