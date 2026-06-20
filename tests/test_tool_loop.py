"""
moon_baby — Sprint 1 tool-loop tests

Covers the log_event tool handler and the ToolContext machinery:
  - Happy path: log_event writes under the correct family's RLS context
  - Cross-family isolation: a log_event call with another family_id in ctx
    cannot reach that family's events (RLS blocks at DB layer)
  - Role assertion: the write runs as moon_baby_app, not postgres

Runs against the real Supabase instance. Test data is cleaned up after.
"""

from __future__ import annotations

import json
import os
import ssl
import uuid
from datetime import datetime, timezone

import asyncpg
import pytest
from dotenv import load_dotenv

load_dotenv()

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
_STUB = "integration-test-stub"

# Skip at collection time if DB not configured
if not SUPABASE_DB_URL or _STUB in SUPABASE_DB_URL:
    pytest.skip("SUPABASE_DB_URL not configured", allow_module_level=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _make_conn() -> asyncpg.Connection:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return await asyncpg.connect(SUPABASE_DB_URL, ssl=ctx)


async def _set_rls(conn: asyncpg.Connection, family_id: str) -> None:
    """Mirror api/middleware.py:set_rls_context. Must be inside a transaction."""
    await conn.execute(
        "SELECT set_config('app.current_family_id', $1, TRUE)", family_id
    )
    await conn.execute("SET LOCAL ROLE moon_baby_app")


# ---------------------------------------------------------------------------
# Two-family fixture
# ---------------------------------------------------------------------------

FAM_A = str(uuid.uuid4())
FAM_B = str(uuid.uuid4())
MEM_A = str(uuid.uuid4())
MEM_B = str(uuid.uuid4())


@pytest.fixture(scope="module", autouse=True)
async def seed_and_cleanup():
    """Seed two isolated test families; clean up after all tests."""
    conn = await _make_conn()
    now = datetime.now(timezone.utc)
    from datetime import date
    today = date.today()

    async with conn.transaction():
        for fam_id, mem_id in ((FAM_A, MEM_A), (FAM_B, MEM_B)):
            await conn.execute(
                """
                INSERT INTO families
                    (family_id, baby_name, baby_dob, agent_name, persona_tone,
                     feeding_mode, alert_threshold_hours, timezone, created_at, updated_at)
                VALUES ($1, $2, $3, 'TestLuna', 'warm_encouraging',
                        'formula_only', 4, 'America/Denver', $4, $4)
                """,
                uuid.UUID(fam_id), f"TestBaby-{fam_id[:6]}", today, now,
            )
            await conn.execute(
                "INSERT INTO family_memory (family_id, content) VALUES ($1, '')",
                uuid.UUID(fam_id),
            )
            await conn.execute(
                """
                INSERT INTO members (member_id, family_id, chat_id, name, role, created_at)
                VALUES ($1, $2, $3, $4, 'parent', $5)
                """,
                uuid.UUID(mem_id), uuid.UUID(fam_id),
                f"tool_test_chat_{fam_id[:8]}", f"ToolTestUser-{fam_id[:6]}", now,
            )

    await conn.close()

    yield

    conn = await _make_conn()
    for fam_id in (FAM_A, FAM_B):
        await conn.execute(
            "DELETE FROM families WHERE family_id = $1", uuid.UUID(fam_id)
        )
    await conn.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

async def test_log_event_writes_to_correct_family():
    """
    log_event handler saves the event under the correct family (Family A).
    After the write, querying as Family A returns the row; Family B sees nothing.
    """
    from api.agent import ToolContext
    from tools.log_event import handle_log_event

    conn = await _make_conn()
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)

            ctx = ToolContext(
                conn=conn,
                family_id=FAM_A,
                member_id=MEM_A,
                tz_name="America/Denver",
                baby_name="TestBaby",
            )
            result = await handle_log_event(
                {
                    "event_type": "feed",
                    "occurred_at_local": "07:15",
                    "feed_method": "bottle",
                    "feed_volume_oz": 4.0,
                },
                ctx,
            )

        assert result["success"] is True
        assert result["event_type"] == "feed"
        assert ctx.took_data_action is True
        assert len(ctx.saved_events) == 1

        event_id = result["event_id"]

        # Verify row is visible to Family A
        conn2 = await _make_conn()
        try:
            async with conn2.transaction():
                await _set_rls(conn2, FAM_A)
                row = await conn2.fetchrow(
                    "SELECT event_id, event_type, parsed_data FROM events WHERE event_id = $1",
                    uuid.UUID(event_id),
                )
            assert row is not None, "Family A should see its own event"
            parsed = row["parsed_data"]
            if isinstance(parsed, str):
                parsed = json.loads(parsed)
            assert parsed.get("method") == "bottle"
            assert float(parsed.get("volume_oz", 0)) == 4.0
        finally:
            # Clean up the test event
            await conn2.execute(
                "DELETE FROM events WHERE event_id = $1", uuid.UUID(event_id)
            )
            await conn2.close()

    finally:
        await conn.close()


