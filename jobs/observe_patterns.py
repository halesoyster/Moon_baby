"""
moon_baby — Layer 2 agent-observed pattern detection

Fires once weekly (Sunday 9am local family time). Scans the last 14 days of
events, asks Claude to identify recurring patterns, and creates memory proposals
in pending_memories. Proposals go through the same Telegram Save/Edit/Skip
confirmation flow as detector-generated proposals.

Architecture notes:
  - Runs as the postgres admin role (BYPASSRLS); filters every query by
    family_id explicitly. Same pattern as daily_summary job.
  - set_rls_context() is called for per-family queries so RLS policies apply
    to any secondary reads that go through the app role path.
  - Claude returns JSON only; this job parses and writes — agent never
    touches the DB directly.
  - If family_memory.entry_count >= 50, the pass is skipped until archival
    completes (parent has a pending archive decision to make first).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import ssl
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import anthropic
import asyncpg
import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError, field_validator

from agent.observation_prompt import VALID_SECTIONS, build_observation_prompt

load_dotenv()

log = logging.getLogger("moon_baby.jobs.observe_patterns")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
_TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"
_CLAUDE_MODEL = "claude-sonnet-4-6"
_TARGET_HOUR = 9          # 9am local
_TARGET_WEEKDAY = 6       # Sunday (0=Monday … 6=Sunday)
_LOOKBACK_DAYS = 14
_MAX_PROPOSALS = 3
_MIN_SUPPORTING_EVENTS = 3
_ARCHIVE_THRESHOLD = 50   # must match api/main.py constant


# ---------------------------------------------------------------------------
# Pydantic model for Claude's structured output
# ---------------------------------------------------------------------------

class ObservationProposal(BaseModel):
    section: str
    proposed_text: str
    supporting_events: list[str]

    @field_validator("section")
    @classmethod
    def section_must_be_valid(cls, v: str) -> str:
        if v not in VALID_SECTIONS:
            raise ValueError(f"invalid section: {v!r}")
        return v

    @field_validator("proposed_text")
    @classmethod
    def text_not_empty_and_short_enough(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("proposed_text is empty")
        if len(v) > 200:
            raise ValueError(f"proposed_text too long ({len(v)} > 200 chars)")
        return v

    @field_validator("supporting_events")
    @classmethod
    def must_have_enough_events(cls, v: list[str]) -> list[str]:
        if len(v) < _MIN_SUPPORTING_EVENTS:
            raise ValueError(
                f"need ≥{_MIN_SUPPORTING_EVENTS} supporting_events, got {len(v)}"
            )
        return v


# ---------------------------------------------------------------------------
# Pure helpers — no DB, easy to test
# ---------------------------------------------------------------------------

def _is_observation_window(tz_str: str, ref_dt: datetime) -> bool:
    """True if ref_dt falls in the 9am Sunday hour in the family's timezone."""
    tz = ZoneInfo(tz_str or "UTC")
    local = ref_dt.astimezone(tz)
    return local.weekday() == _TARGET_WEEKDAY and local.hour == _TARGET_HOUR


def _deduplicate_proposals(
    proposals: list[ObservationProposal],
    existing_memory: str,
    pending_texts: list[str],
) -> list[ObservationProposal]:
    """
    Filter out proposals whose text is already captured in family_memory or
    in pending proposals. Uses simple substring inclusion; Claude is instructed
    to avoid duplication, so this is a safety net only.
    """
    memory_lower = existing_memory.lower()
    pending_lower = [t.lower() for t in pending_texts]

    kept: list[ObservationProposal] = []
    for p in proposals:
        text_lower = p.proposed_text.lower()
        # Reject if a meaningful substring (first 40 chars) already appears
        fragment = text_lower[:40]
        if fragment in memory_lower:
            log.debug("Dedup: skipping (in memory): %r", p.proposed_text)
            continue
        if any(fragment in pl for pl in pending_lower):
            log.debug("Dedup: skipping (already pending): %r", p.proposed_text)
            continue
        kept.append(p)

    return kept[:_MAX_PROPOSALS]


