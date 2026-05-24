"""
moon_baby — feed_gap detector

Fires on a 30-minute schedule. For each enabled family, checks whether the
gap since the last logged feed exceeds the configured threshold. If so,
sends a friendly check-in via Telegram using the standard proposal flow
(Save / Edit / Skip).

Framing: data-freshness check, not a nag.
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

log = logging.getLogger("moon_baby.detectors.feed_gap")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")


class FeedGapDetector(Detector):
    detector_id = "feed_gap"

    async def should_fire(
        self,
        family_id: str,
        conn: asyncpg.Connection,
        config: asyncpg.Record,
        family: asyncpg.Record,
    ) -> tuple[bool, dict | None]:
        now = datetime.now(timezone.utc)
        threshold_hours = float(config["threshold_value"] or 4.0)

        row = await conn.fetchrow(
            """
            SELECT event_timestamp FROM events
             WHERE family_id  = $1 AND event_type = 'feed'
             ORDER BY event_timestamp DESC
             LIMIT 1
            """,
            uuid.UUID(family_id),
        )
        if not row:
            return False, None

        last_feed: datetime = row["event_timestamp"]
        if last_feed.tzinfo is None:
            last_feed = last_feed.replace(tzinfo=timezone.utc)

        gap_hours = (now - last_feed).total_seconds() / 3600
        if gap_hours < threshold_hours:
            return False, None

        return True, {"last_feed": last_feed, "gap_hours": gap_hours}

    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        tz = ZoneInfo(family["timezone"] or "UTC")
        last_feed_local = context["last_feed"].astimezone(tz).strftime("%-I:%M %p")
        gap_rounded = round(context["gap_hours"], 1)
        return (
            f"Hey — last feed I have on record was at *{last_feed_local}* "
            f"(*{gap_rounded} hours ago*). Any update since then?"
        )


_detector = FeedGapDetector()


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    """Scan all families with feed_gap enabled and run the detector for each."""
    rows = await conn.fetch(
        "SELECT family_id FROM detectors WHERE detector_id = 'feed_gap' AND enabled = TRUE"
    )
    log.info("feed_gap: checking %d families", len(rows))
    for row in rows:
        family_id = str(row["family_id"])
        try:
            await _detector.run(family_id, conn)
        except Exception:
            log.exception("feed_gap: error for family %s", family_id)


async def run_feed_gap_detector() -> None:
    """Entry point called by the scheduler."""
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping feed_gap detector")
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
    """
    Runs the detector on a 30-minute loop. Call from the FastAPI lifespan
    or as a standalone process.

    Example (in main.py lifespan):
        from detectors.feed_gap import start_scheduler
        asyncio.create_task(start_scheduler())
    """
    while True:
        try:
            await run_feed_gap_detector()
        except Exception:
            log.exception("feed_gap scheduler error")
        await asyncio.sleep(30 * 60)