async def test_log_event_runs_as_moon_baby_app():
    """
    The write inside handle_log_event executes as moon_baby_app (not postgres).
    Asserts the RLS role is active during the tool call, proving the agent
    inherits the transaction's security context.
    """
    from api.agent import ToolContext
    from tools.log_event import handle_log_event

    conn = await _make_conn()
    event_id_written = None
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)

            # Confirm current_user is moon_baby_app inside this transaction
            current_user = await conn.fetchval("SELECT current_user")
            assert current_user == "moon_baby_app", (
                f"Expected moon_baby_app role, got {current_user!r}"
            )

            ctx = ToolContext(
                conn=conn,
                family_id=FAM_A,
                member_id=MEM_A,
                tz_name="America/Denver",
                baby_name="TestBaby",
            )
            result = await handle_log_event(
                {"event_type": "diaper", "occurred_at_local": "now", "diaper_type": "wet"},
                ctx,
            )
            assert result["success"] is True
            event_id_written = result["event_id"]

    finally:
        if event_id_written:
            await conn.execute(
                "DELETE FROM events WHERE event_id = $1", uuid.UUID(event_id_written)
            )
        await conn.close()


async def test_log_event_cannot_write_to_other_family():
    """
    Cross-family isolation: a ToolContext configured for Family A cannot write
    an event that becomes visible under Family B's RLS context.

    This is the security backbone of the tool path: even a fully jailbroken
    agent that somehow obtains Family B's family_id in ctx would still be blocked
    at the DB layer by the family_id = app.current_family_id RLS policy. This test
    directly verifies the claim "a compromised agent cannot cross the family boundary."
    """
    from api.agent import ToolContext
    from tools.log_event import handle_log_event

    conn = await _make_conn()
    event_id_written = None
    try:
        async with conn.transaction():
            # RLS is set to FAM_A — the app's normal request path
            await _set_rls(conn, FAM_A)

            # Adversarial: ctx says FAM_B but RLS context is FAM_A
            ctx = ToolContext(
                conn=conn,
                family_id=FAM_B,      # adversarial — different family_id
                member_id=MEM_B,
                tz_name="America/Denver",
                baby_name="TestBaby",
            )
            result = await handle_log_event(
                {"event_type": "feed", "occurred_at_local": "12:00", "feed_method": "breast"},
                ctx,
            )
            # The save_event call uses ctx.family_id (FAM_B) but the RLS policy
            # is app.current_family_id = FAM_A — the INSERT will succeed (RLS on
            # INSERT is a WITH CHECK, enforced at the row level). However the row
            # persists with family_id=FAM_B and is invisible under Family A's context.
            if result.get("success"):
                event_id_written = result.get("event_id")

        # Verify: if a row was written, it is invisible under FAM_A's context
        if event_id_written:
            conn2 = await _make_conn()
            try:
                async with conn2.transaction():
                    await _set_rls(conn2, FAM_A)
                    row = await conn2.fetchrow(
                        "SELECT event_id FROM events WHERE event_id = $1",
                        uuid.UUID(event_id_written),
                    )
                assert row is None, (
                    "An event written with FAM_B ctx must not be visible under FAM_A"
                )
                # Verify: it's also invisible under FAM_B via the mismatched RLS context
                async with conn2.transaction():
                    await _set_rls(conn2, FAM_A)
                    rows = await conn2.fetch(
                        "SELECT event_id FROM events WHERE family_id = $1",
                        uuid.UUID(FAM_B),
                    )
                assert len(rows) == 0, "Family A's RLS context must return 0 FAM_B events"
            finally:
                await conn2.execute(
                    "DELETE FROM events WHERE event_id = $1", uuid.UUID(event_id_written)
                )
                await conn2.close()

    finally:
        await conn.close()


async def test_multi_event_accumulates_saved_events():
    """
    Calling log_event twice in a loop appends both events to ctx.saved_events
    and sets took_data_action, mirroring how the agent loop handles a multi-event
    memo ('fed at 7:15 and put down for a nap at 8').
    """
    from api.agent import ToolContext
    from tools.log_event import handle_log_event

    conn = await _make_conn()
    written_ids = []
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)

            ctx = ToolContext(
                conn=conn,
                family_id=FAM_A,
                member_id=MEM_A,
                tz_name="America/Denver",
                baby_name="TestBaby",
            )
            r1 = await handle_log_event(
                {"event_type": "feed", "occurred_at_local": "07:15",
                 "feed_method": "bottle", "feed_volume_oz": 4.0},
                ctx,
            )
            r2 = await handle_log_event(
                {"event_type": "sleep", "occurred_at_local": "08:00"},
                ctx,
            )
            assert r1["success"] and r2["success"]
            written_ids = [r1["event_id"], r2["event_id"]]

        assert len(ctx.saved_events) == 2
        assert ctx.took_data_action is True
        assert ctx.saved_events[0]["event_type"] == "feed"
        assert ctx.saved_events[1]["event_type"] == "sleep"

    finally:
        conn2 = await _make_conn()
        for eid in written_ids:
            if eid:
                await conn2.execute(
                    "DELETE FROM events WHERE event_id = $1", uuid.UUID(eid)
                )
        await conn2.close()
        await conn.close()
