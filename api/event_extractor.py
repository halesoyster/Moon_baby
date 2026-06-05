"""
moon_baby — Event extractor

Second-pass structured extraction. Runs after the conversational agent (Sonnet)
replies. Takes the caregiver's original message + the agent's reply, asks a
Haiku call to produce a strict JSON payload describing the logged event, then
validates that payload against the relevant Pydantic model in data.models.

Architectural notes:
  - The agent (api.agent) is untouched. The system prompt is untouched.
  - The agent still returns plain text. This module is the parsing step the
    architecture has always called for but never had.
  - Failures here are non-fatal: log a warning and return None. The caregiver
    never sees an extraction error — only the structured row goes missing.
  - Haiku is the right model for this task (per memory note
    `prefer_lightweight_models`). Sonnet stays on the conversational path.
  - We do NOT extract 'supplement' events here. There is no Pydantic model
    for that shape (see data.models.ParsedEventData), and CLAUDE.md rule:
    no events written without a valid Pydantic parse. Supplements continue
    to be logged via the vitamin_d/vitamin_k detector flow.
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

log = logging.getLogger("moon_baby.api.event_extractor")

_MODEL = "claude-haiku-4-5-20251001"
# A single voice memo can describe a dozen-plus events (full-day catch-ups,
# rough-night logs). max_tokens is a ceiling, not a fixed cost — Haiku only
# emits what it needs — so size it for the worst case to avoid truncating the
# JSON array mid-object (which drops every event in that message).
_MAX_TOKENS = 2000

# Lazily constructed so unit tests can import this module without CLAUDE_API_KEY.
_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"])
    return _client


# ---------------------------------------------------------------------------
# Pre-filter — skip Haiku entirely when the turn is clearly not an event log
# ---------------------------------------------------------------------------

_EVENT_KEYWORDS = (
    # feeds
    "feed", "fed", "nurs", "bottle", "oz", "ounce", "breast", "latch",
    "formula", "ate", "eating", "ml ", " ml",
    # sleep
    "sleep", "slept", "asleep", "nap", "down for", "woke", "woken",
    "awake", "drowsy", "settled",
    # diapers
    "diaper", "nappy", "nappies", "wet", "dirty", "poop", "poo ",
    "poop'", "pee", "soiled", "blowout",
)


def _likely_event(user_message: str, agent_reply: str) -> bool:
    """
    Cheap pre-filter to decide whether to invoke Haiku. Returns False for
    obvious non-events (commands, single-word replies, conversational turns
    that contain no event-shaped vocabulary).

    Conservative: when in doubt, return True and let Haiku decide via the
    explicit `{"event_type": null}` escape hatch in the extraction prompt.
    """
    msg = (user_message or "").strip()
    if not msg or msg.startswith("/"):
        return False
    if len(msg) < 4:
        return False

    combined = f"{msg}\n{agent_reply or ''}".lower()
    return any(kw in combined for kw in _EVENT_KEYWORDS)


# Public alias — callers outside this module (e.g. the webhook's
# verify-then-confirm path) use this to decide whether a turn that produced
# zero saved events probably *should* have logged something.
def looks_like_event(user_message: str, agent_reply: str) -> bool:
    return _likely_event(user_message, agent_reply)


# ---------------------------------------------------------------------------
# Extraction prompt
# ---------------------------------------------------------------------------

_EXTRACTION_PROMPT_TEMPLATE = """You extract structured baby-event data from a caregiver's message.

Return a JSON ARRAY ONLY. No prose, no markdown fences. The array holds one
object per logged event — a single message often contains MULTIPLE events
(e.g. a feed and a nap, or several feeds across a day), so return one element
for each. If the message describes no loggable feed, sleep, or diaper event,
return an empty array:
[]

Each element of the array is one of these shapes:

FEED:
{{
  "event_type": "feed",
  "event_timestamp": "<ISO 8601 UTC>",
  "parsed_data": {{
    "method": "breast" | "bottle" | "solid",
    "side": "left" | "right" | "both" | null,
    "duration_minutes": <int or null>,
    "volume_oz": <number or null>,
    "notes": "<short string or null>"
  }}
}}

SLEEP:
{{
  "event_type": "sleep",
  "event_timestamp": "<ISO 8601 UTC>",
  "parsed_data": {{
    "start_time": "<ISO 8601 UTC or null>",
    "end_time": "<ISO 8601 UTC or null>",
    "duration_minutes": <int or null>,
    "notes": "<short string or null>"
  }}
}}

