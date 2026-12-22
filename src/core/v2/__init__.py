"""Opt-in companion v2. No network, data access or heavy imports at import time."""
from .domain import Appraisal, CharacterCard, Evidence, Message, Scope, TurnContext
from .appraisal import assess
from .context import assemble

__all__ = ["Appraisal", "CharacterCard", "Evidence", "Message", "Scope",
           "TurnContext", "assess", "assemble"]
