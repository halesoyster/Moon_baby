"""
moon_baby — End-of-day reconcile recap

Fires once daily at 8pm local family time. Sends a warm Telegram message to
all active family members with a chronological timeline of today's events,
daily totals, and an explicit invitation to correct anything via tap or voice note.

This replaces the retired real-time detectors (feed_gap, data_freshness,
awake_window, diaper_wet_low). The correction path is handled by the existing
write-then-fix corrector (api/event_corrector.py) — parents just reply normally.

Architecture: admin role (BYPASSRLS), explicit family_id filter on all queries.
Messages are sent directly to Telegram — no pending_memories / Save/Edit/Skip flow.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import ssl
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import asyncpg
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("moon_baby.jobs.eod_recap")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
_TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"
_TARGET_HOUR = 20  # 8pm local


# ---------------------------------------------------------------------------
# Event formatting — deterministic, no LLM needed
# ---------------------------------------------------------------------------

def _format_event_line(event_type: str, parsed: dict) -> str:
    """One-line event description for the timeline bullet."""
    parsed = parsed or {}
    if event_type == "feed":
        method = parsed.get("method")
        if method == "bottle":
            vol = parsed.get("volume_oz")
            return f"{vol:g} oz bottle" if vol else "bottle feed"
        if method == "breast":
            parts: list[str] = []
            dur = parsed.get("duration_minutes")
            if dur:
                parts.append(f"{int(dur)} min")
            side = parsed.get("side")
            if side == "both":
                parts.append("both sides")
            elif side:
                parts.append(f"{side} side")
            inner = ", ".join(parts)
            return f"breast feed ({inner})" if inner else "breast feed"
        if method == "solid":
            return "solids"
        return "feed"
    if event_type == "sleep":
        dur = parsed.get("duration_minutes")
        if dur:
            h, m = divmod(int(dur), 60)
            dur_str = f"{h}h {m}m" if (h and m) else (f"{h}h" if h else f"{m}m")
            return f"nap ({dur_str})"
        if parsed.get("start_time") and not parsed.get("end_time"):
            return "nap (ongoing)"
        return "sleep"
    if event_type == "diaper":
        dtype = parsed.get("diaper_type", "")
        if dtype == "both":
            return "wet + dirty diaper"
        if dtype == "wet":
            return "wet diaper"
        if dtype == "dirty":
            return "dirty diaper"
        return "diaper"
    if event_type == "supplement":
        kind = parsed.get("kind") or parsed.get("name", "")
        if kind == "vitamin_d":
            return "Vitamin D"
        if kind == "vitamin_k":
            return "Vitamin K"
        return kind.replace("_", " ").title() if kind else "supplement"
    return event_type


def _format_duration(minutes: int | None) -> str | None:
    if not minutes:
        return None
    h, m = divmod(int(minutes), 60)
    if h and m:
        return f"{h}h {m}m"
    return f"{h}h" if h else f"{m}m"


def _compose_message(
    *,
    baby_name: str,
    events: list[dict],  # [{local_time, event_type, parsed_data}], chronological
    total_feeds: int,
    total_sleep_min: int,
    nap_count: int,
    wet_diapers: int,
    dirty_diapers: int,
) -> str:
    """
    Compose the EOD recap message. Pure function — no DB or LLM call.
    Returns a Telegram-safe Markdown string.
    """
    if not events:
        return (
            f"Nothing logged for {baby_name} today — anything you want to add before tomorrow?"
        )

    lines = [f"Here's how {baby_name}'s day went 🍼", ""]

    # Timeline
    for ev in events:
        line = _format_event_line(ev["event_type"], ev["parsed_data"])
        lines.append(f"• {ev['local_time']} — {line}")

    # Totals line
    totals: list[str] = []
    if total_feeds:
        totals.append(f"{total_feeds} feed{'s' if total_feeds != 1 else ''}")
    sleep_str = _format_duration(total_sleep_min)
    if sleep_str:
        nap_suffix = f" ({nap_count} naps)" if nap_count > 1 else ""
        totals.append(f"{sleep_str}{nap_suffix} sleep")
    diaper_parts: list[str] = []
    if wet_diapers:
        diaper_parts.append(f"{wet_diapers} wet")
    if dirty_diapers:
        diaper_parts.append(f"{dirty_diapers} dirty")
    if diaper_parts:
        totals.append(" · ".join(diaper_parts))

    if totals:
        lines.append("")
        lines.append(" · ".join(totals))

    lines.append("")
    lines.append("Tap anything that looks off — or just send me a voice note — and I'll fix it. 💛")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# DB helpers — admin role, explicit family_id filter
# ---------------------------------------------------------------------------

async def _today_events(
    family_id: str,
    start: datetime,
    end: datetime,
    tz_str: str,
    conn: asyncpg.Connection,
) -> list[dict]:
    """Fetch today's events in chronological order for the timeline block."""
    rows = await conn.fetch(
        """
        SELECT event_timestamp, event_type, parsed_data
          FROM events
         WHERE family_id = $1
           AND event_timestamp >= $2
           AND event_timestamp <  $3
         ORDER BY event_timestamp
        """,
        family_id, start, end,
    )
    tz = ZoneInfo(tz_str or "UTC")
    out: list[dict] = []
    for r in rows:
        parsed = r["parsed_data"] or {}
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        dt = r["event_timestamp"]
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        out.append({
            "local_time": dt.astimezone(tz).strftime("%-I:%M %p"),
            "event_type": r["event_type"],
            "parsed_data": parsed,
        })
    return out


