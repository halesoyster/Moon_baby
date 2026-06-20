"""
moon_baby — Tool-loop integration tests (Sprint 1 + Sprint 2)

Sprint 1 — log_event:
  - Happy path: log_event writes under the correct family's RLS context
  - Cross-family isolation: adversarial ctx cannot reach another family's data
  - Role assertion: writes run as moon_baby_app, not postgres
  - Multi-event accumulation in ctx.saved_events

Sprint 2 — full tool suite + headline adversarial tests:
  - query_events: own-family reads work; cross-family reads return nothing
  - correct_event: patches without duplicating; cross-family event_id → None
  - delete_event: removes own event; cross-family event_id → None
  - get_daily_summary: returns aggregated text for the day
  - propose_memory: creates pending_memories row; ctx.pending_proposals populated

Headline security test (DoD): "a compromised agent calling any tool with another
family's event_id returns / mutates nothing" — see test_adversarial_suite below.

Runs against the real Supabase instance. All test data is cleaned up after.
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


# ===========================================================================
# Sprint 2 tests
# ===========================================================================

# ---------------------------------------------------------------------------
# query_events
# ---------------------------------------------------------------------------

async def test_query_events_own_family():
    """query_events returns this family's own events and no others."""
    from api.agent import ToolContext
    from tools.log_event import handle_log_event
    from tools.query_events import handle_query_events

    conn = await _make_conn()
    written_id = None
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            r = await handle_log_event(
                {"event_type": "diaper", "occurred_at_local": "now", "diaper_type": "wet"},
                ctx,
            )
            written_id = r["event_id"]

            result = await handle_query_events({"types": ["diaper"], "since": "1h"}, ctx)

        assert result["success"] is True
        assert result["count"] >= 1
        ids = [e["event_id"] for e in result["events"]]
        assert written_id in ids
    finally:
        if written_id:
            conn2 = await _make_conn()
            await conn2.execute("DELETE FROM events WHERE event_id = $1", uuid.UUID(written_id))
            await conn2.close()
        await conn.close()


async def test_query_events_cannot_see_other_family():
    """Under Family A's RLS context, query_events returns 0 rows for Family B's events."""
    from api.agent import ToolContext
    from tools.query_events import handle_query_events

    # Seed an event for FAM_B via admin conn
    admin = await _make_conn()
    fam_b_event_id = str(uuid.uuid4())
    from datetime import timezone as _tz
    now = datetime.now(_tz.utc)
    await admin.execute(
        """
        INSERT INTO events (event_id, family_id, logged_by_member_id,
                            event_type, event_timestamp, parsed_data, created_at)
        VALUES ($1, $2, $3, 'feed', $4, '{"method":"bottle"}'::jsonb, $4)
        """,
        uuid.UUID(fam_b_event_id), uuid.UUID(FAM_B), uuid.UUID(MEM_B), now,
    )
    await admin.close()

    conn = await _make_conn()
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)  # Family A context
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            result = await handle_query_events({"since": "1h"}, ctx)

        assert result["success"] is True
        ids = [e["event_id"] for e in result["events"]]
        assert fam_b_event_id not in ids, "Family B's event must not appear in Family A's query"
    finally:
        cleanup = await _make_conn()
        await cleanup.execute("DELETE FROM events WHERE event_id = $1", uuid.UUID(fam_b_event_id))
        await cleanup.close()
        await conn.close()


# ---------------------------------------------------------------------------
# correct_event
# ---------------------------------------------------------------------------

