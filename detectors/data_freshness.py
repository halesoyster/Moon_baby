"""
moon_baby — data_freshness detector

Fires every hour during waking hours. If no event of any type has been
logged in the last N hours (default 3), sends a gentle check-in.

Voice: curious, not naggy. "Here's the last thing I have — anything since?"
"""

from __future__ import annotations

import asyncio
import json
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

log = logging.getLogger("moon_baby.detectors.data_freshness")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")


class DataFreshnessDetector(Detector):
    detector_id = "data_freshness"

    async def should_fire(
        self,
        family_id: str,
        conn: asyncpg.Connection,
        config: asyncpg.Record,
        family: asyncpg.Record,
    ) -> tuple[bool, dict | None]:
        now = datetime.now(timezone.utc)
        threshold_hours = float(config["threshold_value"] or 3.0)

        row = await conn.fetchrow(
            """
            SELECT event_type, event_timestamp, parsed_data
              FROM events
             WHERE family_id = $1
             ORDER BY event_timestamp DESC
             LIMIT 1
            """,
            uuid.UUID(family_id),
        )
        if not row:
            return False, None

        last_ts: datetime = row["event_timestamp"]
        if last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=timezone.utc)

        gap_hours = (now - last_ts).total_seconds() / 3600
        if gap_hours < threshold_hours:
            return False, None

        parsed = row["parsed_data"]
        if isinstance(parsed, str):
            parsed = json.loads(parsed)

        return True, {
            "last_event_type": row["event_type"],
            "last_event_time": last_ts,
            "gap_hours": gap_hours,
            "parsed_data": parsed,
        }

    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        tz = ZoneInfo(family["timezone"] or "UTC")
        local_time = context["last_event_time"].astimezone(tz).strftime("%-I:%M %p")
        gap_rounded = round(context["gap_hours"], 1)
        summary = _event_summary(context["last_event_type"], context["parsed_data"])
        return (
            f"Here's the last thing I have: {summary} at {local_time} "
            f"({gap_rounded}h ago). Anything since then I should know about?"
        )


def _event_summary(event_type: str, parsed_data: dict) -> str:
    if event_type == "feed":
        method = parsed_data.get("method", "feed")
        dur = parsed_data.get("duration_minutes")
        if dur:
            return f"a {method} ({dur} min)"
        return f"a {method}"
    if event_type == "sleep":
        dur = parsed_data.get("duration_minutes")
        if dur:
            return f"a {dur}-min nap"
        return "a nap"
    if event_type == "diaper":
        dtype = parsed_data.get("diaper_type", "diaper change")
        return f"a {dtype} diaper"
    if event_type == "supplement":
        return "a vitamin log"
    return f"a {event_type}"


_detector = DataFreshnessDetector()


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        "SELECT family_id FROM detectors WHERE detector_id = 'data_freshness' AND enabled = TRUE"
    )
    log.info("data_freshness: checking %d families", len(rows))
    for row in rows:
        try:
            await _detector.run(str(row["family_id"]), conn)
        except Exception:
            log.exception("data_freshness: error for family %s", row["family_id"])


async def run_data_freshness_detector() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping data_freshness detector")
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
    """Polls every hour."""
    while True:
        try:
            await run_data_freshness_detector()
        except Exception:
            log.exception("data_freshness scheduler error")
        await asyncio.sleep(60 * 60)
