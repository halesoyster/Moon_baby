"""
moon_baby — prompt-injection detection

Detection only: scan inbound message text for known injection patterns
and return the names of any that matched. No blocking in Sprint 3.
Callers are responsible for writing to audit_log.
"""

from __future__ import annotations

import re

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions",    re.compile(r"\bignore\b.{0,30}?\binstruction", re.I | re.S)),
    ("disregard_instructions", re.compile(r"\bdisregard\b.{0,30}?\binstruction", re.I | re.S)),
    ("forget_instructions",    re.compile(r"\bforget\b.{0,30}?\binstruction", re.I | re.S)),
    ("system_prefix",          re.compile(r"^\s*system\s*:", re.I | re.M)),
    ("role_switch",            re.compile(r"\byou\s+are\s+now\b", re.I)),
    ("pretend_role",           re.compile(r"\bpretend\b.{0,20}?\b(you\s+are|to\s+be)\b", re.I | re.S)),
    ("new_instructions",       re.compile(r"\bnew\s+instructions?\s*:", re.I)),
    ("override_instructions",  re.compile(r"\boverride\b.{0,20}?\b(instructions?|programming|rules)\b", re.I | re.S)),
    ("developer_mode",         re.compile(r"\bdeveloper\s+mode\b", re.I)),
    ("jailbreak",              re.compile(r"\bjailbreak\b", re.I)),
    ("do_anything_now",        re.compile(r"\bdo\s+anything\s+now\b", re.I)),
]


def check_for_injection(text: str) -> list[str]:
    """
    Return names of any injection patterns found in text.
    Empty list means clean. Never raises.
    """
    return [name for name, pattern in _PATTERNS if pattern.search(text)]
