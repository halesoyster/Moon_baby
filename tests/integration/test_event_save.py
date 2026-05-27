"""
Integration test — events extracted from a webhook turn land in the events
table under the correct family_id and parsed_data shape.

Skipped unless SUPABASE_DB_URL is configured (see tests/integration/conftest.py).
The Haiku call is mocked — we are testing the wiring between extract_event(),
save_event(), and the events table under RLS, not the LLM itself.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from api import event_extractor as ee
from api.db import save_event

pytestmark = pytest.mark.asyncio


def _fake_haiku(text: str):
    """Minimal duck type matching anthropic.types.Message."""
    class _B:
        def __init__(self, t): self.text = t
    class _R:
        def __init__(self, t): self.content = [_B(t)]
    return _R(text)


async def test_extracted_feed_lands_in_events_under_rls(db_conn, test_family, monkeypatch):
    """
    Happy path: caregiver says "she nursed for 15 min on the right", the
    extractor returns an ExtractedEvent, save_event() writes the row under
    RLS, and the row is queryable for the same family.
    """
    fid, mid = test_family["family_id"], test_family["member_id"]

    response_json = (
        '{"event_type":"feed","event_timestamp":"2026-05-27T11:55:00Z",'
        '"parsed_data":{"method":"breast","side":"right",'
        '"duration_minutes":15,"volume_oz":null,"notes":null}}'
    )

    monkeypatch.setenv("CLAUDE_API_KEY", "stub-for-integration-test")
    ee._client = None  # force re-init under the stub key

    client = ee._get_client()
    monkeypatch.setattr(
        client.messages, "create",
        lambda **kwargs: _fake_haiku(response_json),
    )

    user_text = "she just nursed on the right side for 15 minutes"
    extracted = await ee.extract_event(
        user_message=user_text,
        agent_reply="Got it — right, 15 min, logged.",
        baby_name="IntTestBaby",
        now=datetime(2026, 5, 27, 12, 0, tzinfo=timezone.utc),
    )
    assert extracted is not None

    # Write under RLS, the same way the webhook does.
    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        event_id = await save_event(
            family_id=fid,
            logged_by_member_id=mid,
            event_type=extracted.event_type,
            event_timestamp=extracted.event_timestamp,
            parsed_data=extracted.parsed_data,
            raw_transcript=user_text,
            conn=db_conn,
        )
        assert event_id  # non-empty UUID string

        # Verify the row is visible under the same RLS context
        row = await db_conn.fetchrow(
            """
            SELECT family_id, logged_by_member_id, event_type,
                   event_timestamp, parsed_data, raw_transcript
              FROM events
             WHERE event_id = $1
            """,
            uuid.UUID(event_id),
        )
        assert row is not None
        assert str(row["family_id"]) == fid
        assert str(row["logged_by_member_id"]) == mid
        assert row["event_type"] == "feed"
        assert row["raw_transcript"] == user_text

        parsed = row["parsed_data"]
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        assert parsed["method"] == "breast"
        assert parsed["side"] == "right"
        assert parsed["duration_minutes"] == 15