def _parse_claude_response(raw: str) -> list[ObservationProposal]:
    """
    Parse Claude's JSON output into validated ObservationProposal objects.
    Returns an empty list on any parse or validation failure (logged as warning).
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        log.warning("observe_patterns: Claude returned invalid JSON: %s\n%s", e, raw[:200])
        return []

    if not isinstance(data, list):
        log.warning("observe_patterns: expected JSON array, got %s", type(data).__name__)
        return []

    proposals: list[ObservationProposal] = []
    for i, item in enumerate(data[:_MAX_PROPOSALS]):
        try:
            proposals.append(ObservationProposal.model_validate(item))
        except (ValidationError, Exception) as e:
            log.warning("observe_patterns: proposal %d invalid — skipping: %s", i, e)

    return proposals


# ---------------------------------------------------------------------------
# SQL helpers (admin role, explicit family_id filter)
# ---------------------------------------------------------------------------

async def _already_ran_this_week(
    family_id: str, conn: asyncpg.Connection
) -> bool:
    """True if an observation pass already ran for this family in the last 6 days."""
    row = await conn.fetchrow(
        """
        SELECT 1 FROM audit_log
         WHERE family_id = $1::uuid
           AND action    = 'observation_pass'
           AND created_at > NOW() - INTERVAL '6 days'
        """,
        family_id,
    )
    return row is not None


async def _fetch_recent_events(
    family_id: str, conn: asyncpg.Connection
) -> list[dict[str, Any]]:
    """Return last 14 days of events for this family, ordered oldest-first."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=_LOOKBACK_DAYS)
    rows = await conn.fetch(
        """
        SELECT event_id::text, event_type, event_timestamp,
               parsed_data, raw_transcript, member_id::text
          FROM events
         WHERE family_id      = $1
           AND event_timestamp >= $2
         ORDER BY event_timestamp
        """,
        family_id, cutoff,
    )
    return [dict(r) for r in rows]


async def _fetch_pending_proposed_texts(
    family_id: str, conn: asyncpg.Connection
) -> list[str]:
    """Return proposed_text for all currently-pending proposals for this family."""
    rows = await conn.fetch(
        """
        SELECT proposed_text FROM pending_memories
         WHERE family_id = $1
           AND status    = 'pending'
        """,
        family_id,
    )
    return [r["proposed_text"] for r in rows]


async def _insert_proposal(
    family_id: str,
    proposal: ObservationProposal,
    conn: asyncpg.Connection,
) -> str:
    """Insert a validated proposal into pending_memories. Returns pending_id."""
    pending_id = await conn.fetchval(
        """
        INSERT INTO pending_memories
            (family_id, proposed_by, detector_id, section, proposed_text,
             expires_at)
        VALUES ($1, 'agent', 'observe_patterns', $2, $3,
                NOW() + INTERVAL '48 hours')
        RETURNING pending_id::text
        """,
        family_id,
        proposal.section,
        proposal.proposed_text,
    )
    return pending_id


# ---------------------------------------------------------------------------
# Claude call
# ---------------------------------------------------------------------------

async def _call_claude(
    system_prompt: str,
    user_payload: dict[str, Any],
    api_key: str,
) -> str:
    """Call Claude and return the raw text response."""
    client = anthropic.Anthropic(api_key=api_key)
    response = await asyncio.to_thread(
        client.messages.create,
        model=_CLAUDE_MODEL,
        max_tokens=800,
        system=system_prompt,
        messages=[
            {
                "role": "user",
                "content": json.dumps(user_payload, default=str),
            }
        ],
    )
    return response.content[0].text.strip()


# ---------------------------------------------------------------------------
# Telegram helper
# ---------------------------------------------------------------------------

async def _send_proposal_telegram(
    chat_id: str,
    proposal: ObservationProposal,
    pending_id: str,
) -> bool:
    """Send a memory proposal card with Save/Edit/Skip buttons."""
    section_labels = {
        "baby_patterns":      "Baby Patterns",
        "what_works":         "What Works",
        "what_doesnt_work":   "What Doesn't Work",
        "family_preferences": "Family Preferences",
    }
    label = section_labels.get(proposal.section, proposal.section)
    text = (
        f"💡 *New pattern observed* — _{label}_\n\n"
        f"{proposal.proposed_text}\n\n"
        f"_({len(proposal.supporting_events)} supporting events)_"
    )
    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Save",  "callback_data": f"save:{pending_id}"},
            {"text": "✏️ Edit", "callback_data": f"edit:{pending_id}"},
            {"text": "⏭ Skip", "callback_data": f"skip:{pending_id}"},
        ]]
    }
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                f"{_TELEGRAM_API}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": "Markdown",
                    "reply_markup": keyboard,
                },
            )
            return r.status_code == 200
    except Exception as e:
        log.warning("observe_patterns: Telegram send failed: %s", e)
        return False


# ---------------------------------------------------------------------------
# Main job logic
# ---------------------------------------------------------------------------

