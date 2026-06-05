"""
Unit tests for api/event_corrector.py — the write-then-fix resolver.

  1. Pre-filter (looks_like_correction) — pure function.
  2. resolve_correction() with the Haiku call monkeypatched — verifies the merge,
     validation, id-guarding, and the failure modes that must return None (so the
     turn safely falls through to normal logging).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from api import event_corrector as ec


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

FEED_ID = "11111111-1111-1111-1111-111111111111"
SLEEP_ID = "22222222-2222-2222-2222-222222222222"

RECENT = [
    {
        "event_id": FEED_ID,
        "event_type": "feed",
        "event_timestamp": datetime(2026, 6, 4, 18, 30, tzinfo=timezone.utc),
        "parsed_data": {"method": "bottle", "volume_oz": 3.0},
        "local_time": "Wed 12:30 PM",
    },
    {
        "event_id": SLEEP_ID,
        "event_type": "sleep",
        "event_timestamp": datetime(2026, 6, 4, 19, 15, tzinfo=timezone.utc),
        "parsed_data": {"duration_minutes": 45},
        "local_time": "Wed 1:15 PM",
    },
]


def _resp(text: str):
    class _B:
        def __init__(self, t): self.text = t
    class _R:
        def __init__(self, t): self.content = [_B(t)]
    return _R(text)


@pytest.fixture(autouse=True)
def _stub_key(monkeypatch):
    monkeypatch.setenv("CLAUDE_API_KEY", "stub-key-for-tests")
    ec._client = None
    yield
    ec._client = None


def _patch_haiku(monkeypatch, text: str) -> dict:
    """Patch the Haiku call to return `text`; returns a dict capturing the prompt."""
    captured: dict = {}

    def _create(**kwargs):
        captured["prompt"] = kwargs["messages"][0]["content"]
        return _resp(text)

    client = ec._get_client()
    monkeypatch.setattr(client.messages, "create", _create)
    return captured


# ---------------------------------------------------------------------------
# 1. Pre-filter
# ---------------------------------------------------------------------------

class TestLooksLikeCorrection:
    def test_actually(self):
        assert ec.looks_like_correction("actually that was 4 oz") is True

    def test_delete(self):
        assert ec.looks_like_correction("delete the 2pm feed") is True

    def test_change_the(self):
        assert ec.looks_like_correction("change the bottle to 4 oz") is True

    def test_wasnt(self):
        assert ec.looks_like_correction("that wasn't a feed") is True

    def test_normal_log_does_not_fire(self):
        assert ec.looks_like_correction("she had a 4 oz bottle") is False

    def test_question_does_not_fire(self):
        assert ec.looks_like_correction("when was the last feed?") is False

    def test_command_skipped(self):
        assert ec.looks_like_correction("/memory") is False

    def test_empty_skipped(self):
        assert ec.looks_like_correction("") is False
        assert ec.looks_like_correction("   ") is False


# ---------------------------------------------------------------------------
# 2. resolve_correction pipeline
# ---------------------------------------------------------------------------

class TestResolveCorrection:
    async def test_correct_volume_merges_and_preserves(self, monkeypatch):
        resp = json.dumps({
            "action": "correct", "event_id": FEED_ID,
            "changes": {"event_timestamp": None, "parsed_data": {"volume_oz": 4.0}},
        })
        _patch_haiku(monkeypatch, resp)
        corr = await ec.resolve_correction(
            user_message="actually that bottle was 4 oz", agent_reply="ok",
            recent_events=RECENT, tz_name="America/Denver",
        )
        assert corr is not None
        assert corr.action == "correct"
        assert corr.event_id == FEED_ID
        assert corr.event_type == "feed"
        assert corr.parsed_data["volume_oz"] == 4.0
        assert corr.parsed_data["method"] == "bottle"   # preserved via merge
        assert corr.event_timestamp is None

    async def test_correct_time_only(self, monkeypatch):
        resp = json.dumps({
            "action": "correct", "event_id": FEED_ID,
            "changes": {"event_timestamp": "2026-06-04T18:45:00Z", "parsed_data": None},
        })
        _patch_haiku(monkeypatch, resp)
        corr = await ec.resolve_correction(
            user_message="actually that feed was at 12:45", agent_reply="ok",
            recent_events=RECENT, tz_name="America/Denver",
        )
        assert corr is not None
        assert corr.event_timestamp is not None
        assert (corr.event_timestamp.hour, corr.event_timestamp.minute) == (18, 45)
        assert corr.parsed_data is None

    async def test_delete(self, monkeypatch):
        resp = json.dumps({"action": "delete", "event_id": SLEEP_ID, "changes": {}})
        _patch_haiku(monkeypatch, resp)
        corr = await ec.resolve_correction(
            user_message="delete that nap", agent_reply="ok", recent_events=RECENT,
        )
        assert corr is not None
        assert corr.action == "delete"
        assert corr.event_id == SLEEP_ID
        assert corr.event_type == "sleep"

    async def test_action_none_returns_none(self, monkeypatch):
        resp = json.dumps({"action": "none", "event_id": None, "changes": None})
        _patch_haiku(monkeypatch, resp)
        corr = await ec.resolve_correction(
            user_message="actually she seems hungry", agent_reply="ok", recent_events=RECENT,
        )
        assert corr is None

    async def test_unknown_event_id_returns_none(self, monkeypatch):
        resp = json.dumps({
            "action": "correct", "event_id": "99999999-9999-9999-9999-999999999999",
            "changes": {"parsed_data": {"volume_oz": 4.0}},
        })
        _patch_haiku(monkeypatch, resp)
        corr = await ec.resolve_correction(
            user_message="actually that was 4 oz", agent_reply="ok", recent_events=RECENT,
        )
        assert corr is None  # never trust an id outside the family's recent set

    async def test_invalid_merged_payload_returns_none(self, monkeypatch):
        resp = json.dumps({
            "action": "correct", "event_id": FEED_ID,
            "changes": {"parsed_data": {"method": "telepathy"}},
        })
        _patch_haiku(monkeypatch, resp)
        corr = await ec.resolve_correction(
            user_message="actually change the method", agent_reply="ok", recent_events=RECENT,
        )
        assert corr is None

    async def test_correct_with_no_changes_returns_none(self, monkeypatch):
        resp = json.dumps({
            "action": "correct", "event_id": FEED_ID,
            "changes": {"event_timestamp": None, "parsed_data": None},
        })
        _patch_haiku(monkeypatch, resp)
        corr = await ec.resolve_correction(
            user_message="actually fix that one", agent_reply="ok", recent_events=RECENT,
        )
        assert corr is None

    async def test_prefilter_skips_haiku(self, monkeypatch):
        called = {"n": 0}

        def _create(**kwargs):
            called["n"] += 1
            return _resp("{}")

        client = ec._get_client()
        monkeypatch.setattr(client.messages, "create", _create)
        corr = await ec.resolve_correction(
            user_message="she had a bottle", agent_reply="ok", recent_events=RECENT,
        )
        assert corr is None
        assert called["n"] == 0

    async def test_no_recent_events_skips_haiku(self, monkeypatch):
        called = {"n": 0}

        def _create(**kwargs):
            called["n"] += 1
            return _resp("{}")

        client = ec._get_client()
        monkeypatch.setattr(client.messages, "create", _create)
        corr = await ec.resolve_correction(
            user_message="actually that was 4 oz", agent_reply="ok", recent_events=[],
        )
        assert corr is None
        assert called["n"] == 0

    async def test_prompt_carries_ids_and_timezone(self, monkeypatch):
        captured = _patch_haiku(monkeypatch, json.dumps({"action": "none"}))
        await ec.resolve_correction(
            user_message="actually that was 4 oz", agent_reply="ok",
            recent_events=RECENT, tz_name="America/Denver",
        )
        p = captured["prompt"]
        assert FEED_ID in p and SLEEP_ID in p   # the model must see the real ids
        assert "America/Denver" in p

    async def test_api_error_returns_none(self, monkeypatch):
        def _create(**kwargs):
            raise RuntimeError("network down")

        client = ec._get_client()
        monkeypatch.setattr(client.messages, "create", _create)
        corr = await ec.resolve_correction(
            user_message="actually that was 4 oz", agent_reply="ok", recent_events=RECENT,
        )
        assert corr is None  # graceful — never raises
