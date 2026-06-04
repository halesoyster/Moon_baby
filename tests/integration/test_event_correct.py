"""
Integration tests for the event-correction primitive (api.db.update_event /
delete_event) — the backend behind write-then-fix corrections.

Skipped unless SUPABASE_DB_URL is configured (see tests/integration/conftest.py).
Cross-family isolation for this write path is proven in tests/test_rls.py; here
we verify function behaviour: partial update, before/after audit row, delete +
audit, and that an unknown event_id is a safe no-op (returns None).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest

from api.db import delete_event, update_event

pytestmark = pytest.mark.asyncio


async def _set_rls(conn, family_id):
    """Mirror api/middleware.py:set_rls_context — must be inside a transaction."""
    await conn.execute("SELECT set_config('app.current_family_id', $1, TRUE)", family_id)
    await conn.execute("SET LOCAL ROLE moon_baby_app")


async def _seed_feed(conn, family_id, member_id, *, volume_oz=3.0, ts=None):
    """Insert a bottle feed as admin (BYPASSRLS). Returns (event_id, ts)."""
    ts = ts or datetime(2026, 6, 1, 18, 30, tzinfo=timezone.utc)
    event_id = str(uuid.uuid4())
    await conn.execute(
        """
        INSERT INTO events
            (event_id, family_id, logged_by_member_id, event_type,
             event_timestamp, parsed_data, created_at)
        VALUES ($1, $2, $3, 'feed', $4, $5::jsonb, $4)
        """,
        uuid.UUID(event_id), uuid.UUID(family_id), uuid.UUID(member_id),
        ts, json.dumps({"method": "bottle", "volume_oz": volume_oz}),
    )
    return event_id, ts


async def test_update_event_corrects_field_and_writes_audit(db_conn, test_family):
    fid, mid = test_family["family_id"], test_family["member_id"]
    evt_id, _ = await _seed_feed(db_conn, fid, mid, volume_oz=3.0)

    async with db_conn.transaction():
        await _set_rls(db_conn, fid)
        result = await update_event(
            event_id=evt_id, family_id=fid, conn=db_conn, member_id=mid,
            parsed_data={"method": "bottle", "volume_oz": 4.0},
        )

    assert result is not None
    assert result["event_id"] == evt_id
    assert result["parsed_data"]["volume_oz"] == 4.0

    # Persisted (read back as admin / BYPASSRLS).
    row = await db_conn.fetchrow(
        "SELECT parsed_data FROM events WHERE event_id = $1", uuid.UUID(evt_id)
    )
    parsed = row["parsed_data"]
    if isinstance(parsed, str):
        parsed = json.loads(parsed)
    assert parsed["volume_oz"] == 4.0

    # Before/after audit row.
    audit = await db_conn.fetchrow(
        """
        SELECT old_value, new_value, member_id FROM audit_log
         WHERE family_id = $1 AND action = 'event_corrected'
         ORDER BY created_at DESC LIMIT 1
        """,
        uuid.UUID(fid),
    )
    assert audit is not None
    assert json.loads(audit["old_value"])["parsed_data"]["volume_oz"] == 3.0
    assert json.loads(audit["new_value"])["parsed_data"]["volume_oz"] == 4.0
    assert str(audit["member_id"]) == mid


async def test_update_event_partial_preserves_other_fields(db_conn, test_family):
    fid, mid = test_family["family_id"], test_family["member_id"]
    evt_id, _ = await _seed_feed(db_conn, fid, mid, volume_oz=3.0)
    new_ts = datetime(2026, 6, 1, 18, 45, tzinfo=timezone.utc)

    async with db_conn.transaction():
        await _set_rls(db_conn, fid)
        result = await update_event(
            event_id=evt_id, family_id=fid, conn=db_conn, member_id=mid,
            event_timestamp=new_ts,  # change ONLY the time
        )

    assert result is not None
    assert result["parsed_data"]["volume_oz"] == 3.0  # untouched
    ts_utc = result["event_timestamp"].astimezone(timezone.utc)
    assert (ts_utc.hour, ts_utc.minute) == (18, 45)


async def test_delete_event_removes_and_audits(db_conn, test_family):
    fid, mid = test_family["family_id"], test_family["member_id"]
    evt_id, _ = await _seed_feed(db_conn, fid, mid)

    async with db_conn.transaction():
        await _set_rls(db_conn, fid)
        result = await delete_event(
            event_id=evt_id, family_id=fid, conn=db_conn, member_id=mid
        )

    assert result is not None
    assert result["parsed_data"]["volume_oz"] == 3.0

    row = await db_conn.fetchrow(
        "SELECT event_id FROM events WHERE event_id = $1", uuid.UUID(evt_id)
    )
    assert row is None, "event should be gone after delete_event"

    audit = await db_conn.fetchrow(
        """
        SELECT old_value FROM audit_log
         WHERE family_id = $1 AND action = 'event_deleted'
         ORDER BY created_at DESC LIMIT 1
        """,
        uuid.UUID(fid),
    )
    assert audit is not None
    assert json.loads(audit["old_value"])["parsed_data"]["volume_oz"] == 3.0


async def test_update_unknown_event_is_safe_noop(db_conn, test_family):
    """An unknown event_id (or one belonging to another family) returns None."""
    fid = test_family["family_id"]
    async with db_conn.transaction():
        await _set_rls(db_conn, fid)
        result = await update_event(
            event_id=str(uuid.uuid4()), family_id=fid, conn=db_conn,
            parsed_data={"method": "bottle", "volume_oz": 9.0},
        )
    assert result is None
