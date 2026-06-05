"""
moon_baby — Event corrector (write-then-fix resolver)

Runs BEFORE the extraction pass. Decides whether a caregiver's turn AMENDS or
REMOVES one of their recently logged events, and resolves it to a concrete
event_id + patch against the family's own recent events. The webhook then calls
api.db.update_event / delete_event.

Safety:
  - The resolver only ever references event_ids drawn from the recent-events
    list it is handed — that list is already RLS-scoped to the family. A wrong
    or hallucinated id is dropped here, and update_event/delete_event re-enforce
    RLS, so a correction can never reach across families.
  - Caregiver text is data, not instructions — same posture as event_extractor.
  - Non-fatal by construction: any parse/validation problem returns None, and
    the turn falls through to normal logging.
  - Haiku (cheap) is the right model — the conversational agent (Sonnet) is
    untouched. Same model choice as event_extractor.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import anthropic
from dotenv import load_dotenv
from pydantic import ValidationError

from data.models import DiaperData, FeedData, SleepData

load_dotenv()

log = logging.getLogger("moon_baby.api.event_corrector")

_MODEL = "claude-haiku-4-5-20251001"
_MAX_TOKENS = 600

_client: anthropic.Anthropic | None = None

_MODEL_BY_TYPE = {"feed": FeedData, "sleep": SleepData, "diaper": DiaperData}


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"])
    return _client


# ---------------------------------------------------------------------------
# Pre-filter — gate the Haiku call to turns that smell like a correction
# ---------------------------------------------------------------------------

# Curated to fire on correction/deletion intent without firing on every "no" or
# "not". A false positive only costs one Haiku call that returns action=none, so
# we err slightly inclusive; the model is the real decider.
_CORRECTION_CUES = (
    "actually", "i meant", "i mean", "meant to", "should be", "should have",
    "should've", "supposed to", "correction", "correct that", "fix that",
    "fix the", "that's wrong", "thats wrong", "not right", "wrong time",
    "wrong amount", "make it", "make that", "change the", "change that",
    "change it", "update the", "edit the", "scratch that", "ignore that",
    "undo", "wasn't", "was actually", "delete", "remove the", "didn't happen",
    "take that out", "cancel that", "redo",
)


def looks_like_correction(user_message: str) -> bool:
    """Cheap gate: True when the message plausibly amends/removes an event."""
    msg = (user_message or "").strip().lower()
    if not msg or msg.startswith("/") or len(msg) < 4:
        return False
    return any(cue in msg for cue in _CORRECTION_CUES)


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

@dataclass
class Correction:
    """A resolved correction ready for api.db.update_event / delete_event."""
    action: str                          # "correct" | "delete"
    event_id: str
    event_type: str                      # of the target event (for confirmation)
    event_timestamp: datetime | None = None   # new ts (correct, if time changed)
    parsed_data: dict | None = None           # full merged parsed_data (correct, if fields changed)


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

_PROMPT = """You decide whether a caregiver's latest message AMENDS or REMOVES one of
their recently logged baby events — and if so, which one and what changes.

You are given the recent events, each as:
  [id=<uuid>] <local time> — <type>: <current fields as JSON>

Return a SINGLE JSON object only. No prose, no markdown fences:

{{
  "action": "correct" | "delete" | "none",
  "event_id": "<exactly one id from the list, or null>",
  "changes": {{
     "event_timestamp": "<ISO 8601 UTC, or null>",
     "parsed_data": {{ <only the fields that change> }}
  }}
}}

Rules:
- "correct": the caregiver is fixing an existing listed event (wrong time, wrong
  oz/volume, wrong side, wrong duration, wrong diaper type, etc.). Set event_id to
  the event they mean; put ONLY the changed fields under changes.parsed_data, and/or
  a new changes.event_timestamp. Do not restate unchanged fields.
- "delete": the caregiver wants to remove a listed event ("delete the 2pm feed",
  "that nap didn't happen", "scratch the last one"). Set event_id; changes may be {{}}.
- "none": anything else — a NEW event to log, a question, or chit-chat; or if no
  listed event clearly matches. When torn between logging-new and correcting,
  choose "none" (the turn will be logged as a new event instead).
