"""
moon_baby — diaper_wet_low detector

Fires once daily at 6pm local family time if today's wet diaper count is
below threshold (default 6). AAP uses 6+ wet diapers/day as a hydration
signal in the first months.
"""

from __future__ import annotations

import asyncio
import logging
import os
import ssl
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import asyncpg
from dotenv import load_dotenv

from detectors.base import Detector

load_dotenv()

log = logging.getLogger("moon_baby.detectors.diaper_wet_low")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
_TARGET_HOUR = 18  # 6pm local
_DEFAULT_THRESHOLD = 6


class DiaperWetLowDetector(Detector):
    detector_id = "diaper_wet_low"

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

        if local_now.hour != _TARGET_HOUR:
            return False, None

        last_fired = config["last_fired_at"]
        if last_fired:
            if last_fired.tzinfo is None:
                last_fired = last_fired.replace(tzinfo=timezone.utc)
            if last_fired.astimezone(tz).date() == local_now.date():
                return False, None

        threshold = int(config["threshold_value"] or _DEFAULT_THRESHOLD)

        local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        utc_midnight = local_midnight.astimezone(timezone.utc)

        row = await conn.fetchrow(
            """
            SELECT COUNT(*) AS wet_count
              FROM events
             WHERE family_id  = $1
               AND event_type = 'diaper'
               AND parsed_data->>'diaper_type' IN ('wet', 'both')
               AND event_timestamp >= $2
               AND event_timestamp <  $3
            """,
            uuid.UUID(family_id),
            utc_midnight,
            now,
        )
        wet_count = int(row["wet_count"])

        if wet_count >= threshold:
            return False, None

        return True, {"wet_count": wet_count, "threshold": threshold}

    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        n = context["wet_count"]
        return (
            f"Only *{n} wet diaper{'s' if n != 1 else ''}* logged today. "
            "AAP suggests 6+ as a healthy hydration sign. "
            "Any chance there were more you didn't log?"
        )


_detector = DiaperWetLowDetector()


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        "SELECT family_id FROM detectors WHERE detector_id = 'diaper_wet_low' AND enabled = TRUE"
    )
    log.info("diaper_wet_low: checking %d families", len(rows))
    for row in rows:
        try:
            await _detector.run(str(row["family_id"]), conn)
        except Exception:
            log.exception("diaper_wet_low: error for family %s", row["family_id"])


async def run_diaper_wet_low_detector() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping diaper_wet_low detector")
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
    """Polls every hour; fires once per day at 6pm local time."""
    while True:
        try:
            await run_diaper_wet_low_detector()
        except Exception:
            log.exception("diaper_wet_low scheduler error")
        await asyncio.sleep(60 * 60)
