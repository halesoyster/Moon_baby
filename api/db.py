"""
moon_baby — Database layer

Initialises the Supabase client (for SDK-level operations) and an asyncpg
connection pool (for raw SQL with RLS session variables).
"""

from __future__ import annotations

import os
from typing import AsyncGenerator

import asyncpg
from dotenv import load_dotenv
from supabase import Client, create_client

load_dotenv()

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
SUPABASE_DB_URL = os.environ["SUPABASE_DB_URL"]

# Supabase SDK client — used for storage, auth admin, etc.
supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)

# Module-level pool; initialised on app startup via lifespan.
_pool: asyncpg.Pool | None = None


async def init_pool() -> None:
    global _pool
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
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