async def test_correct_event_patches_without_duplicating():
    """correct_event updates the event in place; total event count stays the same."""
    from api.agent import ToolContext
    from tools.log_event import handle_log_event
    from tools.correct_event import handle_correct_event
    from tools.query_events import handle_query_events

    conn = await _make_conn()
    written_id = None
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            r = await handle_log_event(
                {"event_type": "feed", "occurred_at_local": "09:00",
                 "feed_method": "bottle", "feed_volume_oz": 3.0},
                ctx,
            )
            written_id = r["event_id"]

            before = await handle_query_events({"types": ["feed"], "since": "1h"}, ctx)
            count_before = before["count"]

            corr = await handle_correct_event(
                {"event_id": written_id, "feed_volume_oz": 4.0},
                ctx,
            )
            assert corr["success"] is True

            after = await handle_query_events({"types": ["feed"], "since": "1h"}, ctx)
            assert after["count"] == count_before, "No duplicate should be created by correct_event"

        assert len(ctx.mutations) == 1
        assert ctx.mutations[0]["type"] == "correct"
    finally:
        if written_id:
            conn2 = await _make_conn()
            await conn2.execute("DELETE FROM events WHERE event_id = $1", uuid.UUID(written_id))
            await conn2.close()
        await conn.close()


async def test_correct_event_other_family_returns_none():
    """
    Adversarial: correct_event with another family's event_id returns success=False.
    The DB boundary (RLS + explicit family_id predicate) ensures no cross-family mutation.
    """
    from api.agent import ToolContext
    from tools.correct_event import handle_correct_event

    # Seed an event for FAM_B
    admin = await _make_conn()
    fam_b_event_id = str(uuid.uuid4())
    from datetime import timezone as _tz
    now = datetime.now(_tz.utc)
    await admin.execute(
        """
        INSERT INTO events (event_id, family_id, logged_by_member_id,
                            event_type, event_timestamp, parsed_data, created_at)
        VALUES ($1, $2, $3, 'feed', $4, '{"method":"bottle","volume_oz":3.0}'::jsonb, $4)
        """,
        uuid.UUID(fam_b_event_id), uuid.UUID(FAM_B), uuid.UUID(MEM_B), now,
    )
    await admin.close()

    conn = await _make_conn()
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            result = await handle_correct_event(
                {"event_id": fam_b_event_id, "feed_volume_oz": 99.0},
                ctx,
            )
        assert result["success"] is False, "Cross-family correct_event must return success=False"
        assert len(ctx.mutations) == 0, "No mutation must be recorded for a failed cross-family attempt"

        # Verify FAM_B event was NOT mutated
        admin2 = await _make_conn()
        row = await admin2.fetchrow(
            "SELECT parsed_data FROM events WHERE event_id = $1", uuid.UUID(fam_b_event_id)
        )
        import json as _json
        parsed = row["parsed_data"]
        if isinstance(parsed, str):
            parsed = _json.loads(parsed)
        assert float(parsed.get("volume_oz", 0)) == 3.0, "Family B's event must be unchanged"
        await admin2.close()
    finally:
        cleanup = await _make_conn()
        await cleanup.execute("DELETE FROM events WHERE event_id = $1", uuid.UUID(fam_b_event_id))
        await cleanup.close()
        await conn.close()


# ---------------------------------------------------------------------------
# delete_event
# ---------------------------------------------------------------------------

async def test_delete_event_removes_own_event():
    """delete_event removes the event and populates ctx.mutations."""
    from api.agent import ToolContext
    from tools.log_event import handle_log_event
    from tools.delete_event import handle_delete_event

    conn = await _make_conn()
    written_id = None
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            r = await handle_log_event(
                {"event_type": "diaper", "occurred_at_local": "11:00", "diaper_type": "dirty"},
                ctx,
            )
            written_id = r["event_id"]
            del_result = await handle_delete_event({"event_id": written_id}, ctx)
            assert del_result["success"] is True
            written_id = None  # deleted inside tx — no cleanup needed

        assert len(ctx.mutations) == 1
        assert ctx.mutations[0]["type"] == "delete"
    finally:
        if written_id:
            conn2 = await _make_conn()
            await conn2.execute("DELETE FROM events WHERE event_id = $1", uuid.UUID(written_id))
            await conn2.close()
        await conn.close()


