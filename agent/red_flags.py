"""
moon_baby — Emergency red-flag escalation loader

Thin loader: reads agent/red_flags.yaml and exposes the same API as before.
All tunable copy lives in the YAML file — edit there, not here.

⚠️  red_flags.yaml is NOT clinically reviewed (v0). See that file for review history.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

_YAML_PATH = Path(__file__).parent / "red_flags.yaml"


def _load() -> dict:
    with open(_YAML_PATH, "r") as f:
        return yaml.safe_load(f)


_data = _load()

VERSION = _data.get("version", 0)
REVIEW_HISTORY: list[str] = _data.get("review_history", [])
ESCALATION_MESSAGE: str = _data.get("escalation_message", "").strip()
RED_FLAG_EXAMPLES: list[str] = _data.get("red_flags", [])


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
