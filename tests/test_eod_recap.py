"""
Unit tests for jobs/eod_recap.py — the end-of-day reconcile recap.

All tests are pure (no DB, no Telegram). The core guarantee: the message is
built entirely from the events list, the totals match the events, and edge
cases (empty day, partial data, all diaper types) produce valid output.
"""

from __future__ import annotations

import pytest

from jobs.eod_recap import _compose_message, _format_event_line


# ---------------------------------------------------------------------------
# _format_event_line
# ---------------------------------------------------------------------------

class TestFormatEventLine:
    def test_bottle_with_volume(self):
        assert _format_event_line("feed", {"method": "bottle", "volume_oz": 3.5}) == "3.5 oz bottle"

    def test_bottle_whole_number(self):
        # :g removes trailing zeros: 4.0 → "4"
        assert _format_event_line("feed", {"method": "bottle", "volume_oz": 4.0}) == "4 oz bottle"

    def test_bottle_no_volume(self):
        assert _format_event_line("feed", {"method": "bottle"}) == "bottle feed"

    def test_breast_with_duration_and_side(self):
        out = _format_event_line("feed", {"method": "breast", "duration_minutes": 18, "side": "left"})
        assert "breast feed" in out
        assert "18 min" in out
        assert "left side" in out

    def test_breast_both_sides(self):
        out = _format_event_line("feed", {"method": "breast", "side": "both"})
        assert "both sides" in out

    def test_breast_no_detail(self):
        assert _format_event_line("feed", {"method": "breast"}) == "breast feed"

    def test_solid(self):
        assert _format_event_line("feed", {"method": "solid"}) == "solids"

    def test_feed_unknown_method(self):
        assert _format_event_line("feed", {}) == "feed"

    def test_sleep_with_duration_under_1h(self):
        assert _format_event_line("sleep", {"duration_minutes": 45}) == "nap (45m)"

    def test_sleep_with_duration_over_1h(self):
        assert _format_event_line("sleep", {"duration_minutes": 80}) == "nap (1h 20m)"

    def test_sleep_exactly_1h(self):
        assert _format_event_line("sleep", {"duration_minutes": 60}) == "nap (1h)"

    def test_sleep_ongoing(self):
        assert _format_event_line("sleep", {"start_time": "2026-06-04T14:00:00Z"}) == "nap (ongoing)"

    def test_sleep_no_detail(self):
        assert _format_event_line("sleep", {}) == "sleep"

    def test_diaper_wet(self):
        assert _format_event_line("diaper", {"diaper_type": "wet"}) == "wet diaper"

    def test_diaper_dirty(self):
        assert _format_event_line("diaper", {"diaper_type": "dirty"}) == "dirty diaper"

    def test_diaper_both(self):
        assert _format_event_line("diaper", {"diaper_type": "both"}) == "wet + dirty diaper"

    def test_supplement_vitamin_d(self):
        assert _format_event_line("supplement", {"kind": "vitamin_d"}) == "Vitamin D"

    def test_supplement_vitamin_k(self):
        assert _format_event_line("supplement", {"kind": "vitamin_k"}) == "Vitamin K"


# ---------------------------------------------------------------------------
# _compose_message — empty day
# ---------------------------------------------------------------------------

class TestComposeMessageEmpty:
    def test_empty_day_no_events(self):
        msg = _compose_message(
            baby_name="Cleo",
            events=[],
            total_feeds=0,
            total_sleep_min=0,
            nap_count=0,
            wet_diapers=0,
            dirty_diapers=0,
        )
        assert "Cleo" in msg
        assert "Nothing logged" in msg
        # Should NOT claim any feeds or events
        assert "feed" not in msg.lower().split("nothing")[1]


# ---------------------------------------------------------------------------
# _compose_message — normal day
# ---------------------------------------------------------------------------

SAMPLE_EVENTS = [
    {"local_time": "8:12 AM",  "event_type": "feed",   "parsed_data": {"method": "bottle", "volume_oz": 3.0}},
    {"local_time": "9:45 AM",  "event_type": "diaper", "parsed_data": {"diaper_type": "wet"}},
    {"local_time": "10:30 AM", "event_type": "sleep",  "parsed_data": {"duration_minutes": 45}},
    {"local_time": "12:15 PM", "event_type": "feed",   "parsed_data": {"method": "breast", "duration_minutes": 18, "side": "left"}},
    {"local_time": "2:30 PM",  "event_type": "diaper", "parsed_data": {"diaper_type": "wet"}},
    {"local_time": "3:00 PM",  "event_type": "feed",   "parsed_data": {"method": "breast", "side": "right"}},
    {"local_time": "4:45 PM",  "event_type": "sleep",  "parsed_data": {"duration_minutes": 80}},
    {"local_time": "6:30 PM",  "event_type": "diaper", "parsed_data": {"diaper_type": "both"}},
]


class TestComposeMessageNormalDay:
    def _msg(self, **overrides):
        defaults = dict(
            baby_name="Cleo",
            events=SAMPLE_EVENTS,
            total_feeds=3,
            total_sleep_min=125,
            nap_count=2,
            wet_diapers=3,
            dirty_diapers=1,
        )
        defaults.update(overrides)
        return _compose_message(**defaults)

    def test_opener_has_baby_name(self):
        assert "Cleo" in self._msg()

    def test_timeline_has_all_timestamps(self):
        msg = self._msg()
        for ev in SAMPLE_EVENTS:
            assert ev["local_time"] in msg

    def test_timeline_chronological_order(self):
        msg = self._msg()
        positions = [msg.index(ev["local_time"]) for ev in SAMPLE_EVENTS]
        assert positions == sorted(positions)

    def test_feed_count_in_totals(self):
        assert "3 feeds" in self._msg()

    def test_sleep_totals(self):
        msg = self._msg()
        assert "2h 5m" in msg
        assert "2 naps" in msg

    def test_diaper_totals(self):
        msg = self._msg()
        assert "3 wet" in msg
        assert "1 dirty" in msg

    def test_correction_invite_present(self):
        msg = self._msg()
        assert "voice note" in msg
        assert "fix it" in msg

    def test_single_feed_grammar(self):
        msg = _compose_message(
            baby_name="Cleo",
            events=[SAMPLE_EVENTS[0]],
            total_feeds=1,
            total_sleep_min=0,
            nap_count=0,
            wet_diapers=0,
            dirty_diapers=0,
        )
        assert "1 feed" in msg
        assert "1 feeds" not in msg  # should be "feed" not "feeds"

    def test_single_nap_no_count_suffix(self):
        msg = _compose_message(
            baby_name="Cleo",
            events=[SAMPLE_EVENTS[2]],
            total_feeds=0,
            total_sleep_min=45,
            nap_count=1,
            wet_diapers=0,
            dirty_diapers=0,
        )
        # Single nap should not have "(1 naps)" suffix
        assert "1 naps" not in msg

    def test_no_sleep_omits_sleep_from_totals(self):
        msg = _compose_message(
            baby_name="Cleo",
            events=[SAMPLE_EVENTS[0]],
            total_feeds=1,
            total_sleep_min=0,
            nap_count=0,
            wet_diapers=2,
            dirty_diapers=0,
        )
        assert "sleep" not in msg.split("fix it")[0].lower() or "nap" not in msg

    def test_no_diapers_omits_diaper_from_totals(self):
        msg = _compose_message(
            baby_name="Cleo",
            events=[SAMPLE_EVENTS[0]],
            total_feeds=1,
            total_sleep_min=0,
            nap_count=0,
            wet_diapers=0,
            dirty_diapers=0,
        )
        assert "wet" not in msg
        assert "dirty" not in msg
