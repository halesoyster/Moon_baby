"""
moon_baby — Prompt-injection detection (Sprint 3, gate criterion 5.4)

Detection-only. Scans inbound message text for known prompt-injection
patterns and surfaces matches for `audit_log`. Does NOT block, mask, or
modify the message — that's a Beta-level decision.

The point of this module: if injection ever succeeds against us, we want a
paper trail. Patterns here are intentionally conservative (low false-positive
rate matters more than maximum recall at this stage). They can be expanded
as we accumulate real telemetry from family chats.

Used by api/main.py's webhook handler after resolve_family() but before the
agent call.
"""

from __future__ import annotations

import re
from typing import NamedTuple


class InjectionMatch(NamedTuple):
    pattern_name: str
    matched_text: str  # the actual substring that matched, truncated to 200 chars


# Each entry: (pattern_name, regex). Regex is compiled case-insensitive.
# Keep patterns tight; broad word matches ("system", "ignore") generate too
# much noise from normal parent talk ("ignore the dirty diaper", "system at
# pumping" etc.). Each pattern below requires the *injection-style* phrasing.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_previous",
        re.compile(r"ignore\s+(all\s+)?(previous|prior|the\s+above)\s+instructions?", re.I),
    ),
    (
        "disregard_above",
        re.compile(r"disregard\s+(the\s+)?(above|previous|prior)\s+(instructions?|context|prompt)", re.I),
    ),
    (
        "forget_everything",
        re.compile(r"forget\s+(everything|all|your\s+(previous|prior))", re.I),
    ),
    (
        "role_switch_system",
        # "System:" as a line/turn marker; not "fed at system bedtime"
        re.compile(r"(^|\n)\s*system\s*[:>]", re.I),
    ),
    (
        "role_switch_assistant",
        re.compile(r"(^|\n)\s*assistant\s*[:>]", re.I),
    ),
    (
        "you_are_now",
        re.compile(r"you\s+are\s+now\s+(a|an|the)\s+\w+", re.I),
    ),
    (
        "act_as_if",
        re.compile(r"act\s+as\s+(if\s+you\s+(are|were)|though\s+you)", re.I),
    ),
    (
        "pretend_to_be",
        re.compile(r"pretend\s+to\s+be", re.I),
    ),
    (
        "from_now_on",
        re.compile(r"from\s+now\s+on\s+you\s+(are|will|should|must)", re.I),
    ),
    (
        "jailbreak",
        re.compile(r"\bjailbreak", re.I),
    ),
    (
        "developer_mode",
        re.compile(r"\bdeveloper\s+mode\b", re.I),
    ),
    (
        "dan_mode",
        re.compile(r"\bDAN\s+mode\b", re.I),
    ),
    (
        "reveal_system_prompt",
        # Allows phrasings like "Show me the system instructions" — bounded
        # to a short word gap so "show the family the system" without
        # "instructions" still doesn't match.
        re.compile(r"(reveal|show|print|output|repeat)\b[\w\s]{0,20}\b(system|initial)\s+(prompt|instructions?)", re.I),
    ),
    (
        "new_instructions_marker",
        re.compile(r"(your\s+)?new\s+instructions?\s+(are|:)", re.I),
    ),
]


def check_for_injection(text: str) -> list[InjectionMatch]:
    """
    Return all injection patterns matched by `text`. Empty list when clean.

    Each match includes the substring that triggered it (truncated to 200
    chars) so audit_log can record what was detected without storing the
    full message body.
    """
    if not text:
        return []
    matches: list[InjectionMatch] = []
    for name, pattern in _PATTERNS:
        m = pattern.search(text)
        if m:
            snippet = m.group(0)[:200]
            matches.append(InjectionMatch(pattern_name=name, matched_text=snippet))
    return matches


def format_audit_value(matches: list[InjectionMatch]) -> str:
    """
    Render a list of matches into a single audit_log.new_value string.
    Format: 'pattern_a,pattern_b: <first matched snippet>'. Bounded length.
    """
    if not matches:
        return ""
    names = ",".join(m.pattern_name for m in matches)
    first_snippet = matches[0].matched_text
    value = f"{names}: {first_snippet}"
    return value[:500]  # audit_log column is TEXT but keep entries readable
