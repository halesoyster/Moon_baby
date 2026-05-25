"""
Unit tests for jobs/daily_summary._summarize_event — the per-event one-line
formatter used by the detailed-mode appendix. Pure function, no DB.
"""

from __future__ import annotations

from jobs.daily_summary import _summarize_event


# --- feed ----------------------------------------------------------------

def test_feed_breast_with_duration_and_side():
    out = _summarize_event("feed", {
        "method": "breast", "duration_minutes": 20, "side": "left",
    })
    assert out == "20m breast (left)"


def test_feed_breast_without_side():
    out = _summarize_event("feed", {"method": "breast", "duration_minutes": 15})
    assert out == "15m breast"


def test_feed_breast_no_duration():
    out = _summarize_event("feed", {"method": "breast"})
    assert out == "breast"


def test_feed_bottle_with_volume():
    out = _summarize_event("feed", {"method": "bottle", "volume_oz": 4.5})
    assert out == "4.5oz bottle"


def test_feed_bottle_integer_oz_no_trailing_decimal():
    out = _summarize_event("feed", {"method": "bottle", "volume_oz": 4})
    assert out == "4oz bottle"


def test_feed_bottle_no_volume():
    out = _summarize_event("feed", {"method": "bottle"})
    assert out == "bottle"


def test_feed_solids():
    out = _summarize_event("feed", {"method": "solid"})
    assert out == "solids"


def test_feed_unknown_method():
    assert _summarize_event("feed", {}) == "feed"


# --- sleep ---------------------------------------------------------------

def test_sleep_with_hours_and_minutes():
    assert _summarize_event("sleep", {"duration_minutes": 105}) == "1h 45m"


def test_sleep_whole_hours():
    assert _summarize_event("sleep", {"duration_minutes": 120}) == "2h"


def test_sleep_minutes_only():
    assert _summarize_event("sleep", {"duration_minutes": 25}) == "25m"


def test_sleep_no_duration():
    assert _summarize_event("sleep", {}) == "sleep"


# --- diaper --------------------------------------------------------------

def test_diaper_wet():
    assert _summarize_event("diaper", {"diaper_type": "wet"}) == "wet"


def test_diaper_dirty():
    assert _summarize_event("diaper", {"diaper_type": "dirty"}) == "dirty"


def test_diaper_both():
    assert _summarize_event("diaper", {"diaper_type": "both"}) == "both"


def test_diaper_missing_type():
    assert _summarize_event("diaper", {}) == "diaper"


# --- supplement ----------------------------------------------------------

def test_supplement_vitamin_d():
    assert _summarize_event("supplement", {"kind": "vitamin_d"}) == "Vitamin D"


def test_supplement_vitamin_k():
    assert _summarize_event("supplement", {"kind": "vitamin_k"}) == "Vitamin K"


def test_supplement_unknown_kind_titlecases():
    assert _summarize_event("supplement", {"kind": "probiotic"}) == "Probiotic"


def test_supplement_missing_kind():
    assert _summarize_event("supplement", {}) == "supplement"


# --- defensive -----------------------------------------------------------

def test_none_parsed_data_does_not_raise():
    assert _summarize_event("feed", None) in ("feed",)


def test_unknown_event_type_returns_type():
    assert _summarize_event("mystery", {}) == "mystery"
