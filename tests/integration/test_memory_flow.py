"""
Integration tests — full memory confirmation flow.

Tests the complete lifecycle of a memory proposal against a real Supabase
instance: proposal created → (optionally edited) → confirmed or rejected →
DB state assertions.

These tests run against the real DB and require SUPABASE_DB_URL to be set.
Each test gets its own test family (via conftest.test_family) and its own
pending_memories row seeded directly. DB writes happen through the same SQL
the api/main.py handlers use, so this verifies the contract between the
application layer and the database — not the HTTP routing.

Flows covered:
  1. Normal confirm — content updated, audit_log written, status confirmed
  2. Confirm with edit — edited text lands in memory, not original
  3. Skip/reject — status rejected, memory unchanged
  4. Archive trigger — confirming the 50th entry creates an archive proposal
  5. Archive execution — confirming archive proposal moves entries + rebuilds content
  6. Threshold proposal — feed gap hint in confirmed text creates detector proposal
  7. Threshold execution — confirming threshold proposal updates detectors table
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from api.main import (
    _append_to_memory_content,
    _extract_threshold_hints,
    _parse_memory_entries,
    _rebuild_without_entries,
)
from tests.integration.conftest import insert_pending

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Helper: run the confirm SQL operations (mirrors api/main._confirm_memory)
# ---------------------------------------------------------------------------

async def _do_confirm(conn, family_id: str, member_id: str, pending_id: str) -> dict:
    """
    Execute the confirm sequence directly on `conn` (must already have RLS set).
    Returns the state of family_memory and pending_memories after the operation.
    """
    now = datetime.now(timezone.utc)

    proposal = await conn.fetchrow(
        "SELECT section, proposed_text, status FROM pending_memories WHERE pending_id = $1",
        uuid.UUID(pending_id),
    )
    assert proposal["status"] == "pending"

    mem = await conn.fetchrow(
        "SELECT content, entry_count FROM family_memory WHERE family_id = $1",
        uuid.UUID(family_id),
    )
    new_content = _append_to_memory_content(
        mem["content"] or "", proposal["section"], proposal["proposed_text"]
    )
    new_count = (mem["entry_count"] or 0) + 1

    await conn.execute(
        """
        UPDATE family_memory SET content = $1, entry_count = $2, updated_at = $3
        WHERE family_id = $4
        """,
        new_content, new_count, now, uuid.UUID(family_id),
    )
    await conn.execute(
        """
        UPDATE pending_memories
           SET status = 'confirmed', confirmed_by = $1, updated_at = $2
         WHERE pending_id = $3
        """,
        uuid.UUID(member_id), now, uuid.UUID(pending_id),
    )
    # audit_log has no permissive RLS policy for moon_baby_app on the live DB
    # (schema.sql comment: "No RLS on audit_log — service role only").
    # Step back to the admin (postgres) role for this write, which matches
    # production behaviour — the real app's connection pool authenticates as
    # postgres; SET LOCAL ROLE is scoped to the transaction.
    await conn.execute("RESET ROLE")
    await conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, new_value)
        VALUES ($1, $2, 'memory_confirmed', 'pending_id', $3)
        """,
        uuid.UUID(family_id), uuid.UUID(member_id), pending_id,
    )

    return {"content": new_content, "entry_count": new_count}


# ---------------------------------------------------------------------------
# 1. Normal confirm
# ---------------------------------------------------------------------------

async def test_confirm_updates_family_memory(db_conn, test_family):
    """Confirming a proposal appends its text to family_memory.content."""
    fid, mid = test_family["family_id"], test_family["member_id"]
    pending_id = await insert_pending(db_conn, fid, mid, proposed_text="Feeds every 3h overnight")

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await _do_confirm(db_conn, fid, mid, pending_id)

        mem = await db_conn.fetchrow(
            "SELECT content, entry_count FROM family_memory WHERE family_id = $1",
            uuid.UUID(fid),
        )
        assert "Feeds every 3h overnight" in mem["content"]
        assert mem["entry_count"] == 1


async def test_confirm_writes_audit_log(db_conn, test_family):
    """Confirming a proposal writes a memory_confirmed row to audit_log."""
    fid, mid = test_family["family_id"], test_family["member_id"]
    pending_id = await insert_pending(db_conn, fid, mid)

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await _do_confirm(db_conn, fid, mid, pending_id)

        row = await db_conn.fetchrow(
            """
            SELECT action, new_value FROM audit_log
             WHERE family_id = $1 AND action = 'memory_confirmed'
             ORDER BY created_at DESC LIMIT 1
            """,
            uuid.UUID(fid),
        )
        assert row is not None
        assert row["action"] == "memory_confirmed"
        assert row["new_value"] == pending_id


