"""
Unit tests for api.db.format_logged_confirmation — the user-facing
verify-then-confirm line. Pure function, no DB. The core guarantee under test:
the confirmation is built only from what's passed in (i.e. what actually
persisted), and an empty input yields an empty string (never a false "Logged").
"""

from __future__ import annotations

from datetime import datetime, timezone

from api.db import (
    format_correction_confirmation,
    format_deletion_confirmation,
    format_logged_confirmation,
)


class _Ev:
    """Minimal stand-in for an ExtractedEvent / saved row."""

    def __init__(self, event_type, ts, parsed):
        self.event_type = event_type
        self.event_timestamp = ts
        self.parsed_data = parsed


def test_empty_list_is_empty_string():
    # The verify-then-confirm guarantee: nothing saved -> no claim of logging.
    assert format_logged_confirmation([], "Cleo") == ""


def test_single_feed_renders():
    ev = _Ev(
        "feed",
        datetime(2026, 5, 27, 19, 50, tzinfo=timezone.utc),
        {"method": "breast", "side": "both"},
    )
    out = format_logged_confirmation([ev], "Cleo", tz_name="UTC")
    assert "Cleo's record" in out
    assert "7:50 PM" in out
    assert "feed" in out
    assert "both sides" in out  # grammar: not "both side"


def test_multiple_events_each_on_a_line():
    evs = [
        _Ev("feed", datetime(2026, 5, 27, 19, 50, tzinfo=timezone.utc), {"method": "breast", "side": "both"}),
        _Ev("sleep", datetime(2026, 5, 27, 21, 15, tzinfo=timezone.utc), {"start_time": "2026-05-27T21:15:00Z"}),
    ]
    out = format_logged_confirmation(evs, "Cleo", tz_name="UTC")
    assert out.count("•") == 2
    assert "ongoing" in out  # sleep with start, no end


def test_timezone_is_applied():
    ev = _Ev("diaper", datetime(2026, 5, 27, 2, 0, tzinfo=timezone.utc), {"diaper_type": "wet"})
    # 02:00 UTC -> 8:00 PM previous day in Denver (MDT, UTC-6)
    out = format_logged_confirmation([ev], "Cleo", tz_name="America/Denver")
    assert "8:00 PM" in out


def test_bad_timezone_falls_back_to_utc():
    ev = _Ev("diaper", datetime(2026, 5, 27, 2, 0, tzinfo=timezone.utc), {"diaper_type": "wet"})
    out = format_logged_confirmation([ev], "Cleo", tz_name="Not/AReal_Zone")
    assert "2:00 AM" in out  # rendered in UTC, did not raise


def test_correction_confirmation_renders():
    # update_event returns a dict; the formatter must handle dicts.
    ev = {
        "event_type": "feed",
        "event_timestamp": datetime(2026, 6, 4, 18, 30, tzinfo=timezone.utc),
        "parsed_data": {"method": "bottle", "volume_oz": 4.0},
    }
    out = format_correction_confirmation(ev, "Cleo", tz_name="America/Denver")
    assert out.startswith("✏️ Updated")
    assert "Cleo's record" in out
    assert "12:30 PM" in out  # 18:30 UTC -> 12:30 MDT
    assert "bottle" in out and "4" in out


def test_deletion_confirmation_renders():
    ev = {
        "event_type": "sleep",
        "event_timestamp": datetime(2026, 6, 4, 19, 15, tzinfo=timezone.utc),
        "parsed_data": {"duration_minutes": 45},
    }
    out = format_deletion_confirmation(ev, "Cleo", tz_name="America/Denver")
    assert out.startswith("🗑️ Removed from")
    assert "Cleo's record" in out
    assert "1:15 PM" in out  # 19:15 UTC -> 1:15 MDT
    assert "sleep" in out
