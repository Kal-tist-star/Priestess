"""Opt-in adapter for the existing ChatManager. Native desktop text only.
Preserves the legacy message database, commit contract and rollback switch.
No QQ, background model calls, automatic memory writes or real actions here.
"""
import asyncio
import copy
import logging
import os
from .domain import CharacterCard, Evidence, Message, Scope, TurnContext
from .orchestrator import generate
from .validator import InvalidReply

log=logging.getLogger(__name__)

def eligible(manager,owner,generation):
    return (os.getenv("PURESIS_CHAT_V2")=="1" and not owner
            and not getattr(manager,"is_game_mode",False)
            and not getattr(generation,"is_call_mode",False))

def _message_id(message,index):
    md=getattr(message,"metadata",None) or {}
    timestamp=getattr(message,"timestamp",None)
    return str(md.get("submission_id") or f"{timestamp.isoformat() if timestamp else 'unknown'}:{index}")

def _source_text(message):
    formatted=message.to_api_format()
    return str(formatted.get("content",""))

def _legacy_evidence(manager,persona,owner,query,rules):
    """Only explicit owner rows with usable user statements. No legacy NULL or shared world rows."""
    from ...services.memory_retriever import HybridMemoryRetriever
    from ...services.memory_feedback import matches
    rows=HybridMemoryRetriever(use_semantic=os.getenv("PURESIS_V2_SEMANTIC")=="1").retrieve(
        query,persona.name,manager.storage,owner_id=owner,limit=5)
    evidence=[]
    for row in rows:
        text=str(row.get("user_msg") or "").strip()
        if (row.get("owner_id")!=owner or row.get("proactive_use")!="yes" or
            row.get("sensitivity")!=0 or row.get("kind")!="utterance" or not text or
            "?" in text or "？" in text or not row.get("id")):
            continue
        if any(row["id"] in rule.get("memory_ids",[]) or matches(text,rule) for rule in rules):
            continue
        evidence.append(Evidence(str(row["id"]),persona.name,owner,text,
           ("legacy-memory:"+str(row["id"]),),status="confirmed",timestamp=str(row.get("timestamp",""))))
    return tuple(evidence)

def _default_card(persona):
    # Older persona schema is keyed by name. Stable UUID mapping belongs to later migration.
    return CharacterCard(persona.name,persona.name,str(getattr(persona,"description",""))[:400],
                         str(getattr(persona,"system_prompt",""))[:200],
                         tuple(str(x) for x in (getattr(persona,"tags",[]) or [])[:6]))