async def _aggregate_today(
    family_id: str,
    start: datetime,
    end: datetime,
    conn: asyncpg.Connection,
) -> dict:
    """Return totals for feeds, sleep, and diapers for the recap footer."""
    feed_row = await conn.fetchrow(
        """
        SELECT COUNT(*)::int AS feed_count
          FROM events
         WHERE family_id  = $1
           AND event_type = 'feed'
           AND event_timestamp >= $2
           AND event_timestamp <  $3
        """,
        family_id, start, end,
    )
    sleep_row = await conn.fetchrow(
        """
        SELECT
            COUNT(*)::int                                               AS nap_count,
            COALESCE(SUM((parsed_data->>'duration_minutes')::int), 0)  AS total_min
          FROM events
         WHERE family_id  = $1
           AND event_type = 'sleep'
           AND event_timestamp >= $2
           AND event_timestamp <  $3
        """,
        family_id, start, end,
    )
    diaper_row = await conn.fetchrow(
        """
        SELECT
            COUNT(*) FILTER (WHERE parsed_data->>'diaper_type' IN ('wet', 'both'))   AS wet,
            COUNT(*) FILTER (WHERE parsed_data->>'diaper_type' IN ('dirty', 'both')) AS dirty
          FROM events
         WHERE family_id  = $1
           AND event_type = 'diaper'
           AND event_timestamp >= $2
           AND event_timestamp <  $3
        """,
        family_id, start, end,
    )
    return {
        "total_feeds":    feed_row["feed_count"],
        "total_sleep_min": int(sleep_row["total_min"]),
        "nap_count":      int(sleep_row["nap_count"]),
        "wet_diapers":    int(diaper_row["wet"]),
        "dirty_diapers":  int(diaper_row["dirty"]),
    }


async def _already_sent_today(
    family_id: str, local_date_str: str, conn: asyncpg.Connection
) -> bool:
    row = await conn.fetchrow(
        """
        SELECT 1 FROM audit_log
         WHERE family_id = $1::uuid
           AND action = 'eod_recap_sent'
           AND new_value LIKE $2
        """,
        family_id, f"eod_recap:{local_date_str}%",
    )
    return row is not None


# ---------------------------------------------------------------------------
# Telegram helper
# ---------------------------------------------------------------------------

async def _send_telegram(chat_id: str, text: str) -> bool:
    import httpx
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{_TELEGRAM_API}/sendMessage",
            json={"chat_id": chat_id, "text": text},
        )
        if r.status_code != 200:
            log.warning("eod_recap: Telegram send failed for chat %s: %s", chat_id, r.text)
            return False
        return True


# ---------------------------------------------------------------------------
# Main job logic
# ---------------------------------------------------------------------------

async def run_eod_recap(family_id: str, conn: asyncpg.Connection) -> None:
    """Run the EOD reconcile recap for one family. Caller provides an admin conn."""
    now = datetime.now(timezone.utc)

    family = await conn.fetchrow(
        "SELECT baby_name, timezone FROM families WHERE family_id = $1",
        family_id,
    )
    if not family:
        return

    tz_str = family["timezone"] or "UTC"
    tz = ZoneInfo(tz_str)
    local_now = now.astimezone(tz)

    if local_now.hour != _TARGET_HOUR:
        return

    local_date_str = local_now.date().isoformat()

    if await _already_sent_today(family_id, local_date_str, conn):
        log.debug("eod_recap: already sent today for family %s", family_id)
        return

    # Today: local midnight → now
    start_utc = local_now.replace(
        hour=0, minute=0, second=0, microsecond=0
    ).astimezone(timezone.utc)

    events = await _today_events(family_id, start_utc, now, tz_str, conn)
    agg = await _aggregate_today(family_id, start_utc, now, conn)

    message = _compose_message(
        baby_name=family["baby_name"],
        events=events,
        **agg,
    )

    members = await conn.fetch(
        "SELECT chat_id FROM members WHERE family_id = $1 AND active = TRUE",
        family_id,
    )
    any_sent = any(
        [await _send_telegram(m["chat_id"], message) for m in members]
    )

    await conn.execute(
        """
        INSERT INTO audit_log (family_id, action, new_value)
        VALUES ($1, 'eod_recap_sent', $2)
        """,
        family_id,
        f"eod_recap:{local_date_str}",
    )

    log.info(
        "eod_recap: sent for family %s (%s), %d events, %d members",
        family_id, local_date_str, len(events), len(members),
    )


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch("SELECT family_id FROM families")
    log.info("eod_recap: checking %d families", len(rows))
    for row in rows:
        family_id = str(row["family_id"])
        try:
            await run_eod_recap(family_id, conn)
        except Exception:
            log.exception("eod_recap: error for family %s", family_id)


async def run_eod_recap_job() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping eod_recap job")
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
    """Polls every hour; fires once per day at 8pm local time per family."""
    while True:
        try:
            await run_eod_recap_job()
        except Exception:
            log.exception("eod_recap scheduler error")
        await asyncio.sleep(60 * 60)