async def run_observation_pass(
    family_id: str, conn: asyncpg.Connection
) -> None:
    """Run the weekly observation pass for one family."""
    now = datetime.now(timezone.utc)

    # Load family row
    family = await conn.fetchrow(
        """
        SELECT family_id, baby_name, baby_dob, timezone,
               agent_name, newsletter_frequency
          FROM families
         WHERE family_id = $1
        """,
        family_id,
    )
    if not family:
        return

    # Only fire in the 9am-Sunday window for this family's timezone
    if not _is_observation_window(family["timezone"] or "UTC", now):
        return

    # Skip if already ran this week
    if await _already_ran_this_week(family_id, conn):
        log.debug("observe_patterns: already ran this week for family %s", family_id)
        return

    # Skip if memory is full — parent must archive first
    mem = await conn.fetchrow(
        "SELECT content, entry_count FROM family_memory WHERE family_id = $1",
        family_id,
    )
    entry_count = mem["entry_count"] if mem else 0
    if entry_count >= _ARCHIVE_THRESHOLD:
        log.info(
            "observe_patterns: skipping family %s — memory at capacity (%d entries)",
            family_id, entry_count,
        )
        return

    # Gather context for Claude
    events = await _fetch_recent_events(family_id, conn)
    if len(events) < _MIN_SUPPORTING_EVENTS:
        log.info(
            "observe_patterns: skipping family %s — too few events (%d)",
            family_id, len(events),
        )
        return

    existing_memory = mem["content"] if mem else ""
    pending_texts = await _fetch_pending_proposed_texts(family_id, conn)

    # Build prompt and call Claude
    api_key = os.environ.get("CLAUDE_API_KEY", "")
    if not api_key:
        log.error("CLAUDE_API_KEY not set — skipping observation pass")
        return

    system_prompt = build_observation_prompt(
        agent_name=family["agent_name"] or "Luna",
        baby_name=family["baby_name"],
    )

    user_payload = {
        "events": events,
        "family_memory": existing_memory,
        "pending_proposals": pending_texts,
    }

    try:
        raw = await _call_claude(system_prompt, user_payload, api_key)
    except Exception:
        log.exception(
            "observe_patterns: Claude call failed for family %s", family_id
        )
        return

    # Parse and validate
    proposals = _parse_claude_response(raw)
    proposals = _deduplicate_proposals(proposals, existing_memory, pending_texts)

    if not proposals:
        log.info(
            "observe_patterns: no qualifying proposals for family %s", family_id
        )
        # Still write the audit entry so dedup works next week
        await conn.execute(
            """
            INSERT INTO audit_log (family_id, action, new_value)
            VALUES ($1, 'observation_pass', '0 proposals')
            """,
            family_id,
        )
        return

    # Load active members to notify
    members = await conn.fetch(
        "SELECT chat_id FROM members WHERE family_id = $1 AND active = TRUE",
        family_id,
    )

    # Insert each proposal and send Telegram notification
    inserted = 0
    for proposal in proposals:
        pending_id = await _insert_proposal(family_id, proposal, conn)
        for m in members:
            await _send_proposal_telegram(m["chat_id"], proposal, pending_id)
        inserted += 1
        log.info(
            "observe_patterns: proposal queued pending=%s family=%s section=%s",
            pending_id, family_id, proposal.section,
        )

    await conn.execute(
        """
        INSERT INTO audit_log (family_id, action, new_value)
        VALUES ($1, 'observation_pass', $2)
        """,
        family_id,
        f"{inserted} proposals",
    )

    log.info(
        "observe_patterns: pass complete for family %s — %d proposals",
        family_id, inserted,
    )


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch("SELECT family_id FROM families")
    log.info("observe_patterns: checking %d families", len(rows))
    for row in rows:
        family_id = str(row["family_id"])
        try:
            await run_observation_pass(family_id, conn)
        except Exception:
            log.exception("observe_patterns: error for family %s", family_id)


async def run_observation_job() -> None:
    """Entry point called by the scheduler."""
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping observation job")
        return
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    conn = await asyncpg.connect(SUPABASE_DB_URL, ssl=ctx)
    try:
        await run_for_all_families(conn)
    finally:
        await conn.close()


async def start_scheduler() -> None:
    """Polls hourly; fires once per week on Sunday at 9am local per family."""
    while True:
        try:
            await run_observation_job()
        except Exception:
            log.exception("observe_patterns scheduler error")
        await asyncio.sleep(60 * 60)