async def run(manager,persona,last_user,rules,generation=None):
    """Called inside original @bound_reply context, after legacy forget handling."""
    from ..reply_scope import check_reply_cancelled
    from ..reply_generation import ReplySaveError
    from ...models.chat_message import ChatMessage, is_silent_reply
    from ...services.memory_feedback import clean_history
    session=manager.current_session
    # This bridge intentionally rejects non-owner / external channels.
    if manager._current_contact_scope(persona.name) or manager.is_game_mode:
        raise ValueError("not an eligible desktop v2 session")
    scope=Scope(persona.name,"owner:"+persona.name,str(session.id))
    session_messages=list(session.messages)
    if not session_messages or not any(x is last_user for x in session_messages):return None
    index=next(i for i,x in enumerate(session_messages) if x is last_user)
    turn_id=_message_id(last_user,index)
    # Same event is handled at most once in this manager. Legacy storage owns the actual commit.
    if not hasattr(manager,"_v2_turn_locks"):manager._v2_turn_locks={}
    key=(scope.character_id,scope.contact_id,scope.conversation_id)
    lock=manager._v2_turn_locks.setdefault(key,asyncio.Lock())
    async with lock:
        check_reply_cancelled()
        # Reject resubmission of an already completed turn and stale input after waiting.
        live=list(session.messages)
        if any((getattr(m,"metadata",None) or {}).get("v2_turn_id")==turn_id for m in live):return None
        latest=next((m for m in reversed(live) if m.role=="user"),None)
        if latest is not last_user:return None
        # Honor old revision/forget filters including historical summaries. V2 does not use potentially stale summaries.
        filtered=clean_history(session_messages[:index],rules,last_user,session.id) if rules else session_messages[:index]
        messages=[]
        for i,m in enumerate(filtered):
            meta=getattr(m,"metadata",None) or {}
            if (m.role not in ("user","assistant") or is_silent_reply(m) or
                meta.get("is_error") or meta.get("reply_status")=="partial"):
                continue
            messages.append(Message(m.role,_source_text(m),_message_id(m,i)))
        current=Message("user",_source_text(last_user),turn_id)
        card=_default_card(persona)
        try:
            memories=_legacy_evidence(manager,persona,scope.contact_id,last_user.content,rules)
        except Exception as exc:
            log.warning("v2 legacy retrieval failed: %s",type(exc).__name__)
            memories=()
        # Read a minimal independent role state when available; no update before commit.
        mood="平静";relationship="初识"
        try:
            mood=str(manager._get_mood_engine(persona.name).mood)
            relationship=str(manager._get_relationship(persona.name,None).get_stage())
        except Exception as exc: log.warning("v2 role state unavailable: %s",type(exc).__name__)
        turn=TurnContext(scope,turn_id,card,current,tuple(messages),memories,relationship,mood)
        async def provider(history,system):
            p=copy.copy(persona)
            p.system_prompt=system
            if getattr(manager,"_is_local",False):p.local_system_prompt=system
            p.max_tokens=max(128,min(int(getattr(persona,"max_tokens",1200) or 1200),1200))
            trimmed=manager._fit_context(list(history),system,p)
            if not trimmed or trimmed[-1].get("content")!=current.text or trimmed[-1].get("role")!="user":
                raise InvalidReply("最新消息不能完整装入模型上下文")
            # One request, no side-effect tools. Final validated text is delivered through the existing
            # ReplyGeneration.finish path; streaming preview of unvalidated text is deliberately off.
            return await manager.api_client.chat(messages=trimmed,persona=p,is_game_mode=False)
        try:
            result=await generate(turn,provider)
            check_reply_cancelled()
            # Late user input superseded the old generation; do not commit a stale reply.
            if next((m for m in reversed(session.messages) if m.role=="user"),None) is not last_user:
                return None
            if str(manager.current_session.id)!=scope.conversation_id:
                # @bound_reply normally returns the original scoped session even after UI switch.
                raise ReplySaveError("v2 reply scope changed before commit")
            message=ChatMessage(role="assistant",content=result.text,metadata={
                "persona":persona.name,"is_game_mode":False,"v2":True,"v2_turn_id":turn_id,
                "user_emotion":result.appraisal.mood,"gentle_reply":result.appraisal.mode in ("listen","comfort","support"),
                "pet_emotion": {"concerned":"sad","celebrate":"happy"}.get(result.appraisal.pet),
                "v2_evidence_ids":list(result.evidence_ids),
                "reply_evidence":{"memory_ids":[int(x) for x in result.evidence_ids if x.isdigit()]},
                "v2_appraisal_confidence":result.appraisal.confidence,
                "v2_history_dropped":result.dropped_history})
            manager._commit_reply(message)
        except asyncio.CancelledError:
            raise
        except ReplySaveError:
            raise
        except Exception as exc:
            log.warning("v2 reply failed: %s",type(exc).__name__)
            # Never write errors or partial text as shared history, memory or relationship.
            return ChatMessage(role="assistant",content="这次没能回复成功。检查模型连接后可以重试。",
                               metadata={"is_error":True,"v2":True})
        # No legacy fan-out (multiple model calls) on the pilot route. Memory mutations are held until
        # the shadow migration / confirmation workflow is integrated and audited.
        try:manager._maybe_update_session_title()
        except Exception:log.warning("v2 session title update failed")
        return message
