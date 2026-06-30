"""
moon_baby — Database layer

Initialises the Supabase client (for SDK-level operations) and an asyncpg
connection pool (for raw SQL with RLS session variables).
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import AsyncGenerator
from zoneinfo import ZoneInfo

import asyncpg
from dotenv import load_dotenv
from supabase import Client, create_client

log = logging.getLogger("moon_baby.api.db")

load_dotenv()

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
SUPABASE_DB_URL = os.environ["SUPABASE_DB_URL"]

# Supabase SDK client — used for storage, auth admin, etc.
supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)

# Module-level pool; initialised on app startup via lifespan.
_pool: asyncpg.Pool | None = None


async def init_pool() -> None:
    """
    Initialise the asyncpg pool over a *verified* TLS connection.

    The Supabase session pooler presents a publicly-trusted certificate, so the
    default SSL context — which checks the hostname and validates the chain
    against the system CA bundle — connects cleanly. This closes the MITM gap
    left by the previous CERT_NONE context (encrypted but unauthenticated).

    If SUPABASE_DB_URL is ever pointed at an endpoint whose cert is not publicly
    trusted, supply Supabase's root CA via ctx.load_verify_locations() rather
    than weakening verification.
    """
    global _pool
    import ssl
    ctx = ssl.create_default_context()
    _pool = await asyncpg.create_pool(SUPABASE_DB_URL, min_size=2, max_size=10, ssl=ctx)


async def close_pool() -> None:
    if _pool:
        await _pool.close()


async def get_conn() -> AsyncGenerator[asyncpg.Connection, None]:
    """Yield a connection from the pool. Caller must set RLS context before querying."""
    assert _pool is not None, "DB pool not initialised — call init_pool() at startup"
    async with _pool.acquire() as conn:
        yield conn


async def resolve_family(chat_id: str, conn: asyncpg.Connection) -> tuple[str, str]:
    """
    Return (family_id, member_id) for a Telegram chat_id. Raises if unknown.

    Goes through the SECURITY DEFINER function `resolve_family_by_chat_id` so
    the lookup works before the RLS context is set. The function runs as its
    owner (postgres) and is the only sanctioned RLS bypass in the request path.
    """
    row = await conn.fetchrow(
        "SELECT family_id, member_id FROM resolve_family_by_chat_id($1)",
        chat_id,
    )
    if not row:
        raise ValueError(f"Unknown chat_id: {chat_id}")
    return str(row["family_id"]), str(row["member_id"])


async def load_family_memory(family_id: str, conn: asyncpg.Connection) -> str:
    """Return the family_memory.content string, or empty string if not found."""
    row = await conn.fetchrow(
        "SELECT content FROM family_memory WHERE family_id = $1",
        family_id,
    )
    return row["content"] if row else ""


async def load_conversation_history(
    member_id: str, conn: asyncpg.Connection, limit: int = 20
) -> list[dict]:
    """Return the last `limit` messages for a member as Claude API message dicts."""
    rows = await conn.fetch(
        """
        SELECT role, content FROM conversations
        WHERE member_id = $1
        ORDER BY created_at DESC
        LIMIT $2
        """,
        member_id,
        limit,
    )
    # Rows come back newest-first; reverse to chronological order.
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def _format_event_detail(event_type: str, parsed: dict) -> str:
    if event_type == "feed":
        parts: list[str] = []
        method = parsed.get("method")
        if method:
            parts.append(str(method))
        side = parsed.get("side")
        if side == "both":
            parts.append("both sides")
        elif side:
            parts.append(f"{side} side")
        duration = parsed.get("duration_minutes")
        if duration:
            parts.append(f"{duration} min")
        volume = parsed.get("volume_oz")
        if volume:
            parts.append(f"{volume} oz")
        notes = parsed.get("notes")
        if notes:
            parts.append(str(notes))
        return ", ".join(parts)
    if event_type == "sleep":
        parts = []
        duration = parsed.get("duration_minutes")
        if duration:
            parts.append(f"{duration} min")
        elif parsed.get("start_time") and not parsed.get("end_time"):
            parts.append("ongoing")
        elif parsed.get("end_time") and not parsed.get("start_time"):
            parts.append("woke up")
        notes = parsed.get("notes")
        if notes:
            parts.append(str(notes))
        return ", ".join(parts)
    if event_type == "diaper":
        parts = []
        dtype = parsed.get("diaper_type")
        if dtype:
            parts.append(str(dtype))
        notes = parsed.get("notes")
        if notes:
            parts.append(str(notes))
        return ", ".join(parts)
    return ""


def format_logged_confirmation(
    saved_events: list, baby_name: str, tz_name: str | None = None
) -> str:
    """
    Build the deterministic 'here's what I saved to the record' line appended to
    Luna's reply. Driven ENTIRELY by rows that actually persisted to `events` —
    this is the verify-then-confirm guarantee, so the confirmation can never
    claim something was logged that wasn't.

    `saved_events` is a list of objects/dicts exposing `event_type`,
    `event_timestamp`, and `parsed_data`. `baby_name` is rendered at runtime
    from families.baby_name (never hardcoded). Returns "" for an empty list.
    """
    if not saved_events:
        return ""

    try:
        tz = ZoneInfo(tz_name) if tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    from datetime import timezone as _tz

    def _get(e, attr):
        return e.get(attr) if isinstance(e, dict) else getattr(e, attr)

    lines = []
    for e in saved_events:
        dt = _get(e, "event_timestamp")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_tz.utc)
        when = dt.astimezone(tz).strftime("%-I:%M %p")
        etype = _get(e, "event_type")
        parsed = _get(e, "parsed_data") or {}
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except ValueError:
                parsed = {}
        detail = _format_event_detail(etype, parsed)
        suffix = f" ({detail})" if detail else ""
        lines.append(f"• {when} — {etype}{suffix}")

    header = f"📝 Logged to {baby_name}'s record:"
    return header + "\n" + "\n".join(lines)


def _confirmation_line(prefix: str, event, baby_name: str, tz_name: str | None = None) -> str:
    """
    One-line correction/deletion confirmation, e.g.
    '✏️ Updated Cleo's record: 12:30 PM — feed (bottle, 4 oz)'.
    `event` is the dict returned by update_event / delete_event.
    """
    from datetime import timezone as _tz
    try:
        tz = ZoneInfo(tz_name) if tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    def _get(e, attr):
        return e.get(attr) if isinstance(e, dict) else getattr(e, attr)

    dt = _get(event, "event_timestamp")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz.utc)
    when = dt.astimezone(tz).strftime("%-I:%M %p")
    etype = _get(event, "event_type")
    parsed = _get(event, "parsed_data") or {}
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except ValueError:
            parsed = {}
    detail = _format_event_detail(etype, parsed)
    suffix = f" ({detail})" if detail else ""
    return f"{prefix} {baby_name}'s record: {when} — {etype}{suffix}"


def format_correction_confirmation(event, baby_name: str, tz_name: str | None = None) -> str:
    """Deterministic confirmation appended after an event correction."""
    return _confirmation_line("✏️ Updated", event, baby_name, tz_name)


def format_deletion_confirmation(event, baby_name: str, tz_name: str | None = None) -> str:
    """Deterministic confirmation appended after an event deletion."""
    return _confirmation_line("🗑️ Removed from", event, baby_name, tz_name)


async def load_recent_events_summary(
    family_id: str,
    conn: asyncpg.Connection,
    hours: int = 24,
    tz_name: str | None = None,
) -> str:
    """
    Return a newest-first chronological summary of the family's events in the last
    `hours`. Caller MUST have set_rls_context() to family_id first. Empty string
    when no events. Times are rendered in `tz_name` if provided, else UTC.

    Output is the body of agent/system_prompt.py's `## Recent Activity` block.
    """
    rows = await conn.fetch(
        """
        SELECT event_timestamp, event_type, parsed_data
          FROM events
         WHERE family_id = $1
           AND event_timestamp > now() - make_interval(hours => $2)
         ORDER BY event_timestamp DESC
        """,
        uuid.UUID(family_id),
        hours,
    )
    if not rows:
        return ""

    try:
        tz = ZoneInfo(tz_name) if tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    lines: list[str] = []
    for r in rows:
        dt = r["event_timestamp"]
        if dt.tzinfo is None:
            from datetime import timezone as _tz
            dt = dt.replace(tzinfo=_tz.utc)
        dt_local = dt.astimezone(tz).strftime("%a %b %d, %-I:%M %p")

        parsed = r["parsed_data"] or {}
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except ValueError:
                parsed = {}

        detail = _format_event_detail(r["event_type"], parsed)
        suffix = f" ({detail})" if detail else ""
        lines.append(f"- {dt_local} — {r['event_type']}{suffix}")

    return "\n".join(lines)


async def load_recent_events(
    family_id: str,
    conn: asyncpg.Connection,
    hours: int = 24,
    tz_name: str | None = None,
) -> list[dict]:
    """
    Structured recent events (newest first) for the correction resolver: each
    dict has event_id (str), event_type, event_timestamp (aware UTC datetime),
    parsed_data (dict), and a local-time label. Caller MUST have
    set_rls_context() to family_id first.

    Distinct from load_recent_events_summary (which returns a prose block for
    the system prompt) because the resolver needs the event_id to target a row.
    """
    from datetime import timezone as _tz
    rows = await conn.fetch(
        """
        SELECT event_id::text, event_type, event_timestamp, parsed_data
          FROM events
         WHERE family_id = $1
           AND event_timestamp > now() - make_interval(hours => $2)
         ORDER BY event_timestamp DESC
        """,
        uuid.UUID(family_id),
        hours,
    )
    try:
        tz = ZoneInfo(tz_name) if tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    out: list[dict] = []
    for r in rows:
        parsed = r["parsed_data"] or {}
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except ValueError:
                parsed = {}
        dt = r["event_timestamp"]
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_tz.utc)
        out.append({
            "event_id": r["event_id"],
            "event_type": r["event_type"],
            "event_timestamp": dt,
            "parsed_data": parsed,
            "local_time": dt.astimezone(tz).strftime("%a %-I:%M %p"),
        })
    return out


async def save_message(
    family_id: str,
    member_id: str,
    role: str,
    content: str,
    conn: asyncpg.Connection,
) -> None:
    await conn.execute(
        """
        INSERT INTO conversations (family_id, member_id, role, content)
        VALUES ($1, $2, $3, $4)
        """,
        family_id,
        member_id,
        role,
        content,
    )


async def save_event(
    family_id: str,
    logged_by_member_id: str,
    event_type: str,
    event_timestamp,
    parsed_data: dict,
    raw_transcript: str | None,
    conn: asyncpg.Connection,
) -> str:
    """
    Insert a row into events. Caller MUST have set_rls_context() to family_id
    first. parsed_data is serialised to JSON; the schema enforces NOT NULL on
    the JSONB column. Returns the new event_id (str).
    """
    import json as _json
    import uuid as _uuid

    event_id = await conn.fetchval(
        """
        INSERT INTO events
            (family_id, logged_by_member_id, event_type,
             event_timestamp, raw_transcript, parsed_data)
        VALUES ($1, $2, $3, $4, $5, $6::jsonb)
        RETURNING event_id::text
        """,
        _uuid.UUID(family_id),
        _uuid.UUID(logged_by_member_id),
        event_type,
        event_timestamp,
        raw_transcript,
        _json.dumps(parsed_data),
    )
    return event_id


def _event_snapshot(row) -> dict:
    """JSON-serialisable {event_type, event_timestamp, parsed_data} from an
    events row — used for before/after audit values and correction confirmations."""
    parsed = row["parsed_data"]
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except ValueError:
            parsed = {}
    ts = row["event_timestamp"]
    return {
        "event_type": row["event_type"],
        "event_timestamp": ts.isoformat() if hasattr(ts, "isoformat") else ts,
        "parsed_data": parsed,
    }


async def update_event(
    *,
    event_id: str,
    family_id: str,
    conn: asyncpg.Connection,
    member_id: str | None = None,
    event_type: str | None = None,
    event_timestamp=None,
    parsed_data: dict | None = None,
) -> dict | None:
    """
    Apply an in-place correction to one of the family's OWN events. Only the
    fields passed (non-None) change; the rest are preserved.

    Security: caller MUST set_rls_context() to `family_id` first. The events
    RLS policy (USING family_id = app.current_family_id) makes any other
    family's row invisible — it cannot be read or written here — and the
    explicit `family_id` predicate is belt-and-suspenders on top of that. So a
    cross-family or unknown event_id matches nothing and returns None: never an
    error, never a cross-tenant write.

    Writes a before/after audit_log row (action='event_corrected'). Returns the
    updated event as a dict shaped for format_logged_confirmation
    ({event_id, event_type, event_timestamp, parsed_data}), or None if no row
    matched.
    """
    old = await conn.fetchrow(
        """
        SELECT event_type, event_timestamp, parsed_data
          FROM events
         WHERE event_id = $1 AND family_id = $2
        """,
        uuid.UUID(event_id), uuid.UUID(family_id),
    )
    if old is None:
        return None

    new_type = event_type if event_type is not None else old["event_type"]
    new_ts = event_timestamp if event_timestamp is not None else old["event_timestamp"]
    if parsed_data is not None:
        new_parsed = parsed_data
    else:
        new_parsed = old["parsed_data"]
        if isinstance(new_parsed, str):
            new_parsed = json.loads(new_parsed)

    row = await conn.fetchrow(
        """
        UPDATE events
           SET event_type = $3, event_timestamp = $4, parsed_data = $5::jsonb
         WHERE event_id = $1 AND family_id = $2
        RETURNING event_id::text, event_type, event_timestamp, parsed_data
        """,
        uuid.UUID(event_id), uuid.UUID(family_id),
        new_type, new_ts, json.dumps(new_parsed),
    )
    if row is None:
        return None

    await conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, old_value, new_value)
        VALUES ($1, $2, 'event_corrected', 'event', $3, $4)
        """,
        uuid.UUID(family_id),
        uuid.UUID(member_id) if member_id else None,
        json.dumps(_event_snapshot(old)),
        json.dumps(_event_snapshot(row)),
    )

    snap = _event_snapshot(row)
    return {
        "event_id": row["event_id"],
        "event_type": row["event_type"],
        "event_timestamp": row["event_timestamp"],
        "parsed_data": snap["parsed_data"],
    }


