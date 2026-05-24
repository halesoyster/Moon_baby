"""
moon_baby — feed_count_eod detector

Fires once daily at 8pm local family time. Reports the day's feed count
vs. AAP baseline for the baby's age. Always fires (no threshold condition)
so parents get a daily anchor even on good days.
"""

from __future__ import annotations

import asyncio
import logging
import os
import ssl
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import asyncpg
from dotenv import load_dotenv

from detectors.base import Detector
from detectors.baselines import baby_age_weeks, feed_count_range

load_dotenv()

log = logging.getLogger("moon_baby.detectors.feed_count_eod")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
_TARGET_HOUR = 20  # 8pm local


class FeedCountEodDetector(Detector):
    detector_id = "feed_count_eod"

    async def should_fire(
        self,
        family_id: str,
        conn: asyncpg.Connection,
        config: asyncpg.Record,
        family: asyncpg.Record,
    ) -> tuple[bool, dict | None]:
        now = datetime.now(timezone.utc)
        tz = ZoneInfo(family["timezone"] or "UTC")
        local_now = now.astimezone(tz)

        # Only fire during the 8pm hour
        if local_now.hour != _TARGET_HOUR:
            return False, None

        # Skip if already fired today in local time
        last_fired = config["last_fired_at"]
        if last_fired:
            if last_fired.tzinfo is None:
                last_fired = last_fired.replace(tzinfo=timezone.utc)
            if last_fired.astimezone(tz).date() == local_now.date():
                return False, None

        # Count today's feeds (local midnight → now)
        local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        utc_midnight = local_midnight.astimezone(timezone.utc)

        row = await conn.fetchrow(
            """
            SELECT COUNT(*) AS feed_count
              FROM events
             WHERE family_id   = $1
               AND event_type  = 'feed'
               AND event_timestamp >= $2
               AND event_timestamp <  $3
            """,
            uuid.UUID(family_id),
            utc_midnight,
            now,
        )
        feed_count = int(row["feed_count"])

        age_weeks = baby_age_weeks(family["baby_dob"])
        low, high = feed_count_range(age_weeks)

        return True, {
            "feed_count": feed_count,
            "rec_min": low,
            "rec_max": high,
        }

    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        name = family["baby_name"]
        n = context["feed_count"]
        lo = context["rec_min"]
        hi = context["rec_max"]

        if n < lo:
            note = "A bit low — any feeds you might not have logged?"
        elif n > hi:
            note = "Higher than usual — sounds like a hungry day."
        else:
            note = "Right in the sweet spot."

        return (
            f"{name} had *{n} feed{'s' if n != 1 else ''}* today. "
            f"AAP recommends {lo}–{hi} at this age. {note}"
        )


_detector = FeedCountEodDetector()


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        "SELECT family_id FROM detectors WHERE detector_id = 'feed_count_eod' AND enabled = TRUE"
    )
    log.info("feed_count_eod: checking %d families", len(rows))
    for row in rows:
        try:
            await _detector.run(str(row["family_id"]), conn)
        except Exception:
            log.exception("feed_count_eod: error for family %s", row["family_id"])


async def run_feed_count_eod_detector() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping feed_count_eod detector")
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
    """Polls every hour; fires once per day at 8pm local time."""
    while True:
        try:
            await run_feed_count_eod_detector()
        except Exception:
            log.exception("feed_count_eod scheduler error")
        await asyncio.sleep(60 * 60)