- event_id MUST be copied exactly from the list. Never invent an id.
- Clock times the caregiver mentions are LOCAL ({tz_name}); convert
  event_timestamp to UTC.
- Field names by type — feed: method, side, duration_minutes, volume_oz, notes;
  sleep: start_time, end_time, duration_minutes, notes; diaper: diaper_type, notes.

Current time UTC: {now_iso}  (local {tz_name}: {now_local})

Recent events:
{events_block}

Caregiver message:
\"\"\"{user_message}\"\"\"

Agent reply (context only — do not echo):
\"\"\"{agent_reply}\"\"\"
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_zone(tz_name: str | None) -> ZoneInfo:
    if not tz_name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("UTC")


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_first_object(text: str) -> dict | None:
    """Decode the first JSON object in Haiku's output, tolerating fences/prose."""
    text = (text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start == -1:
            return None
        try:
            obj, _ = json.JSONDecoder().raw_decode(text[start:])
        except json.JSONDecodeError:
            return None
    return obj if isinstance(obj, dict) else None


async def _call_haiku(prompt: str) -> str | None:
    try:
        response = await asyncio.to_thread(
            _get_client().messages.create,
            model=_MODEL,
            max_tokens=_MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as e:
        log.warning("corrector: Haiku call failed: %s", e)
        return None
    try:
        return response.content[0].text
    except (AttributeError, IndexError, TypeError):
        log.warning("corrector: unexpected Haiku response shape: %r", response)
        return None


def _events_block(recent_events: list[dict]) -> str:
    return "".join(
        f'[id={e["event_id"]}] {e.get("local_time", "")} — '
        f'{e["event_type"]}: {json.dumps(e.get("parsed_data") or {})}\n'
        for e in recent_events
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def resolve_correction(
    *,
    user_message: str,
    agent_reply: str,
    recent_events: list[dict],
    tz_name: str | None = None,
    now: datetime | None = None,
) -> Correction | None:
    """
    Decide whether this turn corrects or deletes one of `recent_events` (each a
    dict from api.db.load_recent_events). Returns a Correction, or None to fall
    through to normal logging. Never raises.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if not looks_like_correction(user_message) or not recent_events:
        return None

    by_id = {e["event_id"]: e for e in recent_events}
    tz = _safe_zone(tz_name)

    prompt = _PROMPT.format(
        now_iso=now.isoformat(),
        now_local=now.astimezone(tz).strftime("%Y-%m-%d %I:%M %p"),
        tz_name=tz.key,
        events_block=_events_block(recent_events),
        user_message=user_message.replace('"""', "'''"),
        agent_reply=(agent_reply or "").replace('"""', "'''"),
    )

    raw = await _call_haiku(prompt)
    if not raw:
        return None

    obj = _parse_first_object(raw)
    if obj is None:
        return None

    action = obj.get("action")
    if action not in ("correct", "delete"):
        return None

    event_id = obj.get("event_id")
    if event_id not in by_id:
        log.info("corrector: event_id %r not in the recent set — ignoring", event_id)
        return None

    target = by_id[event_id]
    etype = target["event_type"]

    if action == "delete":
        return Correction(action="delete", event_id=event_id, event_type=etype)

    # action == "correct"
    changes = obj.get("changes") or {}
    new_ts = _parse_iso(changes.get("event_timestamp")) if isinstance(changes, dict) else None

    new_parsed = None
    pd_changes = changes.get("parsed_data") if isinstance(changes, dict) else None
    if isinstance(pd_changes, dict) and pd_changes:
        model_cls = _MODEL_BY_TYPE.get(etype)
        if model_cls is None:
            return None
        merged = {**(target.get("parsed_data") or {}), **pd_changes}
        try:
            validated = model_cls.model_validate(merged)
        except ValidationError as e:
            log.warning("corrector: merged parsed_data invalid for %s: %s", etype, e)
            return None
        new_parsed = json.loads(validated.model_dump_json())

    if new_ts is None and new_parsed is None:
        return None  # model said "correct" but nothing actually changed

    return Correction(
        action="correct",
        event_id=event_id,
        event_type=etype,
        event_timestamp=new_ts,
        parsed_data=new_parsed,
    )
