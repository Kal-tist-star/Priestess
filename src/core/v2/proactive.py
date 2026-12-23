"""Local opt-in scheduling. No external dispatch, model calls, or implicit consent."""
from datetime import datetime, timedelta
from dataclasses import dataclass
import uuid
from .store import now
from .event_followups import KIND, valid_claim

@dataclass(frozen=True)
class Policy:
    enabled: bool = False
    quiet_start: int = 23
    quiet_end: int = 8
    maximum_daily: int = 2
    cooldown_minutes: int = 180
    def __post_init__(self):
        if not 0<=self.quiet_start<=23 or not 0<=self.quiet_end<=23 or not 0<=self.maximum_daily<=10 or self.cooldown_minutes<15:
            raise ValueError("invalid proactive policy")

def _aware(dt):
    if not isinstance(dt,datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
    return dt

def _quiet(hour,p):
    if p.quiet_start==p.quiet_end:return False
    return (p.quiet_start<=hour<p.quiet_end if p.quiet_start<p.quiet_end
            else hour>=p.quiet_start or hour<p.quiet_end)

class Scheduler:
    def __init__(self,store):self.store=store
    def schedule(self,scope,kind,topic,source_id,due_at,expires_at,*,explicit=False):
        due,expiry=map(_aware,(due_at,expires_at))
        if expiry<=due or not topic.strip() or not source_id or kind not in ("appointment","followup","greeting","virtual_share",KIND):
            raise ValueError("invalid event")
        if kind==KIND and explicit:raise ValueError("memory followup is ordinary")
        if kind=="appointment" and not explicit:
            raise ValueError("appointment requires explicit instruction")
        id=str(uuid.uuid4())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO proactive_events(id,character_id,contact_id,conversation_id,kind,topic,source_id,due_at,expires_at,state,explicit,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (id,scope.character_id,scope.contact_id,scope.conversation_id,kind,topic[:500],source_id,
                        due.isoformat(),expiry.isoformat(),"pending",int(explicit),now()))
            row=db.execute("SELECT id FROM proactive_events WHERE character_id=? AND contact_id=? AND kind=? AND source_id=?",
                           (scope.character_id,scope.contact_id,kind,source_id)).fetchone()
        return row[0]
    def claim(self,scope,policy,at,*,user_typing=False):
        at=_aware(at)
        # Use Python comparisons for explicit offsets, not ISO string ordering across DST.
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows=db.execute("SELECT * FROM proactive_events WHERE character_id=? AND contact_id=? AND state IN ('pending','queued')",
                            (scope.character_id,scope.contact_id)).fetchall()
            # The settings describe a daily app-wide limit, not one quota for
            # each role. Restrict recent delivered lookups to a conservative
            # timezone-safe date window instead of scanning all history.
            floor=(at.date()-timedelta(days=max(2,policy.cooldown_minutes//1440+2))).isoformat()
            delivered=db.execute("SELECT updated_at FROM proactive_events WHERE state='delivered' AND explicit=0 AND updated_at>=?",(floor,)).fetchall()
            ordinary_queued=db.execute("SELECT 1 FROM proactive_events WHERE state='queued' AND explicit=0 LIMIT 1").fetchone() is not None
            # Local day and cooldown: do not generate repeatedly or while user is typing.
            ordinary_today=sum(datetime.fromisoformat(r["updated_at"]).astimezone(at.tzinfo).date()==at.date() for r in delivered)
            cooled=not any(at-datetime.fromisoformat(r["updated_at"])<timedelta(minutes=policy.cooldown_minutes) for r in delivered)
            queued=any(r["state"]=="queued" for r in rows)
            candidates=[]
            for r in rows:
                if r["state"]!="pending" or r["conversation_id"]!=scope.conversation_id:continue
                if at>=datetime.fromisoformat(r["expires_at"]):
                    db.execute("UPDATE proactive_events SET state='expired',updated_at=? WHERE id=?",(at.isoformat(),r["id"]));continue
                if r["kind"]=="virtual_share":
                    from .role_life import valid_share
                    if valid_share(db,scope,r) is None:
                        db.execute("UPDATE proactive_events SET state='cancelled',topic='',updated_at=? WHERE id=?",(at.isoformat(),r["id"]));continue
                if r["kind"]==KIND and not valid_claim(db,scope,r,at):
                    db.execute("UPDATE proactive_events SET state='cancelled',topic='',updated_at=? WHERE id=?",(at.isoformat(),r["id"]));continue
                if at<datetime.fromisoformat(r["due_at"]) or (user_typing and not r["explicit"]) or queued:continue
                if not r["explicit"] and (not policy.enabled or _quiet(at.hour,policy) or not cooled or ordinary_queued or ordinary_today>=policy.maximum_daily):
                    continue
                candidates.append(r)
            if not candidates:return None
            r=sorted(candidates,key=lambda x:(not x["explicit"], x["kind"]!=KIND, x["kind"]=="greeting",datetime.fromisoformat(x["due_at"]),x["id"]))[0]
            # In multi-conversation tick order, an eligible memory followup
            # outranks a generic greeting in another conversation.
            if r["kind"]=="greeting" and any(x["kind"]==KIND and x["state"]=="pending"
                and datetime.fromisoformat(x["due_at"])<=at<datetime.fromisoformat(x["expires_at"])
                and valid_claim(db,scope,x,at) for x in rows):return None
            db.execute("UPDATE proactive_events SET state='queued',updated_at=? WHERE id=?",(at.isoformat(),r["id"]))
            result=dict(r);result["state"]="queued";return result
    def settle(self,scope,id,state,at):
        if state not in ("delivered","unknown","cancelled"):raise ValueError("invalid settlement")
        at=_aware(at)
        with self.store.connect() as db:
            if state=="cancelled":
                allowed="('pending','queued')"
            else:
                allowed="('queued')"
            cur=db.execute("UPDATE proactive_events SET state=?,updated_at=? WHERE id=? AND character_id=? AND contact_id=? AND conversation_id=? AND state IN "+allowed,
                           (state,at.isoformat(),id,scope.character_id,scope.contact_id,scope.conversation_id))
            return cur.rowcount==1
    def cancel_followups(self,scope):
        """Respect a user's topic boundary, without cancelling explicit reminders."""
        with self.store.connect() as db:
            return db.execute("UPDATE proactive_events SET state='cancelled',topic='',updated_at=? WHERE character_id=? AND contact_id=? AND conversation_id=? AND kind='followup' AND explicit=0 AND state IN ('pending','queued')",
                               (now(),scope.character_id,scope.contact_id,scope.conversation_id)).rowcount
    def recover(self,scope):
        # Crash during dispatch is unknown, not automatic repetition.
        with self.store.connect() as db:
            return db.execute("UPDATE proactive_events SET state='unknown',updated_at=? WHERE character_id=? AND contact_id=? AND conversation_id=? AND state='queued'",
                              (now(),scope.character_id,scope.contact_id,scope.conversation_id)).rowcount