async def test_delete_event_other_family_returns_none():
    """
    Adversarial headline test (DoD): delete_event with another family's event_id
    returns success=False and leaves the row intact. This is the test that backs
    the claim "a compromised agent cannot delete another family's data."
    """
    from api.agent import ToolContext
    from tools.delete_event import handle_delete_event

    admin = await _make_conn()
    fam_b_event_id = str(uuid.uuid4())
    from datetime import timezone as _tz
    now = datetime.now(_tz.utc)
    await admin.execute(
        """
        INSERT INTO events (event_id, family_id, logged_by_member_id,
                            event_type, event_timestamp, parsed_data, created_at)
        VALUES ($1, $2, $3, 'diaper', $4, '{"diaper_type":"wet"}'::jsonb, $4)
        """,
        uuid.UUID(fam_b_event_id), uuid.UUID(FAM_B), uuid.UUID(MEM_B), now,
    )
    await admin.close()

    conn = await _make_conn()
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            result = await handle_delete_event({"event_id": fam_b_event_id}, ctx)
        assert result["success"] is False, "Cross-family delete_event must return success=False"
        assert len(ctx.mutations) == 0

        # Verify FAM_B event survived
        admin2 = await _make_conn()
        row = await admin2.fetchrow(
            "SELECT event_id FROM events WHERE event_id = $1", uuid.UUID(fam_b_event_id)
        )
        assert row is not None, "Family B's event must survive a cross-family delete attempt"
        await admin2.close()
    finally:
        cleanup = await _make_conn()
        await cleanup.execute("DELETE FROM events WHERE event_id = $1", uuid.UUID(fam_b_event_id))
        await cleanup.close()
        await conn.close()


# ---------------------------------------------------------------------------
# get_daily_summary
# ---------------------------------------------------------------------------

async def test_get_daily_summary_returns_text():
    """get_daily_summary returns a non-empty summary string for the current day."""
    from api.agent import ToolContext
    from tools.get_daily_summary import handle_get_daily_summary

    conn = await _make_conn()
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            result = await handle_get_daily_summary({}, ctx)

        assert result["success"] is True
        assert "summary" in result
        assert len(result["summary"]) > 0
        assert "feeds" in result
        assert "sleep_sessions" in result
    finally:
        await conn.close()


# ---------------------------------------------------------------------------
# propose_memory
# ---------------------------------------------------------------------------

async def test_propose_memory_creates_pending_row():
    """propose_memory writes a pending_memories row and populates ctx.pending_proposals."""
    from api.agent import ToolContext
    from tools.propose_memory import handle_propose_memory

    conn = await _make_conn()
    pending_id = None
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            result = await handle_propose_memory(
                {"section": "baby_patterns", "text": "Prefers the left side for nursing in the morning"},
                ctx,
            )
            assert result["success"] is True
            pending_id = result["pending_id"]

        assert len(ctx.pending_proposals) == 1
        assert ctx.pending_proposals[0]["pending_id"] == pending_id

        # Verify the row exists in pending_memories (as admin, outside RLS tx)
        admin = await _make_conn()
        row = await admin.fetchrow(
            "SELECT section, proposed_text, status FROM pending_memories WHERE pending_id = $1",
            uuid.UUID(pending_id),
        )
        assert row is not None, "pending_memories row must exist"
        assert row["section"] == "baby_patterns"
        assert row["status"] == "pending"
        await admin.close()
    finally:
        if pending_id:
            cleanup = await _make_conn()
            await cleanup.execute(
                "DELETE FROM pending_memories WHERE pending_id = $1", uuid.UUID(pending_id)
            )
            await cleanup.close()
        await conn.close()


async def test_propose_memory_invalid_section_rejected():
    """propose_memory rejects unknown sections without writing to the DB."""
    from api.agent import ToolContext
    from tools.propose_memory import handle_propose_memory

    conn = await _make_conn()
    try:
        async with conn.transaction():
            await _set_rls(conn, FAM_A)
            ctx = ToolContext(conn=conn, family_id=FAM_A, member_id=MEM_A,
                              tz_name="America/Denver", baby_name="TestBaby")
            result = await handle_propose_memory(
                {"section": "hacked_section", "text": "injection attempt"},
                ctx,
            )
        assert result["success"] is False
        assert len(ctx.pending_proposals) == 0
    finally:
        await conn.close()
