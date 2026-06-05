"""
moon_baby — RLS isolation tests

Verifies that Postgres Row Level Security enforces family isolation across
every user-data table (Sprint 1 + Sprint 2). Creates two test families,
seeds data for each, then confirms that querying under one family's RLS
context (as the moon_baby_app role) returns zero rows for the other.

Tables covered:
  Sprint 1: families, members, conversations, family_memory
  Sprint 2: events, detectors, pending_memories, family_memory_archive

Runs against the real Supabase instance. Test data is cleaned up after.
The fixture seeds/tears down as the connection-string user (postgres,
BYPASSRLS) — that's deliberate. Assertions run inside a transaction with
SET LOCAL ROLE moon_baby_app, mirroring what the app does on every request.

Usage:
    pytest tests/test_rls.py -v
"""

from __future__ import annotations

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
# Helpers
# ---------------------------------------------------------------------------

async def make_conn() -> asyncpg.Connection:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return await asyncpg.connect(SUPABASE_DB_URL, ssl=ctx)


async def set_rls(conn: asyncpg.Connection, family_id: str) -> None:
    """
    Mirror api/middleware.py:set_rls_context. Must be called inside an
    active transaction — SET LOCAL ROLE only scopes to the current tx.
    """
    await conn.execute(
        "SELECT set_config('app.current_family_id', $1, TRUE)", family_id
    )
    await conn.execute("SET LOCAL ROLE moon_baby_app")


# ---------------------------------------------------------------------------
# Module-scoped test data — generated once, cleaned up after all tests
# ---------------------------------------------------------------------------

FAM_A  = str(uuid.uuid4())
FAM_B  = str(uuid.uuid4())
MEM_A  = str(uuid.uuid4())
MEM_B  = str(uuid.uuid4())
EVT_A  = str(uuid.uuid4())
EVT_B  = str(uuid.uuid4())
PEND_A = str(uuid.uuid4())
PEND_B = str(uuid.uuid4())
ARCH_A = str(uuid.uuid4())
ARCH_B = str(uuid.uuid4())


@pytest.fixture(scope="module", autouse=True)
async def seed_and_cleanup():
    """Insert two isolated test families with data in every table; clean up after."""
    conn = await make_conn()
    now = datetime.now(timezone.utc)
    today = date.today()

    # Wrap the multi-table seed in a single transaction: if any insert fails
    # the whole thing rolls back so we never leave half-seeded families that
    # the post-yield cleanup couldn't reach. The session-scoped sweeper in
    # tests/conftest.py is the second line of defense (process kills, etc.).
    async with conn.transaction():
        # families
        for fam_id in (FAM_A, FAM_B):
            await conn.execute(
                """
                INSERT INTO families
                    (family_id, baby_name, baby_dob, agent_name, persona_tone,
                     feeding_mode, alert_threshold_hours, timezone, created_at, updated_at)
                VALUES ($1, $2, $3, 'TestLuna', 'warm_encouraging',
                        'breastfeeding_only', 4, 'America/Denver', $4, $4)
                """,
                uuid.UUID(fam_id), f"TestBaby-{fam_id[:6]}", today, now,
            )
            await conn.execute(
                "INSERT INTO family_memory (family_id, content) VALUES ($1, '')",
                uuid.UUID(fam_id),
            )

        # members
        for fam_id, mem_id in ((FAM_A, MEM_A), (FAM_B, MEM_B)):
            await conn.execute(
                """
                INSERT INTO members (member_id, family_id, chat_id, name, role, created_at)
                VALUES ($1, $2, $3, $4, 'parent', $5)
                """,
                uuid.UUID(mem_id), uuid.UUID(fam_id),
                f"test_chat_{fam_id[:8]}", f"TestUser-{fam_id[:6]}", now,
            )
            # conversations
            await conn.execute(
                """
                INSERT INTO conversations (family_id, member_id, role, content, created_at)
                VALUES ($1, $2, 'user', 'rls test message', $3)
                """,
                uuid.UUID(fam_id), uuid.UUID(mem_id), now,
            )

        # events (Sprint 2)
        for fam_id, mem_id, evt_id in (
            (FAM_A, MEM_A, EVT_A),
            (FAM_B, MEM_B, EVT_B),
        ):
            await conn.execute(
                """
                INSERT INTO events
                    (event_id, family_id, logged_by_member_id,
                     event_type, event_timestamp, parsed_data, created_at)
                VALUES ($1, $2, $3, 'feed', $4, $5::jsonb, $4)
                """,
                uuid.UUID(evt_id), uuid.UUID(fam_id), uuid.UUID(mem_id),
                now, json.dumps({"notes": "rls test"}),
            )

        # detectors (Sprint 2)
        for fam_id in (FAM_A, FAM_B):
            await conn.execute(
                """
                INSERT INTO detectors (detector_id, family_id, enabled, created_at, updated_at)
                VALUES ('feed_gap', $1, TRUE, $2, $2)
                """,
                uuid.UUID(fam_id), now,
            )

        # pending_memories (Sprint 2)
        for fam_id, pend_id in ((FAM_A, PEND_A), (FAM_B, PEND_B)):
            await conn.execute(
                """
                INSERT INTO pending_memories
                    (pending_id, family_id, proposed_by, detector_id,
                     section, proposed_text, status, created_at, updated_at)
                VALUES ($1, $2, 'agent', 'feed_gap', 'baby_patterns',
                        'rls test proposal', 'pending', $3, $3)
                """,
                uuid.UUID(pend_id), uuid.UUID(fam_id), now,
            )

        # family_memory_archive (Sprint 2)
        for fam_id, arch_id in ((FAM_A, ARCH_A), (FAM_B, ARCH_B)):
            await conn.execute(
                """
                INSERT INTO family_memory_archive
                    (archive_id, family_id, archived_section, archived_text, archived_at)
                VALUES ($1, $2, 'baby_patterns', 'rls test archive', $3)
                """,
                uuid.UUID(arch_id), uuid.UUID(fam_id), now,
            )

    await conn.close()

    yield  # tests run here

    # Cleanup — cascade delete via FK from families
    conn = await make_conn()
    for fam_id in (FAM_A, FAM_B):
        await conn.execute(
            "DELETE FROM families WHERE family_id = $1", uuid.UUID(fam_id)
        )
    await conn.close()


