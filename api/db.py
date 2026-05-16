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
