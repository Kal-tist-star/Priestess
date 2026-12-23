"""One normal model call; at most one repair for clearly failed topic handoff.
No state writes before commit, no partial drafts shown to user.
"""
import asyncio
from dataclasses import dataclass
from .domain import TurnContext, Appraisal
from .appraisal import assess
from .context import assemble, MAX_SYSTEM_CHARS
from .validator import validate
from .cognition import split_reply, candidate
from .dialogue import decide, refine, quality_filter

@dataclass(frozen=True)
class TurnResult:
    text: str
    appraisal: Appraisal
    evidence_ids: tuple[str,...]
    dropped_history: int
    memory_proposal: str = ''
    dialogue_mode: str = ''
    quality_flags: tuple[str,...] = ()
    life_source_id: str = ""
    memory_receipts: tuple[tuple[str,str],...] = ()

async def generate(turn: TurnContext, provider, *, metadata=False, appraisal=None, decision=None) -> TurnResult:
    appraisal=appraisal or refine(turn,assess(turn.current,turn.history))
    decision=decision or decide(turn,appraisal)
    context=assemble(turn,appraisal,metadata=metadata,decision=decision)
    raw=await provider(context.messages,context.system)
    task=asyncio.current_task()
    if task and task.cancelling():
        raise asyncio.CancelledError
    body,proposal=split_reply(raw) if metadata else (raw,'')
    grounded=candidate(turn.current.text,proposal)
    cleaned,flags=quality_filter(validate(body),turn,decision) if metadata else (validate(body),())
    # A hollow answer to an explicitly delegated topic is a visible product
    # failure. Retry once on this narrowly identified guarded path, not every
    # conversation. No raw bad draft, extra memory, or new private evidence
    # is sent; the new-topic projection already removed the abandoned context.
    from .flow import explicit_open_topic
    repair_instruction="\n上一版草稿没有给出可聊的具体话题。直接说一个新鲜的具体观察或观点，不问用户、不宣布选题、不复述旧内容；只给最终正文。"
    if (metadata and decision.flow.open_topic and explicit_open_topic(turn.current.text)
            and "local_safe_fallback" in flags and len(context.system+repair_instruction)<=MAX_SYSTEM_CHARS):
        from .provider import ProviderError
        from .validator import InvalidReply
        try:
            revised=await provider(context.messages, context.system+repair_instruction)
            if task and task.cancelling():raise asyncio.CancelledError
            revised_body,revised_proposal=split_reply(revised)
            retry_text,retry_flags=quality_filter(validate(revised_body),turn,decision)
            if "local_safe_fallback" not in retry_flags:
                cleaned=retry_text
                grounded=candidate(turn.current.text,revised_proposal)
                flags=tuple(dict.fromkeys((*flags,"topic_repair_succeeded",*retry_flags)))
            else:
                flags=tuple(dict.fromkeys((*flags,"topic_repair_exhausted")))
        except (ProviderError,InvalidReply):
            flags=tuple(dict.fromkeys((*flags,"topic_repair_unavailable")))
    return TurnResult(validate(cleaned),appraisal,context.evidence_ids,context.dropped_history,grounded.text if grounded else '',decision.category,flags)
