"""
moon_baby — vitamin_k detector

Same shape as vitamin_d. Auto-disables after baby_dob + 90 days — the
standard window for oral vitamin K supplementation. The should_fire check
enforces the age cutoff; no manual disabling required.
"""

from __future__ import annotations

import asyncio
import logging
import os
import ssl
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import asyncpg
from dotenv import load_dotenv

from detectors.base import Detector

load_dotenv()

log = logging.getLogger("moon_baby.detectors.vitamin_k")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
_TARGET_HOUR = 9
_CUTOFF_DAYS = 90
_VITAMIN_K_MODES = {"breastfeeding_only", "combo"}


class VitaminKDetector(Detector):
    detector_id = "vitamin_k"

    async def should_fire(
        self,
        family_id: str,
        conn: asyncpg.Connection,
        config: asyncpg.Record,
        family: asyncpg.Record,
    ) -> tuple[bool, dict | None]:
        # Auto-disable after 90 days — checked every run, not just at provisioning
        days_old = (date.today() - family["baby_dob"]).days
        if days_old > _CUTOFF_DAYS:
            return False, None

        if family["feeding_mode"] not in _VITAMIN_K_MODES:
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

        return True, {"days_old": days_old}

    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        return "Vitamin K drops time 🌙"


_detector = VitaminKDetector()


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        "SELECT family_id FROM detectors WHERE detector_id = 'vitamin_k' AND enabled = TRUE"
    )
    log.info("vitamin_k: checking %d families", len(rows))
    for row in rows:
        try:
            await _detector.run(str(row["family_id"]), conn)
        except Exception:
            log.exception("vitamin_k: error for family %s", row["family_id"])


async def run_vitamin_k_detector() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping vitamin_k detector")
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
            await run_vitamin_k_detector()
        except Exception:
            log.exception("vitamin_k scheduler error")
        await asyncio.sleep(60 * 60)
