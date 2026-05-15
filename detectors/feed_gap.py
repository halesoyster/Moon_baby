"""
moon_baby — feed_gap detector

Runs on a schedule (every 30 min). For each family with the feed_gap
detector enabled, checks whether the gap since the last logged feed
exceeds the configured threshold. If so — and there's no pending check
already waiting — it sends a friendly check-in via Telegram with two
inline buttons: dismiss or log a feed now.

Framing: this is a *data freshness* check, not a nag. The copy reflects that.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone

import asyncpg
import httpx
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("moon_baby.feed_gap")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"
SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")


# ---------------------------------------------------------------------------
# Telegram helpers
# ---------------------------------------------------------------------------

async def _send_with_buttons(chat_id: str, text: str, pending_id: str) -> None:
    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Got it, all good", "callback_data": f"skip:{pending_id}"},
            {"text": "📝 Log a feed now",   "callback_data": "log_feed"},
        ]]
    }
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{TELEGRAM_API}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "Markdown",
                "reply_markup": keyboard,
            },
        )
        if r.status_code != 200:
            log.warning("Telegram send failed for chat_id %s: %s", chat_id, r.text)


# ---------------------------------------------------------------------------
# Core detector logic
# ---------------------------------------------------------------------------

async def run_feed_gap_detector() -> None:
    """Entry point. Call this on a 30-min schedule."""
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping feed_gap detector")
        return

    conn = await asyncpg.connect(SUPABASE_DB_URL)
    try:
        await _check_all_families(conn)
    finally:
        await conn.close()


async def _check_all_families(conn: asyncpg.Connection) -> None:
    """
    Fetch all enabled feed_gap detectors (no RLS — service role, admin scan).
    For each, resolve the family and check the gap.
    """
    rows = await conn.fetch(
        """
        SELECT d.family_id, d.threshold_value, d.quiet_start, d.quiet_end
        FROM detectors d
        WHERE d.detector_id = 'feed_gap'
          AND d.enabled = TRUE
        """
    )
    log.info("feed_gap: checking %d families", len(rows))
    for row in rows:
        family_id = str(row["family_id"])
        threshold_hours = float(row["threshold_value"] or 4.0)
        quiet_start = row["quiet_start"]
        quiet_end = row["quiet_end"]
        try:
            await _check_family(conn, family_id, threshold_hours, quiet_start, quiet_end)
        except Exception as e:
            log.exception("feed_gap: error for family %s: %s", family_id, e)


async def _check_family(
    conn: asyncpg.Connection,
    family_id: str,
    threshold_hours: float,
    quiet_start,
    quiet_end,
) -> None:
    now = datetime.now(timezone.utc)

    # Quiet hours check
    if _is_quiet(now.time(), quiet_start, quiet_end):
        log.debug("feed_gap: quiet hours for family %s — skipping", family_id)
        return

    # Find most recent feed event for this family (admin scan, no RLS needed)
    row = await conn.fetchrow(
        """
        SELECT event_timestamp FROM events
        WHERE family_id = $1 AND event_type = 'feed'
        ORDER BY event_timestamp DESC
        LIMIT 1
        """,
        family_id,
    )

    if not row:
        log.debug("feed_gap: no feed events found for family %s", family_id)
        return

    last_feed: datetime = row["event_timestamp"]
    if last_feed.tzinfo is None:
        last_feed = last_feed.replace(tzinfo=timezone.utc)

    gap_hours = (now - last_feed).total_seconds() / 3600
    if gap_hours < threshold_hours:
        log.debug("feed_gap: gap %.1fh < threshold %.1fh for family %s", gap_hours, threshold_hours, family_id)
        return

    # Check for an already-pending memory for this family + detector
    existing = await conn.fetchrow(
        """
        SELECT pending_id FROM pending_memories
        WHERE family_id = $1
          AND detector_id = 'feed_gap'
          AND status = 'pending'
          AND expires_at > $2
        """,
        family_id,
        now,
    )
    if existing:
        log.debug("feed_gap: pending memory already exists for family %s — skipping", family_id)
        return

    # Write pending_memory row
    pending_id = str(uuid.uuid4())
    gap_rounded = round(gap_hours, 1)
    last_feed_local = last_feed.strftime("%-I:%M %p")
    proposed_text = (
        f"Last feed logged at {last_feed_local} ({gap_rounded}h ago). "
        "Caregiver checked in via feed_gap detector."
    )
    await conn.execute(
        """
        INSERT INTO pending_memories
            (pending_id, family_id, proposed_by, detector_id, section, proposed_text, status)
        VALUES ($1, $2, 'agent', 'feed_gap', 'baby_patterns', $3, 'pending')
        """,
        uuid.UUID(pending_id),
        family_id,
        proposed_text,
    )

    # Send check-in to all active members of this family
    members = await conn.fetch(
        "SELECT chat_id, name FROM members WHERE family_id = $1 AND active = TRUE",
        family_id,
    )

    message = (
        f"Hey — last feed I have on record was at *{last_feed_local}* "
        f"(*{gap_rounded} hours ago*). Any update since then?"
    )

    for m in members:
        await _send_with_buttons(m["chat_id"], message, pending_id)
        log.info(
            "feed_gap: sent check-in to %s (family %s, gap %.1fh)",
            m["name"], family_id, gap_hours,
        )

    # Update last_fired_at on the detector row
    await conn.execute(
        """
        UPDATE detectors SET last_fired_at = $1, updated_at = $1
        WHERE detector_id = 'feed_gap' AND family_id = $2
        """,
        now,
        family_id,
    )


def _is_quiet(now_time, quiet_start, quiet_end) -> bool:
    """Return True if now_time falls within the quiet window."""
    if quiet_start is None or quiet_end is None:
        return False
    if quiet_start <= quiet_end:
        return quiet_start <= now_time < quiet_end
    # Wraps midnight (e.g. 22:00–06:00)
    return now_time >= quiet_start or now_time < quiet_end


# ---------------------------------------------------------------------------
# Background scheduler integration
# ---------------------------------------------------------------------------

async def start_scheduler() -> None:
    """
    Runs the detector on a 30-minute loop. Call from the FastAPI lifespan
    or as a standalone process.

    Example (in main.py lifespan):
        import asyncio
        from detectors.feed_gap import start_scheduler
        asyncio.create_task(start_scheduler())
    """
    import asyncio

    while True:
        try:
            await run_feed_gap_detector()
        except Exception as e:
            log.exception("feed_gap scheduler error: %s", e)
        await asyncio.sleep(30 * 60)