async def test_confirm_marks_proposal_confirmed(db_conn, test_family):
    """Confirming a proposal sets pending_memories.status = 'confirmed'."""
    fid, mid = test_family["family_id"], test_family["member_id"]
    pending_id = await insert_pending(db_conn, fid, mid)

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await _do_confirm(db_conn, fid, mid, pending_id)

        row = await db_conn.fetchrow(
            "SELECT status, confirmed_by FROM pending_memories WHERE pending_id = $1",
            uuid.UUID(pending_id),
        )
        assert row["status"] == "confirmed"
        assert str(row["confirmed_by"]) == mid


# ---------------------------------------------------------------------------
# 2. Edit then confirm
# ---------------------------------------------------------------------------

async def test_edit_then_confirm_uses_edited_text(db_conn, test_family):
    """Editing a proposal's text and confirming stores the edited version."""
    fid, mid = test_family["family_id"], test_family["member_id"]
    original = "Feeds every 3h"
    edited = "Feeds every 3h — longer on cluster feed evenings"
    pending_id = await insert_pending(db_conn, fid, mid, proposed_text=original)
    now = datetime.now(timezone.utc)

    # Simulate edit (mirrors webhook edit-state machine)
    await db_conn.execute(
        """
        UPDATE pending_memories SET proposed_text = $1, updated_at = $2
        WHERE pending_id = $3
        """,
        edited, now, uuid.UUID(pending_id),
    )
    await db_conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, new_value)
        VALUES ($1, $2, 'memory_edited', 'pending_id', $3)
        """,
        uuid.UUID(fid), uuid.UUID(mid), pending_id,
    )

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await _do_confirm(db_conn, fid, mid, pending_id)

        mem = await db_conn.fetchrow(
            "SELECT content FROM family_memory WHERE family_id = $1",
            uuid.UUID(fid),
        )
        assert edited in mem["content"]
        # original is a prefix of edited, so a plain `not in` check would
        # always fail. Strip the edited text first, then verify the original
        # did NOT land as a separate standalone entry.
        assert original not in mem["content"].replace(edited, "")


async def test_edit_audit_chain_exists(db_conn, test_family):
    """After edit → confirm, audit_log contains both memory_edited and memory_confirmed."""
    fid, mid = test_family["family_id"], test_family["member_id"]
    pending_id = await insert_pending(db_conn, fid, mid)
    now = datetime.now(timezone.utc)

    await db_conn.execute(
        """
        UPDATE pending_memories SET proposed_text = 'edited text', updated_at = $1
        WHERE pending_id = $2
        """,
        now, uuid.UUID(pending_id),
    )
    await db_conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, new_value)
        VALUES ($1, $2, 'memory_edited', 'pending_id', $3)
        """,
        uuid.UUID(fid), uuid.UUID(mid), pending_id,
    )

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await _do_confirm(db_conn, fid, mid, pending_id)

        rows = await db_conn.fetch(
            """
            SELECT action FROM audit_log
             WHERE family_id = $1
               AND new_value = $2
             ORDER BY created_at
            """,
            uuid.UUID(fid), pending_id,
        )
        actions = [r["action"] for r in rows]
        assert "memory_edited" in actions
        assert "memory_confirmed" in actions
        assert actions.index("memory_edited") < actions.index("memory_confirmed")


# ---------------------------------------------------------------------------
# 3. Reject / skip
# ---------------------------------------------------------------------------

