from __future__ import annotations

# Load .env FIRST so real values from the file take precedence.
# Then stub any key still missing so api.* imports don't KeyError at
# collection time. setdefault() never overwrites a value already set.
# _make_admin_conn() detects the stub sentinel and calls pytest.skip().
from dotenv import load_dotenv as _load_dotenv
_load_dotenv()

import os as _os
_STUB = "integration-test-stub"
_os.environ.setdefault("CLAUDE_API_KEY", _STUB)
_os.environ.setdefault("TELEGRAM_BOT_TOKEN", _STUB)
_os.environ.setdefault("SUPABASE_URL", f"http://{_STUB}")
_os.environ.setdefault("SUPABASE_SERVICE_KEY", _STUB)
_os.environ.setdefault("SUPABASE_DB_URL", f"postgresql://{_STUB}")

"""
Shared fixtures for moon_baby integration tests.

All integration tests require a real Supabase connection (SUPABASE_DB_URL).
If the env var is not set the entire suite is skipped — this lets the unit
test suite run in environments without DB access (local dev without .env,
CI without secrets).

Fixture hierarchy:
  db_conn (module) — one admin asyncpg connection for the whole module
  test_family (function) — seeds one family/member/memory row, cleans up after
  rls_tx (function) — yields (conn, family_id) inside an open transaction
                       with RLS context already set; rolls back on teardown
                       so each test leaves the DB clean without explicit deletes
"""

import json
import os
import ssl
import uuid
from datetime import date, datetime, timezone

import asyncpg
import pytest
from dotenv import load_dotenv

load_dotenv()

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")


# ---------------------------------------------------------------------------
# Helpers (mirror the patterns in tests/test_rls.py)
# ---------------------------------------------------------------------------

async def _make_admin_conn() -> asyncpg.Connection:
    """Open a direct asyncpg connection as the postgres (BYPASSRLS) user."""
    url = os.environ.get("SUPABASE_DB_URL", "")
    if not url or _STUB in url:
        pytest.skip("SUPABASE_DB_URL not configured — skipping integration tests")
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return await asyncpg.connect(url, ssl=ctx)


async def _set_rls(conn: asyncpg.Connection, family_id: str) -> None:
    """Mirror api/middleware.py:set_rls_context. Must be inside a transaction."""
    await conn.execute(
        "SELECT set_config('app.current_family_id', $1, TRUE)", family_id
    )
    await conn.execute("SET LOCAL ROLE moon_baby_app")


# ---------------------------------------------------------------------------
# Module-scoped admin connection
# ---------------------------------------------------------------------------

@pytest.fixture
async def db_conn():
    """
    One admin connection per test function.
    Function scope avoids asyncio event-loop sharing issues between tests
    (pytest-asyncio gives each test its own loop in asyncio_mode=auto).
    Seeding and cleanup use this connection directly (no RLS).
    """
    conn = await _make_admin_conn()
    yield conn
    await conn.close()


# ---------------------------------------------------------------------------
# Function-scoped family fixture — creates and destroys one family per test
# ---------------------------------------------------------------------------

@pytest.fixture
async def test_family(db_conn):
    """
    Seed a single test family with one member and an empty family_memory row.
    Yields a dict with family_id, member_id, chat_id (all strings).
    Cleans up via CASCADE DELETE on families after each test.
    """
    now = datetime.now(timezone.utc)
    family_id = str(uuid.uuid4())
    member_id = str(uuid.uuid4())
    chat_id = f"inttest_{family_id[:8]}"

    # Wrap the multi-row seed in a transaction: if any insert fails the
    # whole thing rolls back, so we never leave a partially-seeded family
    # the post-yield cleanup can't reach.
    async with db_conn.transaction():
        await db_conn.execute(
            """
            INSERT INTO families
                (family_id, baby_name, baby_dob, agent_name, persona_tone,
                 feeding_mode, alert_threshold_hours, timezone, created_at, updated_at)
            VALUES ($1, 'IntTestBaby', $2, 'TestLuna', 'warm_encouraging',
                    'breastfeeding_only', 3.5, 'UTC', $3, $3)
            """,
            uuid.UUID(family_id), date(2026, 1, 15), now,
        )
        await db_conn.execute(
            """
            INSERT INTO family_memory (family_id, content, entry_count)
            VALUES ($1, '', 0)
            """,
            uuid.UUID(family_id),
        )
        await db_conn.execute(
            """
            INSERT INTO members
                (member_id, family_id, chat_id, name, role, created_at)
            VALUES ($1, $2, $3, 'IntTestUser', 'parent', $4)
            """,
            uuid.UUID(member_id), uuid.UUID(family_id), chat_id, now,
        )
        await db_conn.execute(
            """
            INSERT INTO detectors
                (detector_id, family_id, enabled, threshold_value, created_at, updated_at)
            VALUES ('feed_gap', $1, TRUE, 3.5, $2, $2)
            """,
            uuid.UUID(family_id), now,
        )
        await db_conn.execute(
            """
            INSERT INTO detectors
                (detector_id, family_id, enabled, threshold_value, created_at, updated_at)
            VALUES ('awake_window', $1, TRUE, 90, $2, $2)
            """,
            uuid.UUID(family_id), now,
        )

    yield {
        "family_id": family_id,
        "member_id": member_id,
        "chat_id": chat_id,
    }

    # CASCADE DELETE cleans events, members, detectors, pending_memories,
    # family_memory, family_memory_archive, conversations, audit_log (if FK'd)
    await db_conn.execute(
        "DELETE FROM families WHERE family_id = $1", uuid.UUID(family_id)
    )


# ---------------------------------------------------------------------------
# Function-scoped RLS transaction — rolls back after each test
# ---------------------------------------------------------------------------

@pytest.fixture
async def rls_tx(db_conn, test_family):
    """
    Open a transaction on the admin connection, set RLS context for
    test_family, yield (conn, family_id). Roll back after the test so
    every test starts with a clean slate.

    Use this fixture for tests that assert DB state written *inside* RLS:
    the rollback means no persistent side-effects between tests.
    """
    family_id = test_family["family_id"]
    tx = db_conn.transaction()
    await tx.start()
    await _set_rls(db_conn, family_id)
    try:
        yield db_conn, family_id
    finally:
        await tx.rollback()


# ---------------------------------------------------------------------------
# Helper: insert a pending_memories row (admin role, no RLS)
# ---------------------------------------------------------------------------

async def insert_pending(
    conn: asyncpg.Connection,
    family_id: str,
    member_id: str,
    *,
    section: str = "baby_patterns",
    proposed_text: str = "Feeds roughly every 3h overnight",
    detector_id: str | None = "feed_gap",
    status: str = "pending",
) -> str:
    """Insert a pending_memories row. Returns pending_id as str."""
    now = datetime.now(timezone.utc)
    pending_id = await conn.fetchval(
        """
        INSERT INTO pending_memories
            (family_id, proposed_by, detector_id, section, proposed_text,
             status, created_at, updated_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $7)
        RETURNING pending_id::text
        """,
        uuid.UUID(family_id),
        member_id,
        detector_id,
        section,
        proposed_text,
        status,
        now,
    )
    return pending_id
