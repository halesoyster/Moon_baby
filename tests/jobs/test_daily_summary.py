"""
Unit tests for jobs/daily_summary.py pure functions.

No DB, no Claude, no Telegram — pure Python logic only.
"""

from datetime import datetime, timezone, timedelta

import pytest

from jobs.daily_summary import (
    _assess_feeds,
    _compute_gaps,
    _format_duration,
    _local_day_bounds,
    _yesterday_bounds,
)


# ---------------------------------------------------------------------------
# _format_duration
# ---------------------------------------------------------------------------

def test_format_duration_minutes_only():
    assert _format_duration(45) == "45m"


def test_format_duration_hours_only():
    assert _format_duration(120) == "2h"


def test_format_duration_hours_and_minutes():
    assert _format_duration(90) == "1h 30m"


def test_format_duration_zero_returns_none():
    assert _format_duration(0) is None


def test_format_duration_none_returns_none():
    assert _format_duration(None) is None


def test_format_duration_single_minute():
    assert _format_duration(1) == "1m"


def test_format_duration_one_hour_one_minute():
    assert _format_duration(61) == "1h 1m"


# ---------------------------------------------------------------------------
# _compute_gaps
# ---------------------------------------------------------------------------

def _ts(offset_hours: float) -> datetime:
    return datetime(2026, 5, 24, 0, 0, tzinfo=timezone.utc) + timedelta(
        hours=offset_hours
    )


def test_compute_gaps_basic():
    timestamps = [_ts(0), _ts(2), _ts(5)]
    longest, shortest = _compute_gaps(timestamps)
    assert longest == 3.0
    assert shortest == 2.0


def test_compute_gaps_single_event():
    assert _compute_gaps([_ts(0)]) == (None, None)


def test_compute_gaps_empty():
    assert _compute_gaps([]) == (None, None)


def test_compute_gaps_equal_intervals():
    timestamps = [_ts(0), _ts(3), _ts(6)]
    longest, shortest = _compute_gaps(timestamps)
    assert longest == shortest == 3.0


def test_compute_gaps_rounded_to_one_decimal():
    # Gap of 2h 30min = 2.5h
    timestamps = [_ts(0), _ts(2.5)]
    longest, shortest = _compute_gaps(timestamps)
    assert longest == 2.5
    assert shortest == 2.5


# ---------------------------------------------------------------------------
# _assess_feeds
# ---------------------------------------------------------------------------

def test_assess_on_track():
    result = _assess_feeds(7, 8.0)  # 8 weeks → 7–10 range
    assert result["assessment"] == "on track"
    assert result["min"] == 7
    assert result["max"] == 10


def test_assess_low():
    result = _assess_feeds(5, 8.0)  # below 7
    assert result["assessment"] == "low"


def test_assess_high():
    result = _assess_feeds(12, 8.0)  # above 10
    assert result["assessment"] == "high"


def test_assess_boundary_at_min():
    result = _assess_feeds(7, 8.0)
    assert result["assessment"] == "on track"


def test_assess_boundary_at_max():
    result = _assess_feeds(10, 8.0)
    assert result["assessment"] == "on track"


# ---------------------------------------------------------------------------
# _local_day_bounds
# ---------------------------------------------------------------------------

def test_local_day_bounds_utc():
    ref = datetime(2026, 5, 24, 15, 30, tzinfo=timezone.utc)
    start, end = _local_day_bounds("UTC", ref)
    assert start == datetime(2026, 5, 24, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 5, 24, 20, 0, tzinfo=timezone.utc)


def test_local_day_bounds_denver():
    # America/Denver is UTC-6 in MDT (summer)
    # ref = 2026-05-24 15:00 UTC = 2026-05-24 09:00 MDT
    ref = datetime(2026, 5, 24, 15, 0, tzinfo=timezone.utc)
    start, end = _local_day_bounds("America/Denver", ref)
    # Midnight Denver = 06:00 UTC (MDT = UTC-6)
    assert start.hour == 6
    # 8pm Denver = 02:00 next UTC day? No: 20:00 + 6 = 26:00 → 02:00 next day
    # Actually MDT is UTC-6, so 20:00 MDT = 02:00 UTC next day
    assert end == start + timedelta(hours=20)


def test_local_day_bounds_start_before_end():
    ref = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
    start, end = _local_day_bounds("UTC", ref)
    assert start < end


# ---------------------------------------------------------------------------
# _yesterday_bounds
# ---------------------------------------------------------------------------

def test_yesterday_bounds_is_previous_day():
    ref = datetime(2026, 5, 24, 15, 0, tzinfo=timezone.utc)
    start, end = _yesterday_bounds("UTC", ref)
    assert start.day == 23
    assert end.day == 23


def test_yesterday_bounds_full_day():
    ref = datetime(2026, 5, 24, 15, 0, tzinfo=timezone.utc)
    start, end = _yesterday_bounds("UTC", ref)
    # Duration should be ~24 hours
    duration_h = (end - start).total_seconds() / 3600
    assert 23.9 < duration_h < 24.1