DIAPER:
{{
  "event_type": "diaper",
  "event_timestamp": "<ISO 8601 UTC>",
  "parsed_data": {{
    "diaper_type": "wet" | "dirty" | "both",
    "notes": "<short string or null>"
  }}
}}

Rules:
- Return one array element per distinct event. Never merge two feeds, or a
  feed and a sleep, into a single element.
- event_timestamp is when the event happened, not when it was logged, and must
  be ISO 8601 in UTC (suffix Z or +00:00).
- TIMEZONE — IMPORTANT: the caregiver speaks in their LOCAL time, {tz_name}.
  Every clock time they mention ("8pm", "12:30", "at 2", "this morning") is in
  that local zone, NOT UTC. Convert each event_timestamp to UTC before returning:
    - "just now" / present tense ("she's nursing now") → the current time below.
    - "an hour ago", "20 min ago" → current time minus that amount.
    - "at 8pm", "12:30" → that wall-clock time in {tz_name} (today), expressed
      in UTC. If that local time would be in the future relative to now, it
      means the same time YESTERDAY (local).
- If the caregiver only asked a question or made a comment with no event,
  return []. Examples: "what was the last feed?", "she seems fussy",
  "thanks", "good morning".
- If the message is only a clarifying question back (e.g., "left or right?"),
  return [] — wait for the next turn.
- Do NOT extract supplement / vitamin events; omit them from the array
  (they are logged through a separate flow).

Examples:
- "she nursed left 15 min at 2pm" → one feed element
- "fed at 7:50 both sides, then down for bed at 9:15" → a feed element AND a sleep element
- "thanks Luna" → []

Current time:
  - Local ({tz_name}): {now_local}
  - UTC: {now_iso}
Baby name: {baby_name}

Caregiver message:
\"\"\"{user_message}\"\"\"

Agent reply (for context only — do not echo):
\"\"\"{agent_reply}\"\"\"
"""


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

@dataclass
class ExtractedEvent:
    """Validated event ready to write to the events table."""
    event_type: str               # 'feed' | 'sleep' | 'diaper'
    event_timestamp: datetime     # UTC
    parsed_data: dict             # JSON-serialisable, matches the relevant Pydantic shape


_MODEL_BY_TYPE = {
    "feed":   FeedData,
    "sleep":  SleepData,
    "diaper": DiaperData,
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _strip_code_fence(s: str) -> str:
    """Haiku occasionally wraps JSON in ```json … ``` despite the instruction."""
    s = s.strip()
    if s.startswith("```"):
        # Drop first line (``` or ```json) and the trailing fence
        lines = s.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


def _parse_iso(value: Any) -> datetime | None:
    """Parse an ISO 8601 string into an aware UTC datetime. None on failure."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    # Accept trailing Z
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_payload(payload: dict, now: datetime) -> ExtractedEvent | None:
    """
    Validate the raw JSON dict from Haiku. Returns ExtractedEvent or None.
    Logs a warning on any validation failure so the run is observable.
    """
    if not isinstance(payload, dict):
        log.warning("extractor: payload is not a dict (%r)", type(payload).__name__)
        return None

    event_type = payload.get("event_type")
    if event_type is None:
        return None  # explicit "no event" signal — silent

    if event_type not in _MODEL_BY_TYPE:
        log.warning("extractor: unsupported event_type %r — skipping", event_type)
        return None

    parsed_raw = payload.get("parsed_data")
    if not isinstance(parsed_raw, dict):
        log.warning("extractor: parsed_data missing or not a dict for %s", event_type)
        return None

    model_cls = _MODEL_BY_TYPE[event_type]
    try:
        validated = model_cls.model_validate(parsed_raw)
    except ValidationError as e:
        log.warning(
            "extractor: pydantic validation failed for %s: %s", event_type, e
        )
        return None

    ts = _parse_iso(payload.get("event_timestamp")) or now

    # Re-dump through the validated model so the stored JSON is canonical
    # (drops unknown keys, normalises enums to their string values).
    parsed_data = json.loads(validated.model_dump_json())

    return ExtractedEvent(
        event_type=event_type,
        event_timestamp=ts,
        parsed_data=parsed_data,
    )


