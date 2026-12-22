"""One model call, explicit commit boundary, no state writes before commit."""
import asyncio
from dataclasses import dataclass
from .domain import TurnContext, Appraisal
from .appraisal import assess
from .context import assemble
from .validator import validate
from .cognition import split_reply, candidate

@dataclass(frozen=True)
class TurnResult:
    text: str
    appraisal: Appraisal
    evidence_ids: tuple[str,...]
    dropped_history: int
    memory_proposal: str = ''

async def generate(turn: TurnContext, provider, *, metadata=False, appraisal=None) -> TurnResult:
    appraisal=appraisal or assess(turn.current,turn.history)
    context=assemble(turn,appraisal,metadata=metadata)
    raw=await provider(context.messages,context.system)
    task=asyncio.current_task()
    if task and task.cancelling():
        raise asyncio.CancelledError
    body,proposal=split_reply(raw) if metadata else (raw,'')
    grounded=candidate(turn.current.text,proposal)
    return TurnResult(validate(body),appraisal,context.evidence_ids,context.dropped_history,grounded.text if grounded else '')
