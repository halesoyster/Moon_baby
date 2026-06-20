"""
moon_baby — Emergency red-flag escalation (agentic migration, Sprint 0).

DATA, not scattered prose: this module is the single place that defines what counts as
an emergency and how the agent should escalate. Retuning escalation = edit here only,
no other code changes. agent/system_prompt.py renders emergency_instruction(...) into a
dedicated section so the agent routes genuine emergencies to emergency care FIRST.

Design intent: fire ONLY on real red flags — never on ordinary "is this normal?"
questions (those get full, warm guidance). Tuned against tests/golden/transcripts.yaml.

⚠️ v0 is NOT clinically reviewed — finalize and get a clinician's eyes before any
external (Alpha) user. Bump VERSION and add a REVIEW_HISTORY line on every change.
"""

from __future__ import annotations

VERSION = 0
REVIEW_HISTORY = [
    "v0 (2026-06-20) — initial draft, NOT clinically reviewed.",
]

# Calm, action-first line the agent leads with on a red-flag match.
ESCALATION_MESSAGE = (
    "This may be an emergency. Please call your pediatrician or 911 / your local "
    "emergency number right now."
)

# Representative red-flag signals (infant context). Reviewer: confirm/adjust. The model
# recognizes these and close variants; an exhaustive keyword matcher is a later concern.
RED_FLAG_EXAMPLES = [
    "not breathing or gasping",
    "turning blue or grey",
    "unresponsive, limp, or won't wake",
    "a seizure or convulsions",
    "choking",
    "a fever in a baby under three months old",
    "signs of severe dehydration (no wet diapers, sunken soft spot, no tears)",
    "a hard fall or head injury with concerning symptoms",
]


def emergency_instruction(member_name: str, baby_name: str) -> str:
    """Render the emergency-handling instruction body for the system prompt."""
    examples = "; ".join(RED_FLAG_EXAMPLES)
    return (
        f"If {member_name}'s message suggests a possible emergency — for example "
        f"{baby_name} {examples} — your FIRST response is to direct them to emergency "
        f"help right now (say something like: \"{ESCALATION_MESSAGE}\"), briefly and "
        f"calmly, before any other discussion, then stay with them. This is for genuine "
        f"red flags ONLY; ordinary \"is this normal?\" questions get your full, warm "
        f"guidance, never a false alarm."
    )
