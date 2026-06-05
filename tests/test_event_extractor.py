"""
Unit tests for api/event_extractor.py.

Three layers:
  1. Pure-function tests on the pre-filter heuristic (_likely_event).
  2. Validation tests on _validate_payload — no LLM, just JSON → Pydantic.
  3. End-to-end extract_event() tests with the Haiku call monkeypatched —
     verifies the prompt builds, the response parses, and the failure modes
     all return None instead of raising.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from api import event_extractor as ee


# ---------------------------------------------------------------------------
# 1. Pre-filter
# ---------------------------------------------------------------------------

class TestLikelyEvent:
    def test_obvious_feed_passes(self):
        assert ee._likely_event("she nursed for 15 minutes", "") is True

    def test_obvious_sleep_passes(self):
        assert ee._likely_event("down for a nap", "") is True

    def test_obvious_diaper_passes(self):
        assert ee._likely_event("wet diaper", "") is True

    def test_command_skipped(self):
        assert ee._likely_event("/memory", "") is False

    def test_command_with_arg_skipped(self):
        assert ee._likely_event("/start abc123", "") is False

    def test_empty_skipped(self):
        assert ee._likely_event("", "") is False
        assert ee._likely_event("   ", "") is False

    def test_short_skipped(self):
        # 'yes', 'ok' etc — too short to be an event log
        assert ee._likely_event("yes", "") is False
        assert ee._likely_event("ok", "") is False

    def test_question_without_keywords_skipped(self):
        assert ee._likely_event("good morning", "") is False
        assert ee._likely_event("what time is it?", "") is False

    def test_question_with_event_keyword_passes(self):
        # Conservative — Haiku will return event_type:null for questions
        assert ee._likely_event("when was the last feed?", "") is True

    def test_agent_reply_keyword_triggers(self):
        # Caregiver text vague, agent reply mentions feed — proceed
        assert ee._likely_event("done", "Got it — 15 min nursing on the right side logged") is True


# ---------------------------------------------------------------------------
# 2. _validate_payload — JSON dict → ExtractedEvent
# ---------------------------------------------------------------------------

NOW = datetime(2026, 5, 27, 12, 0, 0, tzinfo=timezone.utc)


class TestValidatePayload:
    def test_feed_breast_valid(self):
        payload = {
            "event_type": "feed",
            "event_timestamp": "2026-05-27T11:55:00Z",
            "parsed_data": {
                "method": "breast",
                "side": "right",
                "duration_minutes": 15,
                "volume_oz": None,
                "notes": None,
            },
        }
        out = ee._validate_payload(payload, NOW)
        assert out is not None
        assert out.event_type == "feed"
        assert out.parsed_data["method"] == "breast"
        assert out.parsed_data["side"] == "right"
        assert out.parsed_data["duration_minutes"] == 15
        assert out.event_timestamp.tzinfo is not None

    def test_feed_bottle_valid(self):
        payload = {
            "event_type": "feed",
            "event_timestamp": "2026-05-27T12:00:00+00:00",
            "parsed_data": {
                "method": "bottle",
                "volume_oz": 4.5,
            },
        }
        out = ee._validate_payload(payload, NOW)
        assert out is not None
        assert out.parsed_data["method"] == "bottle"
        assert out.parsed_data["volume_oz"] == 4.5

    def test_diaper_valid(self):
        payload = {
            "event_type": "diaper",
            "event_timestamp": "2026-05-27T12:00:00Z",
            "parsed_data": {"diaper_type": "wet"},
        }
        out = ee._validate_payload(payload, NOW)
        assert out is not None
        assert out.parsed_data["diaper_type"] == "wet"

    def test_sleep_with_only_duration_valid(self):
        # All sleep fields are optional — must not raise
        payload = {
            "event_type": "sleep",
            "event_timestamp": "2026-05-27T12:00:00Z",
            "parsed_data": {"duration_minutes": 45},
        }
        out = ee._validate_payload(payload, NOW)
        assert out is not None
        assert out.parsed_data["duration_minutes"] == 45

    def test_event_type_null_returns_none(self):
        # The "no event" escape hatch — silent
        assert ee._validate_payload({"event_type": None}, NOW) is None

    def test_unknown_event_type_returns_none(self):
        payload = {"event_type": "supplement", "parsed_data": {"kind": "vitamin_d"}}
        assert ee._validate_payload(payload, NOW) is None

    def test_missing_parsed_data_returns_none(self):
        payload = {"event_type": "feed"}
        assert ee._validate_payload(payload, NOW) is None

    def test_invalid_feed_method_returns_none(self):
        payload = {
            "event_type": "feed",
            "event_timestamp": "2026-05-27T12:00:00Z",
            "parsed_data": {"method": "telepathy"},
        }
        assert ee._validate_payload(payload, NOW) is None

    def test_invalid_diaper_type_returns_none(self):
        payload = {
            "event_type": "diaper",
            "event_timestamp": "2026-05-27T12:00:00Z",
            "parsed_data": {"diaper_type": "purple"},
        }
        assert ee._validate_payload(payload, NOW) is None

    def test_missing_timestamp_defaults_to_now(self):
        payload = {
            "event_type": "diaper",
            "parsed_data": {"diaper_type": "dirty"},
        }
        out = ee._validate_payload(payload, NOW)
        assert out is not None
        assert out.event_timestamp == NOW

    def test_garbage_timestamp_defaults_to_now(self):
        payload = {
            "event_type": "diaper",
            "event_timestamp": "yesterday-ish",
            "parsed_data": {"diaper_type": "wet"},
        }
        out = ee._validate_payload(payload, NOW)
        assert out is not None
        assert out.event_timestamp == NOW

    def test_non_dict_payload_returns_none(self):
        assert ee._validate_payload("not a dict", NOW) is None
        assert ee._validate_payload([], NOW) is None


# ---------------------------------------------------------------------------
# 3. extract_event — full pipeline with Haiku call mocked
# ---------------------------------------------------------------------------

def _haiku_response(text: str):
    """Build a fake anthropic response object — minimal duck type."""
    class _Block:
        def __init__(self, t): self.text = t
    class _Resp:
        def __init__(self, t): self.content = [_Block(t)]
    return _Resp(text)


@pytest.fixture(autouse=True)
def _stub_api_key(monkeypatch):
    """Module-level Anthropic client is lazy; clearing it between tests."""
    monkeypatch.setenv("CLAUDE_API_KEY", "stub-key-for-tests")
    ee._client = None
    yield
    ee._client = None


class TestExtractEventPipeline:
    async def test_skips_when_prefilter_rejects(self, monkeypatch):
        """No Haiku call should fire for an obvious non-event."""
        called = {"count": 0}

        def _fake_create(**kwargs):
            called["count"] += 1
            return _haiku_response("{}")

        # Force-build the client, then swap its messages.create.
        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_event(
            user_message="/memory",
            agent_reply="here's your memory",
            baby_name="Cleo",
        )
        assert out is None
        assert called["count"] == 0

    async def test_happy_path_feed(self, monkeypatch):
        response_json = (
            '{"event_type":"feed","event_timestamp":"2026-05-27T11:55:00Z",'
            '"parsed_data":{"method":"breast","side":"right",'
            '"duration_minutes":15,"volume_oz":null,"notes":null}}'
        )

        def _fake_create(**kwargs):
            return _haiku_response(response_json)

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_event(
            user_message="she just nursed on the right side for 15 minutes",
            agent_reply="Got it — 15 min on the right.",
            baby_name="Cleo",
            now=NOW,
        )
        assert out is not None
        assert out.event_type == "feed"
        assert out.parsed_data["side"] == "right"
        assert out.parsed_data["duration_minutes"] == 15

    async def test_handles_code_fenced_json(self, monkeypatch):
        """Haiku sometimes wraps in ```json ...``` even when told not to."""
        response = (
            "```json\n"
            '{"event_type":"diaper","event_timestamp":"2026-05-27T12:00:00Z",'
            '"parsed_data":{"diaper_type":"wet"}}\n'
            "```"
        )

        def _fake_create(**kwargs):
            return _haiku_response(response)

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_event(
            user_message="wet diaper just now",
            agent_reply="Logged a wet one.",
            baby_name="Cleo",
            now=NOW,
        )
        assert out is not None
        assert out.event_type == "diaper"
        assert out.parsed_data["diaper_type"] == "wet"

    async def test_event_type_null_returns_none(self, monkeypatch):
        def _fake_create(**kwargs):
            return _haiku_response('{"event_type": null}')

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_event(
            user_message="when was the last feed?",
            agent_reply="Looks like 2 hours ago.",
            baby_name="Cleo",
            now=NOW,
        )
        assert out is None

    async def test_garbage_response_returns_none(self, monkeypatch):
        def _fake_create(**kwargs):
            return _haiku_response("sorry, I cannot help with that.")

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_event(
            user_message="she nursed",
            agent_reply="ok",
            baby_name="Cleo",
            now=NOW,
        )
        assert out is None

    async def test_api_error_returns_none(self, monkeypatch):
        def _fake_create(**kwargs):
            raise RuntimeError("network down")

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_event(
            user_message="she nursed for 10 minutes",
            agent_reply="Got it.",
            baby_name="Cleo",
            now=NOW,
        )
        assert out is None  # graceful — never raises

    async def test_invalid_pydantic_returns_none(self, monkeypatch):
        # Haiku returns valid JSON with an invalid enum value
        response = (
            '{"event_type":"feed","event_timestamp":"2026-05-27T12:00:00Z",'
            '"parsed_data":{"method":"NOT_REAL"}}'
        )

        def _fake_create(**kwargs):
            return _haiku_response(response)

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_event(
            user_message="she had a feed",
            agent_reply="Got it.",
            baby_name="Cleo",
            now=NOW,
        )
        assert out is None


# ---------------------------------------------------------------------------
# 4. _coerce_payloads — array / object / prose-tolerant JSON extraction
# ---------------------------------------------------------------------------

class TestCoercePayloads:
    def test_array_of_two(self):
        out = ee._coerce_payloads('[{"event_type":"feed"},{"event_type":"sleep"}]')
        assert [p["event_type"] for p in out] == ["feed", "sleep"]

    def test_bare_object_back_compat(self):
        out = ee._coerce_payloads('{"event_type":"diaper"}')
        assert out == [{"event_type": "diaper"}]

    def test_empty_array(self):
        assert ee._coerce_payloads("[]") == []

    def test_null_sentinel_passes_through(self):
        # Validation (not coercion) is responsible for filtering this out.
        assert ee._coerce_payloads('{"event_type": null}') == [{"event_type": None}]

    def test_trailing_prose_after_array(self):
        # THE production bug: a valid array followed by Haiku's commentary used
        # to raise "Extra data" and drop every event. raw_decode must recover it.
        text = '[{"event_type":"feed"},{"event_type":"sleep"}]\n\nThis logs two events.'
        out = ee._coerce_payloads(text)
        assert [p["event_type"] for p in out] == ["feed", "sleep"]

    def test_trailing_prose_after_object(self):
        text = '{"event_type":"feed"}\n\nNote: I recorded the feed for you.'
        assert ee._coerce_payloads(text) == [{"event_type": "feed"}]

    def test_leading_prose_before_array(self):
        text = 'Here is the data:\n[{"event_type":"diaper"}]'
        out = ee._coerce_payloads(text)
        assert [p["event_type"] for p in out] == ["diaper"]

    def test_garbage_returns_empty(self):
        assert ee._coerce_payloads("sorry, I cannot help with that") == []
        assert ee._coerce_payloads("") == []

    def test_array_drops_non_dict_elements(self):
        out = ee._coerce_payloads('[{"event_type":"feed"}, "junk", 42]')
        assert out == [{"event_type": "feed"}]


# ---------------------------------------------------------------------------
# 5. extract_events — multi-event pipeline with Haiku mocked
# ---------------------------------------------------------------------------

class TestExtractEventsPipeline:
    async def test_multi_event_array_real_world(self, monkeypatch):
        """The exact prod failure: 'fed at 7:50 both sides, bed at 9:15' -> array."""
        response = (
            "```json\n"
            "[\n"
            '  {"event_type":"feed","event_timestamp":"2026-05-27T11:50:00Z",'
            '"parsed_data":{"method":"breast","side":"both"}},\n'
            '  {"event_type":"sleep","event_timestamp":"2026-05-27T13:15:00Z",'
            '"parsed_data":{"start_time":"2026-05-27T13:15:00Z"}}\n'
            "]\n"
            "```\n"
            "Both events have been recorded."  # trailing prose — must be ignored
        )

        def _fake_create(**kwargs):
            return _haiku_response(response)

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_events(
            user_message="fed at 7:50 both sides, then bed at 9:15",
            agent_reply="Sounds like a smooth evening.",
            baby_name="Cleo",
            now=NOW,
        )
        assert [e.event_type for e in out] == ["feed", "sleep"]
        assert out[0].parsed_data["side"] == "both"

    async def test_one_invalid_element_is_dropped(self, monkeypatch):
        response = (
            '[{"event_type":"feed","event_timestamp":"2026-05-27T11:50:00Z",'
            '"parsed_data":{"method":"breast"}},'
            '{"event_type":"feed","event_timestamp":"2026-05-27T12:00:00Z",'
            '"parsed_data":{"method":"telepathy"}}]'
        )

        def _fake_create(**kwargs):
            return _haiku_response(response)

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_events(
            user_message="she fed twice", agent_reply="ok", baby_name="Cleo", now=NOW
        )
        assert len(out) == 1
        assert out[0].parsed_data["method"] == "breast"

    async def test_empty_array_returns_empty(self, monkeypatch):
        def _fake_create(**kwargs):
            return _haiku_response("[]")

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_events(
            user_message="thanks Luna!", agent_reply="anytime", baby_name="Cleo", now=NOW
        )
        assert out == []

    async def test_single_object_back_compat(self, monkeypatch):
        response = (
            '{"event_type":"diaper","event_timestamp":"2026-05-27T12:00:00Z",'
            '"parsed_data":{"diaper_type":"wet"}}'
        )

        def _fake_create(**kwargs):
            return _haiku_response(response)

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)

        out = await ee.extract_events(
            user_message="wet diaper", agent_reply="ok", baby_name="Cleo", now=NOW
        )
        assert len(out) == 1
        assert out[0].event_type == "diaper"


# ---------------------------------------------------------------------------
# 6. Timezone — the extraction prompt MUST carry the family's local zone so a
#    spoken wall-clock time ("12:30pm") is resolved in that zone and stored as
#    the correct UTC instant. Without it, local time was stored as UTC and read
#    back shifted by the offset (the -6h MDT bug seen in production).
# ---------------------------------------------------------------------------

class TestTimezoneInPrompt:
    def _capture_prompt(self, monkeypatch) -> dict:
        captured: dict = {}

        def _fake_create(**kwargs):
            captured["prompt"] = kwargs["messages"][0]["content"]
            return _haiku_response("[]")

        client = ee._get_client()
        monkeypatch.setattr(client.messages, "create", _fake_create)
        return captured

    async def test_prompt_includes_iana_zone_and_local_anchor(self, monkeypatch):
        captured = self._capture_prompt(monkeypatch)
        # 21:30 UTC == 3:30 PM in America/Denver (MDT, UTC-6)
        await ee.extract_events(
            user_message="she napped at 1:15pm",
            agent_reply="ok",
            baby_name="Cleo",
            now=datetime(2026, 6, 4, 21, 30, tzinfo=timezone.utc),
            tz_name="America/Denver",
        )
        p = captured["prompt"]
        assert "America/Denver" in p          # the zone reaches the model
        assert "03:30 PM" in p                # local anchor, not 09:30 PM UTC
        assert "21:30" in p                   # UTC also present for reference

    async def test_defaults_to_utc_when_no_zone(self, monkeypatch):
        captured = self._capture_prompt(monkeypatch)
        await ee.extract_events(
            user_message="she napped at 1pm",
            agent_reply="ok",
            baby_name="Cleo",
            now=NOW,                          # 2026-05-27 12:00 UTC
            tz_name=None,
        )
        p = captured["prompt"]
        assert "UTC" in p
        assert "12:00 PM" in p

    async def test_bogus_zone_falls_back_to_utc_and_never_leaks(self, monkeypatch):
        captured = self._capture_prompt(monkeypatch)
        await ee.extract_events(
            user_message="wet diaper at noon",
            agent_reply="ok",
            baby_name="Cleo",
            now=NOW,
            tz_name="Mars/Olympus_Mons",
        )
        p = captured["prompt"]
        assert "Mars" not in p                # bogus zone never reaches the model
        assert "UTC" in p

    def test_safe_zone_resolves_and_falls_back(self):
        assert ee._safe_zone("America/Denver").key == "America/Denver"
        assert ee._safe_zone(None).key == "UTC"
        assert ee._safe_zone("").key == "UTC"
        assert ee._safe_zone("Not/AZone").key == "UTC"
