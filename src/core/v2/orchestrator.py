"""One model call, explicit commit boundary, no state writes before commit."""
import asyncio
from dataclasses import dataclass
from .domain import TurnContext, Appraisal
from .appraisal import assess
from .context import assemble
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
    return TurnResult(validate(cleaned),appraisal,context.evidence_ids,context.dropped_history,grounded.text if grounded else '',decision.category,flags)
