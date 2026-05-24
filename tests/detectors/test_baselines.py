"""Unit tests for detectors/baselines.py — pure functions, no DB needed."""

from datetime import date, timedelta

from detectors.baselines import (
    age_description,
    awake_window_range_minutes,
    baby_age_weeks,
    feed_count_range,
)


def _dob_weeks_ago(weeks: float) -> date:
    return date.today() - timedelta(days=int(weeks * 7))


def test_baby_age_weeks_newborn():
    dob = date.today()
    assert baby_age_weeks(dob) == 0.0


def test_baby_age_weeks_approximate():
    dob = _dob_weeks_ago(8)
    age = baby_age_weeks(dob)
    assert 7.8 < age < 8.2


# -- feed_count_range --

def test_feed_count_newborn():
    assert feed_count_range(2) == (8, 12)


def test_feed_count_6_weeks():
    assert feed_count_range(6) == (7, 10)


def test_feed_count_4_months():
    assert feed_count_range(18) == (6, 8)


def test_feed_count_8_months():
    assert feed_count_range(34) == (4, 6)


def test_feed_count_boundary_4_weeks():
    # exactly 4 weeks → second band
    assert feed_count_range(4) == (7, 10)


def test_feed_count_boundary_12_weeks():
    assert feed_count_range(12) == (6, 8)


# -- awake_window_range_minutes --

def test_awake_window_newborn():
    lo, hi = awake_window_range_minutes(2)
    assert lo == 30 and hi == 60


def test_awake_window_6_weeks():
    lo, hi = awake_window_range_minutes(6)
    assert lo == 60 and hi == 90


def test_awake_window_4_months():
    lo, hi = awake_window_range_minutes(18)
    assert lo == 90 and hi == 120


def test_awake_window_7_months():
    lo, hi = awake_window_range_minutes(30)
    assert lo == 120 and hi == 180


# -- age_description --

def test_age_description_days():
    assert "days" in age_description(2)


def test_age_description_weeks():
    assert "weeks" in age_description(8)


def test_age_description_months():
    assert "months" in age_description(20)
