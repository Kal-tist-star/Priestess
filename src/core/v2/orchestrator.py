"""One model call, explicit commit boundary, no state writes before commit."""
import asyncio
from dataclasses import dataclass
from .domain import TurnContext, Appraisal
from .appraisal import assess
from .context import assemble
from .validator import validate

@dataclass(frozen=True)
class TurnResult:
    text: str
    appraisal: Appraisal
    evidence_ids: tuple[str,...]
    dropped_history: int

async def generate(turn: TurnContext, provider) -> TurnResult:
    appraisal=assess(turn.current,turn.history)
    context=assemble(turn,appraisal)
    raw=await provider(context.messages,context.system)
    task=asyncio.current_task()
    if task and task.cancelling():
        raise asyncio.CancelledError
    return TurnResult(validate(raw),appraisal,context.evidence_ids,context.dropped_history)
