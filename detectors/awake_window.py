"""
moon_baby — awake_window detector

Polls every 15 minutes. If the baby has been awake longer than the
age-appropriate max awake window, sends a gentle heads-up. Uses
SleepData.end_time as the wakeup timestamp; falls back to
event_timestamp + duration_minutes if end_time is absent.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import ssl
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import asyncpg
from dotenv import load_dotenv

from detectors.base import Detector
from detectors.baselines import awake_window_range_minutes, baby_age_weeks

load_dotenv()

log = logging.getLogger("moon_baby.detectors.awake_window")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")


class AwakeWindowDetector(Detector):
    detector_id = "awake_window"

    async def should_fire(
        self,
        family_id: str,
        conn: asyncpg.Connection,
        config: asyncpg.Record,
        family: asyncpg.Record,
    ) -> tuple[bool, dict | None]:
        now = datetime.now(timezone.utc)

        row = await conn.fetchrow(
            """
            SELECT event_timestamp, parsed_data
              FROM events
             WHERE family_id  = $1 AND event_type = 'sleep'
             ORDER BY event_timestamp DESC
             LIMIT 1
            """,
            uuid.UUID(family_id),
        )
        if not row:
            return False, None

        parsed = row["parsed_data"]
        if isinstance(parsed, str):
            parsed = json.loads(parsed)

        # Determine when the baby woke up
        wake_time: datetime | None = None

        end_time_raw = parsed.get("end_time")
        if end_time_raw:
            if isinstance(end_time_raw, str):
                wake_time = datetime.fromisoformat(end_time_raw)
            elif isinstance(end_time_raw, datetime):
                wake_time = end_time_raw

        if wake_time is None:
            duration = parsed.get("duration_minutes")
            if duration:
                start = row["event_timestamp"]
                if start.tzinfo is None:
                    start = start.replace(tzinfo=timezone.utc)
                wake_time = start + timedelta(minutes=int(duration))

        if wake_time is None:
            return False, None

        if wake_time.tzinfo is None:
            wake_time = wake_time.replace(tzinfo=timezone.utc)

        # Only fire if the baby is actually awake (wake_time is in the past)
        if wake_time > now:
            return False, None

        awake_minutes = (now - wake_time).total_seconds() / 60
        age_weeks = baby_age_weeks(family["baby_dob"])
        _, max_awake = awake_window_range_minutes(age_weeks)

        # Allow a threshold override from the detectors table
        override = config["threshold_value"]
        if override is not None:
            max_awake = int(override)

        if awake_minutes < max_awake:
            return False, None

        return True, {
            "wake_time": wake_time,
            "awake_minutes": awake_minutes,
            "max_awake_minutes": max_awake,
        }

    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        name = family["baby_name"]
        tz = ZoneInfo(family["timezone"] or "UTC")
        wake_local = context["wake_time"].astimezone(tz).strftime("%-I:%M %p")
        total_min = int(context["awake_minutes"])
        hours, mins = divmod(total_min, 60)
        duration_str = f"{hours}h {mins}m" if hours else f"{mins}m"
        return (
            f"{name}'s been awake since *{wake_local}* ({duration_str}) — "
            "fussiness window may be opening."
        )


_detector = AwakeWindowDetector()


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        "SELECT family_id FROM detectors WHERE detector_id = 'awake_window' AND enabled = TRUE"
    )
    log.info("awake_window: checking %d families", len(rows))
    for row in rows:
        try:
            await _detector.run(str(row["family_id"]), conn)
        except Exception:
            log.exception("awake_window: error for family %s", row["family_id"])


async def run_awake_window_detector() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping awake_window detector")
        return
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    conn = await asyncpg.connect(SUPABASE_DB_URL, ssl=ctx)
    try:
        await run_for_all_families(conn)
    finally:
        await conn.close()


async def start_scheduler() -> None:
    """Polls every 15 minutes."""
    while True:
        try:
            await run_awake_window_detector()
        except Exception:
            log.exception("awake_window scheduler error")
        await asyncio.sleep(15 * 60)
