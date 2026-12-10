"""Bounded reply appraisal and the role's owner-scoped cross-day concern view."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from .memory_feedback import matches


@dataclass(frozen=True)
class ReplyAffect:
    gentle: bool
    hint: str = ""


def reply_affect(emotion, intent, mood, concerns=()):
    """Use the current turn first. A past concern only softens a relevant turn."""
    if intent == "vent":
        return ReplyAffect(True)
    if intent not in ("chat", "comfort"):
        return ReplyAffect(False)
    distress = emotion.valence < -0.4 and emotion.intensity >= 0.45
    relevant_concern = bool(concerns) and emotion.valence < 0
    if distress or relevant_concern:
        return ReplyAffect(True, "先回应对方刚说的处境。放轻语气，让对方决定要不要继续。")
    if mood == "cold" and emotion.valence <= -0.2:
        return ReplyAffect(True, "这句少调侃，先听清对方的意思。")
    return ReplyAffect(False)


def concern_visible(episode, rules):
    return not any((rule["message_time"] and rule["message_time"] == episode.timestamp)
                   or matches(episode.user_msg, rule) or matches(episode.follow_up_update, rule)
                   for rule in rules)


def pending_concerns(episodic, rules=(), now=None):
    """One ledger serves reminders and replies. Never copy the owner's original text."""
    if episodic is None:
        return []
    now = now or datetime.now()
    visible = []
    for episode in episodic.open_concerns():
        try:
            last_date = datetime.fromisoformat(episode.follow_up_due or episode.timestamp)
        except (ValueError, TypeError):
            continue
        if now - last_date <= timedelta(days=7) and concern_visible(episode, rules):
            visible.append(episode)
    return visible


def care_window(episodic, rules=(), now=None):
    """Let a scheduled owner follow-up take precedence over new background projects."""
    now = now or datetime.now()
    for episode in pending_concerns(episodic, rules, now):
        if episode.follow_up_asked or not episode.follow_up_due:
            continue
        due = datetime.fromisoformat(episode.follow_up_due)
        if now - timedelta(hours=2) <= due <= now + timedelta(minutes=30):
            return True
    return False
