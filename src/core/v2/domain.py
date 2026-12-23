"""Value objects carried through a single, immutable turn."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

@dataclass(frozen=True)
class Scope:
    character_id: str
    contact_id: str
    conversation_id: str
    def __post_init__(self):
        if not all(isinstance(x, str) and x.strip() for x in
                   (self.character_id, self.contact_id, self.conversation_id)):
            raise ValueError("v2 requires an explicit character, contact and conversation")

@dataclass(frozen=True)
class CharacterCard:
    character_id: str
    name: str
    identity: str = ""
    tone: str = ""
    traits: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()
    boundaries: tuple[str, ...] = ()
    warmth: int = 60
    teasing: int = 20
    initiative: int = 20
    avatar_path: str = ""
    speech_profile: str = "general"
    def __post_init__(self):
        if not self.character_id.strip() or not self.name.strip():
            raise ValueError("missing character identity")
        if len(self.name) > 80:
            raise ValueError("character name too long")
        from .speech_profiles import PROFILES
        if not isinstance(self.speech_profile, str) or self.speech_profile not in PROFILES:
            raise ValueError("unknown speech profile")
        for v in (self.warmth, self.teasing, self.initiative):
            if type(v) is not int or not 0 <= v <= 100:
                raise ValueError("personality sliders must be integers in [0,100]")

@dataclass(frozen=True)
class Message:
    role: Literal["user","assistant"]
    text: str
    source_id: str
    status: str = "complete"
    created_at: str = ""
    def __post_init__(self):
        if self.role not in ("user","assistant") or not self.source_id:
            raise ValueError("invalid message")

@dataclass(frozen=True)
class Evidence:
    id: str
    character_id: str
    contact_id: str
    text: str
    source_ids: tuple[str, ...]
    status: str = "unverified"
    sensitive: bool = False
    kind: str = "fact"
    timestamp: str = ""
    # Facts must be grounded in user speech. Virtual-life memories are labelled separately.
    origin: str = "user"
    event_date: str = ""
    event_state: str = ""
    valid_until: str = ""
    last_recalled_at: str = ""
    recall_count: int = 0
    facet: str = ""

@dataclass(frozen=True)
class Appraisal:
    mood: str
    confidence: str
    intent: str
    mode: str
    evidence_ids: tuple[str, ...] = ()
    reason: str = ""
    pet: str = "idle"

@dataclass(frozen=True)
class TurnContext:
    scope: Scope
    turn_id: str
    card: CharacterCard
    current: Message
    history: tuple[Message, ...] = ()
    memories: tuple[Evidence, ...] = ()
    relationship: str = "初识"
    simulated_mood: str = "平静"
    timestamp: str = field(default_factory=lambda: datetime.now().astimezone().isoformat())
    dialogue_preferences: tuple[Evidence, ...] = ()
    role_interests: tuple[str, ...] = ()
    role_reflections: tuple[dict, ...] = ()
    role_canon: tuple[tuple[str,str], ...] = ()
    def __post_init__(self):
        if self.card.character_id != self.scope.character_id or self.current.role != "user":
            raise ValueError("role/scope mismatch")
        if not self.turn_id:
            raise ValueError("missing turn id")