async def delete_event(
    *,
    event_id: str,
    family_id: str,
    conn: asyncpg.Connection,
    member_id: str | None = None,
) -> dict | None:
    """
    Delete one of the family's OWN events. Same RLS guarantees as update_event:
    a cross-family or unknown event_id matches nothing and returns None.

    Writes an audit_log row (action='event_deleted', old_value = JSON snapshot).
    Returns the deleted event snapshot, or None if no row matched.
    """
    old = await conn.fetchrow(
        """
        SELECT event_type, event_timestamp, parsed_data
          FROM events
         WHERE event_id = $1 AND family_id = $2
        """,
        uuid.UUID(event_id), uuid.UUID(family_id),
    )
    if old is None:
        return None

    status = await conn.execute(
        "DELETE FROM events WHERE event_id = $1 AND family_id = $2",
        uuid.UUID(event_id), uuid.UUID(family_id),
    )
    if status == "DELETE 0":
        return None

    await conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, old_value)
        VALUES ($1, $2, 'event_deleted', 'event', $3)
        """,
        uuid.UUID(family_id),
        uuid.UUID(member_id) if member_id else None,
        json.dumps(_event_snapshot(old)),
    )
    return _event_snapshot(old)


# ---------------------------------------------------------------------------
# Invitation flow (Sprint 3)
# ---------------------------------------------------------------------------

async def lookup_invitation(code: str, conn: asyncpg.Connection) -> dict | None:
    """
    Return the invitation row for `code`, or None. Pre-RLS lookup via the
    SECURITY DEFINER function `lookup_invitation_by_code` — same pattern as
    resolve_family.
    """
    row = await conn.fetchrow(
        """
        SELECT invite_code, family_id, name, role, email, expires_at, claimed_at
          FROM lookup_invitation_by_code($1)
        """,
        code,
    )
    return dict(row) if row else None


async def is_chat_id_provisioned(chat_id: str, conn: asyncpg.Connection) -> bool:
    """True if this chat_id is already a member of any family."""
    try:
        await resolve_family(chat_id, conn)
        return True
    except ValueError:
        return False


async def claim_invitation_and_provision_member(
    invitation: dict,
    chat_id: str,
    conn: asyncpg.Connection,
) -> str:
    """
    Insert a new members row, mark the invitation claimed, write an audit_log
    row. Caller MUST have set_rls_context() to invitation['family_id'] first.
    Returns the new member_id (str).
    """
    import uuid as _uuid
    from datetime import datetime, timezone

    member_id = _uuid.uuid4()
    now = datetime.now(timezone.utc)

    await conn.execute(
        """
        INSERT INTO members (member_id, family_id, chat_id, name, email, role, created_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        """,
        member_id,
        invitation["family_id"],
        chat_id,
        invitation["name"],
        invitation["email"],
        invitation["role"],
        now,
    )

    await conn.execute(
        """
        UPDATE invitations
           SET claimed_at = $1, claimed_by_chat_id = $2
         WHERE invite_code = $3
        """,
        now,
        chat_id,
        invitation["invite_code"],
    )

    await conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, new_value)
        VALUES ($1, $2, 'invitation_claimed', 'invite_code', $3)
        """,
        invitation["family_id"],
        member_id,
        invitation["invite_code"],
    )

    return str(member_id)


async def record_invitation_claim_failure(
    invitation: dict,
    chat_id: str,
    reason: str,
    conn: asyncpg.Connection,
) -> None:
    """
    Audit a failed claim attempt. Caller MUST have set_rls_context() to the
    invitation's family_id first. For unknown-code failures (no family_id
    available) the caller writes only to the application logger.
    """
    await conn.execute(
        """
        INSERT INTO audit_log
            (family_id, action, field_changed, new_value)
        VALUES ($1, 'invitation_claim_failed', $2, $3)
        """,
        invitation["family_id"],
        reason,
        f"{invitation['invite_code']} from chat_id={chat_id}",
    )