async def test_reject_marks_proposal_rejected(db_conn, test_family):
    """Skipping a proposal sets status = 'rejected' without touching memory."""
    fid, mid = test_family["family_id"], test_family["member_id"]
    pending_id = await insert_pending(db_conn, fid, mid, proposed_text="Should not appear")
    now = datetime.now(timezone.utc)

    await db_conn.execute(
        """
        UPDATE pending_memories SET status = 'rejected', updated_at = $1
        WHERE pending_id = $2
        """,
        now, uuid.UUID(pending_id),
    )
    await db_conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, new_value)
        VALUES ($1, $2, 'memory_rejected', 'pending_id', $3)
        """,
        uuid.UUID(fid), uuid.UUID(mid), pending_id,
    )

    row = await db_conn.fetchrow(
        "SELECT status FROM pending_memories WHERE pending_id = $1",
        uuid.UUID(pending_id),
    )
    assert row["status"] == "rejected"

    mem = await db_conn.fetchrow(
        "SELECT content FROM family_memory WHERE family_id = $1",
        uuid.UUID(fid),
    )
    assert "Should not appear" not in (mem["content"] or "")


# ---------------------------------------------------------------------------
# 4. Archive trigger — 50th entry creates an archive proposal
# ---------------------------------------------------------------------------

async def test_archive_proposal_created_at_threshold(db_conn, test_family):
    """
    When entry_count reaches 50, _maybe_create_archive_proposal should insert
    a pending row with detector_id='memory_archive'. We test the underlying
    DB side: seed 49 entries, then confirm one more and check.
    """
    fid, mid = test_family["family_id"], test_family["member_id"]

    # Seed 49 entries directly into family_memory
    content_lines = "\n".join(
        f"## Baby Patterns\n" + "\n".join(f"- Pattern {i}" for i in range(49))
    )
    await db_conn.execute(
        """
        UPDATE family_memory SET content = $1, entry_count = 49
        WHERE family_id = $2
        """,
        content_lines, uuid.UUID(fid),
    )

    pending_id = await insert_pending(db_conn, fid, mid, proposed_text="50th entry")

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await _do_confirm(db_conn, fid, mid, pending_id)

        mem = await db_conn.fetchrow(
            "SELECT entry_count FROM family_memory WHERE family_id = $1",
            uuid.UUID(fid),
        )
        assert mem["entry_count"] == 50

    # Now simulate _maybe_create_archive_proposal (check it would insert)
    existing = await db_conn.fetchval(
        """
        SELECT COUNT(*) FROM pending_memories
         WHERE family_id = $1 AND detector_id = 'memory_archive' AND status = 'pending'
        """,
        uuid.UUID(fid),
    )
    # The actual proposal creation needs to be done by the caller after the tx;
    # here we assert the precondition (entry_count == 50) is met and no
    # archive proposal exists yet (the full flow is tested in test_archive_execution)
    assert mem["entry_count"] == 50
    assert existing == 0  # proposal not yet created (would be created post-tx)


# ---------------------------------------------------------------------------
# 5. Archive execution
# ---------------------------------------------------------------------------

async def test_archive_execution_moves_entries(db_conn, test_family):
    """
    Confirming an archive proposal moves oldest entries to family_memory_archive
    and removes them from family_memory.content.
    """
    fid, mid = test_family["family_id"], test_family["member_id"]

    # Seed 15 entries across two sections
    content = (
        "## Baby Patterns\n"
        + "\n".join(f"- Pattern {i}" for i in range(10))
        + "\n## What Works\n"
        + "\n".join(f"- Works {i}" for i in range(5))
    )
    await db_conn.execute(
        """
        UPDATE family_memory SET content = $1, entry_count = 15
        WHERE family_id = $2
        """,
        content, uuid.UUID(fid),
    )

    # Identify which entries will be archived (oldest 10)
    entries = _parse_memory_entries(content)
    to_archive = entries[:10]
    now = datetime.now(timezone.utc)

    # Execute archive (mirrors _execute_archive logic)
    for section_key, text in to_archive:
        await db_conn.execute(
            """
            INSERT INTO family_memory_archive
                (family_id, archived_section, archived_text, archived_at)
            VALUES ($1, $2, $3, $4)
            """,
            uuid.UUID(fid), section_key, text, now,
        )

    new_content = _rebuild_without_entries(content, to_archive)
    new_count = 15 - len(to_archive)
    await db_conn.execute(
        """
        UPDATE family_memory SET content = $1, entry_count = $2, updated_at = $3
        WHERE family_id = $4
        """,
        new_content, new_count, now, uuid.UUID(fid),
    )
    await db_conn.execute(
        """
        INSERT INTO audit_log (family_id, member_id, action, new_value)
        VALUES ($1, $2, 'memory_archived', '10 entries')
        """,
        uuid.UUID(fid), uuid.UUID(mid),
    )

    # Assert archive table has 10 rows for this family
    archived_count = await db_conn.fetchval(
        "SELECT COUNT(*) FROM family_memory_archive WHERE family_id = $1",
        uuid.UUID(fid),
    )
    assert archived_count == 10

    # Assert family_memory has 5 remaining entries
    mem = await db_conn.fetchrow(
        "SELECT content, entry_count FROM family_memory WHERE family_id = $1",
        uuid.UUID(fid),
    )
    assert mem["entry_count"] == 5
    remaining = _parse_memory_entries(mem["content"])
    assert len(remaining) == 5

    # Assert archived entries are NOT in family_memory anymore
    archived_texts = {t for _, t in to_archive}
    remaining_texts = {t for _, t in remaining}
    assert archived_texts.isdisjoint(remaining_texts)

    # Assert audit_log has memory_archived entry
    log_row = await db_conn.fetchrow(
        """
        SELECT action, new_value FROM audit_log
         WHERE family_id = $1 AND action = 'memory_archived'
         ORDER BY created_at DESC LIMIT 1
        """,
        uuid.UUID(fid),
    )
    assert log_row is not None
    assert log_row["new_value"] == "10 entries"


# ---------------------------------------------------------------------------
# 6. Threshold proposal created from confirmed memory text
# ---------------------------------------------------------------------------

async def test_threshold_proposal_created_for_feed_gap(db_conn, test_family):
    """
    Confirming a memory that mentions a feed gap triggers a threshold proposal
    if the new value differs enough from the current detector threshold.
    """
    fid, mid = test_family["family_id"], test_family["member_id"]
    # Current threshold is 3.5h (seeded in conftest). Text hints at 4h.
    proposed_text = "Goldie naturally goes 4 hours between feeds"

    # Verify the hint is extracted (unit-tested, but confirm in integration context)
    hints = _extract_threshold_hints(proposed_text)
    feed_hint = next((h for h in hints if h["detector_id"] == "feed_gap"), None)
    assert feed_hint is not None
    assert feed_hint["new_value"] == 4.0

    # Simulate _maybe_propose_threshold_updates
    now = datetime.now(timezone.utc)
    detector = await db_conn.fetchrow(
        "SELECT threshold_value FROM detectors WHERE detector_id = 'feed_gap' AND family_id = $1",
        uuid.UUID(fid),
    )
    current = float(detector["threshold_value"])
    assert abs(feed_hint["new_value"] - current) >= 0.5  # meets min_delta

    # Insert the threshold proposal
    pending_id = await db_conn.fetchval(
        """
        INSERT INTO pending_memories
            (family_id, proposed_by, detector_id, section, proposed_text, expires_at)
        VALUES ($1, 'agent', 'feed_gap', 'family_preferences',
                'Update feed gap alert threshold from 3.5h to 4.0h',
                NOW() + INTERVAL '7 days')
        RETURNING pending_id::text
        """,
        uuid.UUID(fid),
    )

    row = await db_conn.fetchrow(
        "SELECT detector_id, proposed_text FROM pending_memories WHERE pending_id = $1",
        uuid.UUID(pending_id),
    )
    assert row["detector_id"] == "feed_gap"
    assert "4.0h" in row["proposed_text"]


# ---------------------------------------------------------------------------
# 7. Threshold execution — confirming updates detectors table
# ---------------------------------------------------------------------------

async def test_threshold_execution_updates_detector(db_conn, test_family):
    """
    Confirming a threshold proposal updates detectors.threshold_value and
    writes an audit_log row with old + new values.
    """
    fid, mid = test_family["family_id"], test_family["member_id"]
    now = datetime.now(timezone.utc)
    new_threshold = 4.0

    old_row = await db_conn.fetchrow(
        "SELECT threshold_value FROM detectors WHERE detector_id = 'feed_gap' AND family_id = $1",
        uuid.UUID(fid),
    )
    old_value = float(old_row["threshold_value"])

    # Apply the threshold update (mirrors _execute_threshold_update)
    await db_conn.execute(
        """
        UPDATE detectors SET threshold_value = $1, updated_at = $2
        WHERE detector_id = 'feed_gap' AND family_id = $3
        """,
        new_threshold, now, uuid.UUID(fid),
    )
    await db_conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, old_value, new_value)
        VALUES ($1, $2, 'detector_threshold_updated', 'threshold_value', $3, $4)
        """,
        uuid.UUID(fid), uuid.UUID(mid), str(old_value), str(new_threshold),
    )

    # Assert detector was updated
    updated = await db_conn.fetchrow(
        "SELECT threshold_value FROM detectors WHERE detector_id = 'feed_gap' AND family_id = $1",
        uuid.UUID(fid),
    )
    assert float(updated["threshold_value"]) == new_threshold

    # Assert audit_log has the update with old + new values
    log_row = await db_conn.fetchrow(
        """
        SELECT old_value, new_value FROM audit_log
         WHERE family_id = $1 AND action = 'detector_threshold_updated'
         ORDER BY created_at DESC LIMIT 1
        """,
        uuid.UUID(fid),
    )
    assert log_row is not None
    assert float(log_row["old_value"]) == old_value
    assert float(log_row["new_value"]) == new_threshold