# ---------------------------------------------------------------------------
# Tests — each uses its own connection + transaction
# ---------------------------------------------------------------------------

async def test_family_sees_own_data():
    """Each family can see its own rows across all tables."""
    conn = await make_conn()
    try:
        async with conn.transaction():
            await set_rls(conn, FAM_A)

            rows = await conn.fetch(
                "SELECT family_id FROM families WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 1, "Family A should see its own families row"

            rows = await conn.fetch(
                "SELECT member_id FROM members WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 1, "Family A should see its own member"

            rows = await conn.fetch(
                "SELECT message_id FROM conversations WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 1, "Family A should see its own conversation"

            rows = await conn.fetch(
                "SELECT event_id FROM events WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 1, "Family A should see its own event"

            rows = await conn.fetch(
                "SELECT detector_id FROM detectors WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 1, "Family A should see its own detector row"

            rows = await conn.fetch(
                "SELECT pending_id FROM pending_memories WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 1, "Family A should see its own pending memory"

            rows = await conn.fetch(
                "SELECT archive_id FROM family_memory_archive WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 1, "Family A should see its own archive entry"
    finally:
        await conn.close()


async def test_family_a_cannot_see_family_b():
    """Under Family A's RLS context, Family B's data is invisible in all tables."""
    conn = await make_conn()
    try:
        async with conn.transaction():
            await set_rls(conn, FAM_A)

            rows = await conn.fetch(
                "SELECT family_id FROM families WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's families row"

            rows = await conn.fetch(
                "SELECT member_id FROM members WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's members"

            rows = await conn.fetch(
                "SELECT message_id FROM conversations WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's conversations"

            rows = await conn.fetch(
                "SELECT family_id FROM family_memory WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's family_memory"

            rows = await conn.fetch(
                "SELECT event_id FROM events WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's events"

            rows = await conn.fetch(
                "SELECT detector_id FROM detectors WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's detectors"

            rows = await conn.fetch(
                "SELECT pending_id FROM pending_memories WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's pending memories"

            rows = await conn.fetch(
                "SELECT archive_id FROM family_memory_archive WHERE family_id = $1",
                uuid.UUID(FAM_B),
            )
            assert len(rows) == 0, "Family A must NOT see Family B's archive"
    finally:
        await conn.close()


async def test_family_b_cannot_see_family_a():
    """Under Family B's RLS context, Family A's data is invisible in all tables."""
    conn = await make_conn()
    try:
        async with conn.transaction():
            await set_rls(conn, FAM_B)

            rows = await conn.fetch(
                "SELECT family_id FROM families WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Family B must NOT see Family A's families row"

            rows = await conn.fetch(
                "SELECT member_id FROM members WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Family B must NOT see Family A's members"

            rows = await conn.fetch(
                "SELECT message_id FROM conversations WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Family B must NOT see Family A's conversations"

            rows = await conn.fetch(
                "SELECT event_id FROM events WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Family B must NOT see Family A's events"

            rows = await conn.fetch(
                "SELECT detector_id FROM detectors WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Family B must NOT see Family A's detectors"

            rows = await conn.fetch(
                "SELECT pending_id FROM pending_memories WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Family B must NOT see Family A's pending memories"

            rows = await conn.fetch(
                "SELECT archive_id FROM family_memory_archive WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Family B must NOT see Family A's archive"
    finally:
        await conn.close()


async def test_unknown_family_id_returns_no_rows():
    """
    With an unknown family_id as RLS context, all queries return 0 rows.
    Simulates a bug where set_rls_context() passes a wrong/missing ID.
    """
    conn = await make_conn()
    try:
        async with conn.transaction():
            await set_rls(conn, str(uuid.uuid4()))

            rows = await conn.fetch(
                "SELECT family_id FROM families WHERE family_id = $1",
                uuid.UUID(FAM_A),
            )
            assert len(rows) == 0, "Unknown RLS context must return 0 rows"
    finally:
        await conn.close()


# ---------------------------------------------------------------------------
# Write-path isolation — UPDATE / DELETE on events (event-correction primitive)
#
# A row must be visible under the caller's RLS context to be mutated, so a
# cross-family event_id matches zero rows. This proves the correction feature
# (api.db.update_event / delete_event) cannot reach across families even if the
# application's explicit family_id predicate were ever dropped — RLS alone holds.
# ---------------------------------------------------------------------------

async def test_family_a_cannot_update_family_b_event():
    """An UPDATE under Family A's context cannot touch Family B's event."""
    conn = await make_conn()
    try:
        async with conn.transaction():
            await set_rls(conn, FAM_A)
            # Deliberately NO family_id predicate — rely solely on RLS to block it.
            status = await conn.execute(
                "UPDATE events SET parsed_data = $2::jsonb WHERE event_id = $1",
                uuid.UUID(EVT_B), json.dumps({"notes": "hijacked"}),
            )
            assert status == "UPDATE 0", "RLS must block cross-family UPDATE"
        # EVT_B is untouched (read as postgres / BYPASSRLS).
        row = await conn.fetchrow(
            "SELECT parsed_data FROM events WHERE event_id = $1", uuid.UUID(EVT_B)
        )
        parsed = row["parsed_data"]
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        assert parsed.get("notes") == "rls test", "Family B's event must be unchanged"
    finally:
        await conn.close()


async def test_family_a_can_update_own_event():
    """Positive control: the same UPDATE under the owning family succeeds."""
    conn = await make_conn()
    try:
        async with conn.transaction():
            await set_rls(conn, FAM_A)
            status = await conn.execute(
                "UPDATE events SET parsed_data = $2::jsonb WHERE event_id = $1",
                uuid.UUID(EVT_A), json.dumps({"notes": "corrected"}),
            )
            assert status == "UPDATE 1", "Family A should update its own event"
            # Revert within the same tx so the shared fixture is undisturbed.
            await conn.execute(
                "UPDATE events SET parsed_data = $2::jsonb WHERE event_id = $1",
                uuid.UUID(EVT_A), json.dumps({"notes": "rls test"}),
            )
    finally:
        await conn.close()


async def test_family_a_cannot_delete_family_b_event():
    """A DELETE under Family A's context cannot remove Family B's event."""
    conn = await make_conn()
    try:
        async with conn.transaction():
            await set_rls(conn, FAM_A)
            status = await conn.execute(
                "DELETE FROM events WHERE event_id = $1", uuid.UUID(EVT_B)
            )
            assert status == "DELETE 0", "RLS must block cross-family DELETE"
        # EVT_B survives.
        row = await conn.fetchrow(
            "SELECT event_id FROM events WHERE event_id = $1", uuid.UUID(EVT_B)
        )
        assert row is not None, "Family B's event must survive A's delete attempt"
    finally:
        await conn.close()
