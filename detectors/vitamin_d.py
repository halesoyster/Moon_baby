"""
moon_baby — vitamin_d detector

Fires once daily at 9am local family time, but only for families where
feeding_mode is breastfeeding_only or combo (formula-fed babies get
sufficient vitamin D from formula). Logs a supplement event on Save.
"""

from __future__ import annotations

import asyncio
import logging
import os
import ssl
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import asyncpg
from dotenv import load_dotenv

from detectors.base import Detector

load_dotenv()

log = logging.getLogger("moon_baby.detectors.vitamin_d")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
_TARGET_HOUR = 9
_VITAMIN_D_MODES = {"breastfeeding_only", "combo"}


class VitaminDDetector(Detector):
    detector_id = "vitamin_d"

    async def should_fire(
        self,
        family_id: str,
        conn: asyncpg.Connection,
        config: asyncpg.Record,
        family: asyncpg.Record,
    ) -> tuple[bool, dict | None]:
        # Only relevant for breastfed / combo families
        if family["feeding_mode"] not in _VITAMIN_D_MODES:
            return False, None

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

        return True, {}

    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        return "Vitamin D drops time 🌙"


_detector = VitaminDDetector()


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        "SELECT family_id FROM detectors WHERE detector_id = 'vitamin_d' AND enabled = TRUE"
    )
    log.info("vitamin_d: checking %d families", len(rows))
    for row in rows:
        try:
            await _detector.run(str(row["family_id"]), conn)
        except Exception:
            log.exception("vitamin_d: error for family %s", row["family_id"])


async def run_vitamin_d_detector() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping vitamin_d detector")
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
    """Polls every hour; fires once per day at 9am local time."""
    while True:
        try:
            await run_vitamin_d_detector()
        except Exception:
            log.exception("vitamin_d scheduler error")
        await asyncio.sleep(60 * 60)
