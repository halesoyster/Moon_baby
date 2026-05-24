"""
Unit tests for jobs/observe_patterns.py pure functions.

No DB, no Claude, no Telegram — pure Python logic only.
Covers:
  - _is_observation_window
  - _parse_claude_response
  - _deduplicate_proposals
"""

from datetime import datetime, timezone

import pytest

from jobs.observe_patterns import (
    ObservationProposal,
    _deduplicate_proposals,
    _is_observation_window,
    _parse_claude_response,
)


# ---------------------------------------------------------------------------
# _is_observation_window
# ---------------------------------------------------------------------------

def _dt(year, month, day, hour, weekday_check=None) -> datetime:
    """Helper: build a UTC datetime for 2026-05-24 (Sunday = weekday 6)."""
    # 2026-05-24 is a Sunday
    return datetime(year, month, day, hour, 0, tzinfo=timezone.utc)


def test_fires_sunday_9am_utc():
    # 2026-05-24 is a Sunday; 9am UTC
    ref = datetime(2026, 5, 24, 9, 0, tzinfo=timezone.utc)
    assert _is_observation_window("UTC", ref) is True


def test_no_fire_sunday_10am_utc():
    ref = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    assert _is_observation_window("UTC", ref) is False


def test_no_fire_monday_9am_utc():
    # 2026-05-25 is a Monday
    ref = datetime(2026, 5, 25, 9, 0, tzinfo=timezone.utc)
    assert _is_observation_window("UTC", ref) is False


def test_fires_sunday_9am_denver():
    # America/Denver is MDT = UTC-6 in May
    # Sunday 9am MDT = Sunday 15:00 UTC
    ref = datetime(2026, 5, 24, 15, 0, tzinfo=timezone.utc)
    assert _is_observation_window("America/Denver", ref) is True


def test_no_fire_wrong_hour_denver():
    # 14:00 UTC = 8am MDT — not 9am
    ref = datetime(2026, 5, 24, 14, 0, tzinfo=timezone.utc)
    assert _is_observation_window("America/Denver", ref) is False


def test_no_fire_saturday_denver():
    # 2026-05-23 is a Saturday; 15:00 UTC = 9am MDT
    ref = datetime(2026, 5, 23, 15, 0, tzinfo=timezone.utc)
    assert _is_observation_window("America/Denver", ref) is False


# ---------------------------------------------------------------------------
# _parse_claude_response
# ---------------------------------------------------------------------------

_VALID_PROPOSAL = {
    "section": "baby_patterns",
    "proposed_text": "Feeds roughly every 3h overnight on average",
    "supporting_events": ["evt-1", "evt-2", "evt-3"],
}


def test_parse_valid_single_proposal():
    import json
    raw = json.dumps([_VALID_PROPOSAL])
    result = _parse_claude_response(raw)
    assert len(result) == 1
    assert result[0].section == "baby_patterns"


def test_parse_empty_array():
    result = _parse_claude_response("[]")
    assert result == []


def test_parse_invalid_json_returns_empty():
    result = _parse_claude_response("not json at all")
    assert result == []


def test_parse_non_array_returns_empty():
    import json
    result = _parse_claude_response(json.dumps({"oops": "dict"}))
    assert result == []


def test_parse_invalid_section_skipped():
    import json
    bad = dict(_VALID_PROPOSAL, section="not_a_real_section")
    result = _parse_claude_response(json.dumps([bad]))
    assert result == []


def test_parse_too_few_supporting_events_skipped():
    import json
    bad = dict(_VALID_PROPOSAL, supporting_events=["only-one", "two"])
    result = _parse_claude_response(json.dumps([bad]))
    assert result == []


def test_parse_empty_proposed_text_skipped():
    import json
    bad = dict(_VALID_PROPOSAL, proposed_text="   ")
    result = _parse_claude_response(json.dumps([bad]))
    assert result == []


def test_parse_proposed_text_too_long_skipped():
    import json
    bad = dict(_VALID_PROPOSAL, proposed_text="x" * 201)
    result = _parse_claude_response(json.dumps([bad]))
    assert result == []


def test_parse_caps_at_three_proposals():
    import json
    items = [_VALID_PROPOSAL] * 5
    result = _parse_claude_response(json.dumps(items))
    assert len(result) <= 3


def test_parse_mixed_valid_invalid():
    import json
    bad = dict(_VALID_PROPOSAL, section="bogus")
    items = [_VALID_PROPOSAL, bad, _VALID_PROPOSAL]
    result = _parse_claude_response(json.dumps(items))
    # Two valid, one invalid
    assert len(result) == 2


def test_parse_all_sections_accepted():
    import json
    from jobs.observe_patterns import VALID_SECTIONS
    for section in VALID_SECTIONS:
        item = dict(_VALID_PROPOSAL, section=section)
        result = _parse_claude_response(json.dumps([item]))
        assert len(result) == 1, f"section {section!r} should be valid"


# ---------------------------------------------------------------------------
# _deduplicate_proposals
# ---------------------------------------------------------------------------

def _make_proposal(text: str, section: str = "baby_patterns") -> ObservationProposal:
    return ObservationProposal(
        section=section,
        proposed_text=text,
        supporting_events=["e1", "e2", "e3"],
    )


def test_dedup_keeps_novel_proposal():
    proposals = [_make_proposal("Feeds roughly every 3h overnight")]
    result = _deduplicate_proposals(proposals, "", [])
    assert len(result) == 1


def test_dedup_removes_proposal_already_in_memory():
    proposals = [_make_proposal("Feeds roughly every 3h overnight")]
    existing = "## Baby Patterns\n- Feeds roughly every 3h overnight\n"
    result = _deduplicate_proposals(proposals, existing, [])
    assert len(result) == 0


def test_dedup_removes_proposal_already_pending():
    proposals = [_make_proposal("White noise helps during naps")]
    result = _deduplicate_proposals(
        proposals, "", ["White noise helps during naps in most situations"]
    )
    assert len(result) == 0


def test_dedup_preserves_different_proposals():
    proposals = [
        _make_proposal("Feeds roughly every 3h overnight"),
        _make_proposal("White noise helps during naps", "what_works"),
    ]
    result = _deduplicate_proposals(proposals, "", [])
    assert len(result) == 2


def test_dedup_caps_at_max_proposals():
    proposals = [
        _make_proposal(f"Observation number {i} is unique and new")
        for i in range(5)
    ]
    result = _deduplicate_proposals(proposals, "", [])
    assert len(result) <= 3


def test_dedup_empty_input():
    assert _deduplicate_proposals([], "some memory", []) == []
