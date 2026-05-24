"""
Unit tests for threshold evolution pure functions in api/main.py.

No DB, no Claude — pure Python logic only.
Covers:
  - _extract_threshold_hints
  - _format_threshold_proposed_text
"""

import pytest

from api.main import _extract_threshold_hints, _format_threshold_proposed_text


# ---------------------------------------------------------------------------
# _extract_threshold_hints — feed_gap
# ---------------------------------------------------------------------------

def test_feed_gap_every_x_hours():
    hints = _extract_threshold_hints("Goldie feeds every 4 hours")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 1
    assert feed[0]["new_value"] == 4.0


def test_feed_gap_x_hours_between_feeds():
    hints = _extract_threshold_hints("She goes 3.5 hours between feeds naturally")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 1
    assert feed[0]["new_value"] == 3.5


def test_feed_gap_naturally_goes():
    hints = _extract_threshold_hints("Goldie naturally goes 4hr between feeds")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 1
    assert feed[0]["new_value"] == 4.0


def test_feed_gap_gap_of():
    hints = _extract_threshold_hints("Feed gap of 3 hours is normal for her")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 1
    assert feed[0]["new_value"] == 3.0


def test_feed_gap_case_insensitive():
    hints = _extract_threshold_hints("Feeds Every 4 Hours")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 1


def test_feed_gap_value_too_large_ignored():
    # 10 hours is outside the 1–8h sanity range
    hints = _extract_threshold_hints("She feeds every 10 hours")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 0


def test_feed_gap_value_too_small_ignored():
    hints = _extract_threshold_hints("She feeds every 0.5 hours")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 0


def test_no_feed_gap_in_unrelated_text():
    hints = _extract_threshold_hints("White noise helps a lot at night")
    feed = [h for h in hints if h["detector_id"] == "feed_gap"]
    assert len(feed) == 0


# ---------------------------------------------------------------------------
# _extract_threshold_hints — awake_window
# ---------------------------------------------------------------------------

def test_awake_window_hours():
    hints = _extract_threshold_hints("She stays awake for 2 hours before needing a nap")
    aw = [h for h in hints if h["detector_id"] == "awake_window"]
    assert len(aw) == 1
    assert aw[0]["new_value"] == 120.0  # hours → minutes


def test_awake_window_minutes():
    hints = _extract_threshold_hints("Awake window of 90 minutes works best")
    aw = [h for h in hints if h["detector_id"] == "awake_window"]
    assert len(aw) == 1
    assert aw[0]["new_value"] == 90.0


def test_awake_window_stays_awake_minutes():
    hints = _extract_threshold_hints("Stays awake 75 minutes before fussing")
    aw = [h for h in hints if h["detector_id"] == "awake_window"]
    assert len(aw) == 1
    assert aw[0]["new_value"] == 75.0


def test_awake_window_x_hours_awake_window():
    hints = _extract_threshold_hints("1.5 hours awake window is her pattern")
    aw = [h for h in hints if h["detector_id"] == "awake_window"]
    assert len(aw) == 1
    assert aw[0]["new_value"] == 90.0


def test_awake_window_too_long_ignored():
    # 400 minutes is outside the sanity range (max 360)
    hints = _extract_threshold_hints("Stays awake 400 minutes")
    aw = [h for h in hints if h["detector_id"] == "awake_window"]
    assert len(aw) == 0


def test_awake_window_too_short_ignored():
    hints = _extract_threshold_hints("Awake window of 10 minutes")
    aw = [h for h in hints if h["detector_id"] == "awake_window"]
    assert len(aw) == 0


def test_no_awake_hint_in_unrelated_text():
    hints = _extract_threshold_hints("Goldie feeds every 3 hours")
    aw = [h for h in hints if h["detector_id"] == "awake_window"]
    assert len(aw) == 0


# ---------------------------------------------------------------------------
# Both hints in one text
# ---------------------------------------------------------------------------

def test_both_hints_extracted():
    text = (
        "Goldie feeds every 4 hours naturally. "
        "Her awake window is about 90 minutes before she needs a nap."
    )
    hints = _extract_threshold_hints(text)
    ids = {h["detector_id"] for h in hints}
    assert "feed_gap" in ids
    assert "awake_window" in ids


def test_empty_text_returns_no_hints():
    assert _extract_threshold_hints("") == []


def test_generic_number_text_returns_no_hints():
    assert _extract_threshold_hints("She is 3 weeks old and weighs 10 lbs") == []


# ---------------------------------------------------------------------------
# _format_threshold_proposed_text
# ---------------------------------------------------------------------------

def test_format_feed_gap_hours():
    text = _format_threshold_proposed_text("feed_gap", 3.5, 4.0, "hours")
    assert "feed gap" in text.lower()
    assert "3.5h" in text
    assert "4.0h" in text


def test_format_awake_window_minutes():
    text = _format_threshold_proposed_text("awake_window", 90.0, 120.0, "minutes")
    assert "awake window" in text.lower()
    assert "90min" in text
    assert "120min" in text


def test_format_contains_both_values():
    text = _format_threshold_proposed_text("feed_gap", 3.0, 4.5, "hours")
    assert "3.0" in text
    assert "4.5" in text
