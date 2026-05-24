"""
Unit tests for detector should_fire logic.

Uses AsyncMock to stand in for asyncpg connections — no DB required.
Each test covers fire and no-fire branches, plus at least one edge case.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from detectors.awake_window import AwakeWindowDetector
from detectors.data_freshness import DataFreshnessDetector
from detectors.diaper_wet_low import DiaperWetLowDetector
from detectors.feed_count_eod import FeedCountEodDetector
from detectors.feed_gap import FeedGapDetector
from detectors.vitamin_d import VitaminDDetector
from detectors.vitamin_k import VitaminKDetector


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FAM_ID = "00000000-0000-0000-0000-000000000001"

def _family(
    *,
    timezone_str: str = "UTC",
    feeding_mode: str = "breastfeeding_only",
    baby_dob: date | None = None,
) -> dict:
    return {
        "family_id": FAM_ID,
        "baby_name": "Goldie",
        "baby_dob": baby_dob or date(2026, 1, 15),
        "feeding_mode": feeding_mode,
        "timezone": timezone_str,
    }


def _config(
    *,
    threshold_value=None,
    quiet_start=None,
    quiet_end=None,
    last_fired_at=None,
    enabled=True,
) -> dict:
    return {
        "threshold_value": threshold_value,
        "quiet_start": quiet_start,
        "quiet_end": quiet_end,
        "last_fired_at": last_fired_at,
        "enabled": enabled,
    }


def _make_conn(fetchrow_return=None, fetch_return=None) -> AsyncMock:
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(return_value=fetchrow_return)
    conn.fetch = AsyncMock(return_value=fetch_return or [])
    return conn


# ---------------------------------------------------------------------------
# FeedGapDetector
# ---------------------------------------------------------------------------

class TestFeedGapDetector:
    async def test_fires_when_gap_exceeds_threshold(self):
        last_feed = datetime.now(timezone.utc) - timedelta(hours=5)
        conn = _make_conn(fetchrow_return={"event_timestamp": last_feed})
        fired, ctx = await FeedGapDetector().should_fire(
            FAM_ID, conn, _config(threshold_value=4.0), _family()
        )
        assert fired
        assert ctx["gap_hours"] > 4

    async def test_no_fire_when_gap_below_threshold(self):
        last_feed = datetime.now(timezone.utc) - timedelta(hours=2)
        conn = _make_conn(fetchrow_return={"event_timestamp": last_feed})
        fired, _ = await FeedGapDetector().should_fire(
            FAM_ID, conn, _config(threshold_value=4.0), _family()
        )
        assert not fired

    async def test_no_fire_when_no_events(self):
        conn = _make_conn(fetchrow_return=None)
        fired, _ = await FeedGapDetector().should_fire(
            FAM_ID, conn, _config(threshold_value=4.0), _family()
        )
        assert not fired

    def test_compose_message_contains_time_and_gap(self):
        last_feed = datetime(2026, 5, 24, 14, 30, tzinfo=timezone.utc)
        msg = FeedGapDetector().compose_message(
            _family(), {"last_feed": last_feed, "gap_hours": 3.7}
        )
        assert "3.7" in msg
        assert "2:30" in msg


# ---------------------------------------------------------------------------
# DataFreshnessDetector
# ---------------------------------------------------------------------------

class TestDataFreshnessDetector:
    async def test_fires_when_stale(self):
        last_event = datetime.now(timezone.utc) - timedelta(hours=4)
        conn = _make_conn(fetchrow_return={
            "event_type": "feed",
            "event_timestamp": last_event,
            "parsed_data": '{"method": "breast"}',
        })
        fired, ctx = await DataFreshnessDetector().should_fire(
            FAM_ID, conn, _config(threshold_value=3.0), _family()
        )
        assert fired
        assert ctx["gap_hours"] > 3

    async def test_no_fire_when_fresh(self):
        last_event = datetime.now(timezone.utc) - timedelta(hours=1)
        conn = _make_conn(fetchrow_return={
            "event_type": "diaper",
            "event_timestamp": last_event,
            "parsed_data": '{"diaper_type": "wet"}',
        })
        fired, _ = await DataFreshnessDetector().should_fire(
            FAM_ID, conn, _config(threshold_value=3.0), _family()
        )
        assert not fired

    async def test_no_fire_when_no_events(self):
        conn = _make_conn(fetchrow_return=None)
        fired, _ = await DataFreshnessDetector().should_fire(
            FAM_ID, conn, _config(threshold_value=3.0), _family()
        )
        assert not fired

    def test_compose_message_curious_tone(self):
        last_ts = datetime(2026, 5, 24, 10, 0, tzinfo=timezone.utc)
        msg = DataFreshnessDetector().compose_message(
            _family(),
            {
                "last_event_type": "feed",
                "last_event_time": last_ts,
                "gap_hours": 4.0,
                "parsed_data": {"method": "breast", "duration_minutes": 20},
            },
        )
        assert "Anything since then" in msg
        assert "4.0" in msg


# ---------------------------------------------------------------------------
# FeedCountEodDetector
# ---------------------------------------------------------------------------

class TestFeedCountEodDetector:
    def _conn_with_count(self, n: int) -> AsyncMock:
        conn = AsyncMock()
        conn.fetchrow = AsyncMock(return_value={"feed_count": n})
        return conn

    async def test_fires_at_target_hour(self, monkeypatch):
        # Freeze "now" to 8pm UTC so local_now.hour == 20
        fixed = datetime(2026, 5, 24, 20, 15, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.feed_count_eod.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        conn = self._conn_with_count(7)
        fired, ctx = await FeedCountEodDetector().should_fire(
            FAM_ID, conn, _config(), _family(timezone_str="UTC")
        )
        assert fired
        assert ctx["feed_count"] == 7

    async def test_no_fire_outside_target_hour(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 14, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.feed_count_eod.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        conn = self._conn_with_count(5)
        fired, _ = await FeedCountEodDetector().should_fire(
            FAM_ID, conn, _config(), _family(timezone_str="UTC")
        )
        assert not fired

    async def test_no_fire_if_already_fired_today(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 20, 15, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.feed_count_eod.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        # last_fired_at is earlier today
        already = datetime(2026, 5, 24, 20, 0, tzinfo=timezone.utc)
        conn = self._conn_with_count(7)
        fired, _ = await FeedCountEodDetector().should_fire(
            FAM_ID, conn, _config(last_fired_at=already), _family(timezone_str="UTC")
        )
        assert not fired

    def test_compose_low(self):
        msg = FeedCountEodDetector().compose_message(
            _family(), {"feed_count": 4, "rec_min": 6, "rec_max": 8}
        )
        assert "4" in msg and "6–8" in msg
        assert "logged" in msg.lower()

    def test_compose_in_range(self):
        msg = FeedCountEodDetector().compose_message(
            _family(), {"feed_count": 7, "rec_min": 6, "rec_max": 8}
        )
        assert "sweet spot" in msg.lower()


# ---------------------------------------------------------------------------
# DiaperWetLowDetector
# ---------------------------------------------------------------------------

class TestDiaperWetLowDetector:
    def _conn_with_count(self, n: int) -> AsyncMock:
        conn = AsyncMock()
        conn.fetchrow = AsyncMock(return_value={"wet_count": n})
        return conn

    async def test_fires_when_count_low(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 18, 5, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.diaper_wet_low.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        fired, ctx = await DiaperWetLowDetector().should_fire(
            FAM_ID, self._conn_with_count(3), _config(threshold_value=6), _family(timezone_str="UTC")
        )
        assert fired
        assert ctx["wet_count"] == 3

    async def test_no_fire_when_count_meets_threshold(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 18, 5, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.diaper_wet_low.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        fired, _ = await DiaperWetLowDetector().should_fire(
            FAM_ID, self._conn_with_count(6), _config(threshold_value=6), _family(timezone_str="UTC")
        )
        assert not fired

    def test_compose_message(self):
        msg = DiaperWetLowDetector().compose_message(_family(), {"wet_count": 3, "threshold": 6})
        assert "3" in msg
        assert "6+" in msg


# ---------------------------------------------------------------------------
# AwakeWindowDetector
# ---------------------------------------------------------------------------

class TestAwakeWindowDetector:
    async def test_fires_when_awake_too_long(self):
        # Baby last slept 3 hours ago (sleep dur 60 min → woke 2h ago)
        sleep_start = datetime.now(timezone.utc) - timedelta(hours=3)
        conn = _make_conn(fetchrow_return={
            "event_timestamp": sleep_start,
            "parsed_data": '{"duration_minutes": 60}',
        })
        # baby_dob = ~18 weeks (4 months) → max awake = 120 min
        dob = date.today() - timedelta(weeks=18)
        fired, ctx = await AwakeWindowDetector().should_fire(
            FAM_ID, conn, _config(), _family(baby_dob=dob)
        )
        assert fired
        assert ctx["awake_minutes"] > 60

    async def test_no_fire_when_within_window(self):
        # Baby woke 30 min ago; max for newborn is 60 min
        sleep_start = datetime.now(timezone.utc) - timedelta(minutes=60)
        conn = _make_conn(fetchrow_return={
            "event_timestamp": sleep_start,
            "parsed_data": '{"duration_minutes": 30}',
        })
        # 2-week-old → max awake = 60 min; awake only 30 min
        dob = date.today() - timedelta(weeks=2)
        fired, _ = await AwakeWindowDetector().should_fire(
            FAM_ID, conn, _config(), _family(baby_dob=dob)
        )
        assert not fired

    async def test_no_fire_when_no_sleep_events(self):
        conn = _make_conn(fetchrow_return=None)
        fired, _ = await AwakeWindowDetector().should_fire(
            FAM_ID, conn, _config(), _family()
        )
        assert not fired

    async def test_no_fire_when_sleep_still_ongoing(self):
        # end_time is in the future (baby still asleep)
        future_end = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
        conn = _make_conn(fetchrow_return={
            "event_timestamp": datetime.now(timezone.utc) - timedelta(hours=1),
            "parsed_data": f'{{"end_time": "{future_end}"}}',
        })
        fired, _ = await AwakeWindowDetector().should_fire(
            FAM_ID, conn, _config(), _family()
        )
        assert not fired

    def test_compose_message(self):
        wake_time = datetime(2026, 5, 24, 12, 0, tzinfo=timezone.utc)
        msg = AwakeWindowDetector().compose_message(
            _family(),
            {"wake_time": wake_time, "awake_minutes": 95, "max_awake_minutes": 90},
        )
        assert "12:00" in msg
        assert "fussiness" in msg.lower()


# ---------------------------------------------------------------------------
# VitaminDDetector
# ---------------------------------------------------------------------------

class TestVitaminDDetector:
    async def test_fires_for_breastfeeding_family(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 9, 10, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.vitamin_d.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        fired, _ = await VitaminDDetector().should_fire(
            FAM_ID, AsyncMock(), _config(), _family(timezone_str="UTC")
        )
        assert fired

    async def test_no_fire_for_formula_family(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 9, 10, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.vitamin_d.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        fired, _ = await VitaminDDetector().should_fire(
            FAM_ID, AsyncMock(), _config(), _family(feeding_mode="formula_only", timezone_str="UTC")
        )
        assert not fired

    async def test_no_fire_outside_target_hour(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 14, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.vitamin_d.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        fired, _ = await VitaminDDetector().should_fire(
            FAM_ID, AsyncMock(), _config(), _family(timezone_str="UTC")
        )
        assert not fired


# ---------------------------------------------------------------------------
# VitaminKDetector
# ---------------------------------------------------------------------------

class TestVitaminKDetector:
    async def test_fires_within_90_days(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 9, 10, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.vitamin_k.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        young_dob = date.today() - timedelta(days=30)
        fired, _ = await VitaminKDetector().should_fire(
            FAM_ID, AsyncMock(), _config(), _family(baby_dob=young_dob, timezone_str="UTC")
        )
        assert fired

    async def test_auto_disables_after_90_days(self, monkeypatch):
        fixed = datetime(2026, 5, 24, 9, 10, tzinfo=timezone.utc)
        monkeypatch.setattr(
            "detectors.vitamin_k.datetime",
            type("dt", (), {"now": staticmethod(lambda tz=None: fixed)})(),
        )
        old_dob = date.today() - timedelta(days=91)
        fired, _ = await VitaminKDetector().should_fire(
            FAM_ID, AsyncMock(), _config(), _family(baby_dob=old_dob, timezone_str="UTC")
        )
        assert not fired
