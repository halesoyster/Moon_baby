"""
moon_baby — AAP developmental baselines

Pure functions. No DB access. Used by detectors and the daily summary.

Age is expressed in weeks from baby_dob. All ranges are (min, max) tuples.
Sources: AAP Bright Futures + HealthyChildren.org.
"""

from __future__ import annotations

from datetime import date


def baby_age_weeks(dob: date) -> float:
    """Return exact age in weeks as a float."""
    return (date.today() - dob).days / 7.0


def feed_count_range(age_weeks: float) -> tuple[int, int]:
    """AAP-recommended feeds per day as (min, max)."""
    if age_weeks < 4:
        return 8, 12
    if age_weeks < 12:
        return 7, 10
    if age_weeks < 26:   # 6 months
        return 6, 8
    return 4, 6


def awake_window_range_minutes(age_weeks: float) -> tuple[int, int]:
    """
    Age-appropriate awake window as (min, max) minutes before next sleep.
    The awake_window detector fires when the baby exceeds the max.
    """
    if age_weeks < 4:
        return 30, 60
    if age_weeks < 12:
        return 60, 90
    if age_weeks < 26:   # 6 months
        return 90, 120
    return 120, 180


def age_description(age_weeks: float) -> str:
    """Human-readable age band for message copy."""
    if age_weeks < 4:
        return f"{int(age_weeks * 7)} days"
    if age_weeks < 13:
        return f"{int(age_weeks)} weeks"
    months = int(age_weeks / 4.33)
    return f"{months} months"