async def _call_haiku(prompt: str) -> str | None:
    """Call Haiku synchronously off the event loop. Returns text or None on error."""
    try:
        response = await asyncio.to_thread(
            _get_client().messages.create,
            model=_MODEL,
            max_tokens=_MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as e:
        log.warning("extractor: Haiku call failed: %s", e)
        return None

    try:
        return response.content[0].text
    except (AttributeError, IndexError, TypeError):
        log.warning("extractor: unexpected Haiku response shape: %r", response)
        return None


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _first_json_start(text: str) -> int | None:
    """Index of the first '[' or '{' in text, or None if neither is present."""
    candidates = [i for i in (text.find("["), text.find("{")) if i != -1]
    return min(candidates) if candidates else None


def _coerce_payloads(text: str) -> list[dict]:
    """
    Turn raw (fence-stripped) Haiku text into a list of payload dicts.

    Handles every shape we've seen in production:
      - a JSON array of objects        -> [obj, obj, ...]   (the expected shape)
      - a single bare object           -> [obj]             (older / single-event)
      - the {"event_type": null} hatch  -> [obj]  (filtered later by validation)
      - leading or trailing prose around the JSON (Haiku 4.5 appends commentary
        after the closing bracket surprisingly often) -> decoded via raw_decode

    Returns [] when nothing parseable is found. Never raises.
    """
    text = (text or "").strip()
    if not text:
        return []

    obj = None
    # Fast path: the whole payload is valid JSON.
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        # Slow path: locate the first JSON value and decode just that, ignoring
        # any prose Haiku appended after it. This is the fix for the silent
        # data-loss bug — a multi-event array followed by an explanation used to
        # raise "Extra data" and drop every event in the message.
        start = _first_json_start(text)
        if start is not None:
            try:
                obj, _end = json.JSONDecoder().raw_decode(text[start:])
            except json.JSONDecodeError:
                obj = None

    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        return [obj]
    return []


def _safe_zone(tz_name: str | None) -> ZoneInfo:
    """ZoneInfo for tz_name; fall back to UTC on a missing or unknown zone."""
    if not tz_name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(tz_name)
    except Exception:
        log.warning("extractor: unknown timezone %r — falling back to UTC", tz_name)
        return ZoneInfo("UTC")


async def extract_events(
    user_message: str,
    agent_reply: str,
    baby_name: str,
    now: datetime | None = None,
    tz_name: str | None = None,
) -> list[ExtractedEvent]:
    """
    Run the extraction pipeline. Returns a list of validated ExtractedEvents —
    one per distinct event in the message (a voice memo frequently contains
    several). Returns [] on any non-recoverable condition (no event, parse
    failure, API error). Never raises.

    `tz_name` is the family's IANA timezone (e.g. "America/Denver"). Caregivers
    speak in local wall-clock time, so the extractor MUST know the zone to turn
    "12:30pm" into the correct UTC instant — without it, spoken times are stored
    as UTC and render back shifted by the offset. Defaults to UTC when absent.

    Caller is responsible for the DB writes (see api.db.save_event).
    """
    if now is None:
        now = datetime.now(timezone.utc)

    if not _likely_event(user_message, agent_reply):
        return []

    tz = _safe_zone(tz_name)
    now_local = now.astimezone(tz)

    prompt = _EXTRACTION_PROMPT_TEMPLATE.format(
        now_iso=now.isoformat(),
        now_local=now_local.strftime("%Y-%m-%d %I:%M %p"),
        tz_name=tz.key,  # resolved zone — a bogus tz_name becomes "UTC", never leaks
        baby_name=baby_name,
        user_message=user_message.replace('"""', "'''"),
        agent_reply=(agent_reply or "").replace('"""', "'''"),
    )

    raw = await _call_haiku(prompt)
    if not raw:
        return []

    text = _strip_code_fence(raw)
    payloads = _coerce_payloads(text)
    if not payloads:
        # An empty array is the normal "no event" signal — sometimes followed by
        # the model's own commentary. Stay quiet for that. Warn only when we
        # genuinely couldn't parse anything, which usually means a truncated
        # array (real data loss) or garbage.
        if not text.lstrip().startswith("[]"):
            log.warning("extractor: no parseable JSON in Haiku output: %r", text[:200])
        return []

    events = [ev for ev in (_validate_payload(p, now) for p in payloads) if ev is not None]
    if len(events) != len(payloads):
        log.info(
            "extractor: validated %d of %d candidate events", len(events), len(payloads)
        )
    return events


async def extract_event(
    user_message: str,
    agent_reply: str,
    baby_name: str,
    now: datetime | None = None,
    tz_name: str | None = None,
) -> ExtractedEvent | None:
    """
    Back-compat single-event wrapper. Returns the FIRST extracted event or None.

    Prefer extract_events() in new code — this wrapper silently drops every
    event after the first and exists only for callers/tests written against the
    original single-event contract.
    """
    events = await extract_events(user_message, agent_reply, baby_name, now, tz_name)
    return events[0] if events else None
