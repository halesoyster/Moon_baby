"""
moon_baby — Daily summary newsletter

Fires once daily at 8pm local family time. Aggregates the day's events via
SQL (feeds, sleep, diapers, notable activity), calls Claude to render a warm
Telegram message, stores the result in the `newsletters` table, and delivers
it to all active members.

Architecture note: this job runs as the postgres admin role (BYPASSRLS) and
filters every query by family_id explicitly. set_rls_context() is not called
here — same pattern as detector jobs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import ssl
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import anthropic
import asyncpg
from dotenv import load_dotenv

from agent.summary_prompt import build_summary_render_prompt
from detectors.baselines import baby_age_weeks, feed_count_range
from jobs.email_delivery import build_subject, send_newsletter_email

load_dotenv()

log = logging.getLogger("moon_baby.jobs.daily_summary")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
_TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"
_CLAUDE_MODEL = "claude-sonnet-4-6"
_TARGET_HOUR = 20  # 8pm local


# ---------------------------------------------------------------------------
# Pure helpers — no DB, easy to test
# ---------------------------------------------------------------------------

def _local_day_bounds(tz_str: str, ref_dt: datetime) -> tuple[datetime, datetime]:
    """
    Return (local_midnight_utc, local_8pm_utc) for the day containing ref_dt.
    Used as the query window for today's events.
    """
    tz = ZoneInfo(tz_str or "UTC")
    local = ref_dt.astimezone(tz)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    eod = local.replace(hour=_TARGET_HOUR, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc), eod.astimezone(timezone.utc)


def _yesterday_bounds(tz_str: str, ref_dt: datetime) -> tuple[datetime, datetime]:
    """
    Return (yesterday_start_utc, yesterday_end_utc) for a full prior day.
    Used for the 'vs. yesterday' comparison line.
    """
    tz = ZoneInfo(tz_str or "UTC")
    local = ref_dt.astimezone(tz) - timedelta(days=1)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = local.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _format_duration(minutes: int | None) -> str | None:
    """Convert a minute count to a human-readable string. Returns None if falsy."""
    if not minutes:
        return None
    h, m = divmod(int(minutes), 60)
    if h and m:
        return f"{h}h {m}m"
    if h:
        return f"{h}h"
    return f"{m}m"


def _compute_gaps(timestamps: list[datetime]) -> tuple[float | None, float | None]:
    """
    Given a sorted list of event timestamps, return (longest_gap_h, shortest_gap_h).
    Returns (None, None) if fewer than 2 events.
    """
    if len(timestamps) < 2:
        return None, None
    gaps = [
        (timestamps[i + 1] - timestamps[i]).total_seconds() / 3600
        for i in range(len(timestamps) - 1)
    ]
    return round(max(gaps), 1), round(min(gaps), 1)


def _assess_feeds(count: int, age_weeks: float) -> dict:
    lo, hi = feed_count_range(age_weeks)
    if count < lo:
        assessment = "low"
    elif count > hi:
        assessment = "high"
    else:
        assessment = "on track"
    return {"min": lo, "max": hi, "assessment": assessment}


# ---------------------------------------------------------------------------
# SQL aggregation helpers — admin role, explicit family_id filter
# ---------------------------------------------------------------------------

async def _agg_feeds(
    family_id: str, start: datetime, end: datetime, conn: asyncpg.Connection
) -> dict:
    rows = await conn.fetch(
        """
        SELECT event_timestamp,
               (parsed_data->>'duration_minutes')::int   AS dur_min,
               (parsed_data->>'volume_oz')::float        AS vol_oz
          FROM events
         WHERE family_id  = $1
           AND event_type = 'feed'
           AND event_timestamp >= $2
           AND event_timestamp <  $3
         ORDER BY event_timestamp
        """,
        family_id, start, end,
    )
    if not rows:
        return {"count": 0, "total_nursing_min": None, "total_bottle_oz": None,
                "longest_gap_h": None, "shortest_gap_h": None}

    timestamps = [r["event_timestamp"] for r in rows]
    longest, shortest = _compute_gaps(timestamps)

    nursing_min = sum(r["dur_min"] for r in rows if r["dur_min"]) or None
    bottle_oz = sum(r["vol_oz"] for r in rows if r["vol_oz"]) or None

    return {
        "count": len(rows),
        "total_nursing_min": nursing_min,
        "total_bottle_oz": round(bottle_oz, 1) if bottle_oz else None,
        "longest_gap_h": longest,
        "shortest_gap_h": shortest,
    }


async def _agg_sleep(
    family_id: str, start: datetime, end: datetime, conn: asyncpg.Connection
) -> dict:
    row = await conn.fetchrow(
        """
        SELECT
            COUNT(*)::int                                               AS nap_count,
            COALESCE(SUM((parsed_data->>'duration_minutes')::int), 0)  AS total_min,
            MAX((parsed_data->>'duration_minutes')::int)               AS longest_stretch_min
          FROM events
         WHERE family_id  = $1
           AND event_type = 'sleep'
           AND event_timestamp >= $2
           AND event_timestamp <  $3
        """,
        family_id, start, end,
    )
    return {
        "nap_count": row["nap_count"],
        "total_min": row["total_min"],
        "longest_stretch_min": row["longest_stretch_min"],
    }


async def _agg_diapers(
    family_id: str, start: datetime, end: datetime, conn: asyncpg.Connection
) -> dict:
    row = await conn.fetchrow(
        """
        SELECT
            COUNT(*) FILTER (WHERE parsed_data->>'diaper_type' IN ('wet', 'both'))  AS wet,
            COUNT(*) FILTER (WHERE parsed_data->>'diaper_type' IN ('dirty', 'both')) AS dirty
          FROM events
         WHERE family_id  = $1
           AND event_type = 'diaper'
           AND event_timestamp >= $2
           AND event_timestamp <  $3
        """,
        family_id, start, end,
    )
    return {"wet": int(row["wet"]), "dirty": int(row["dirty"])}


def _summarize_event(event_type: str, parsed: dict | None) -> str:
    """
    One-line per-event summary for the detailed appendix. Reads from
    parsed_data JSONB. Forgiving — returns 'logged' if shape is missing.
    """
    parsed = parsed or {}
    if event_type == "feed":
        method = parsed.get("method")
        if method == "breast":
            parts = []
            dur = parsed.get("duration_minutes")
            if dur:
                parts.append(f"{int(dur)}m")
            parts.append("breast")
            side = parsed.get("side")
            if side:
                parts.append(f"({side})")
            return " ".join(parts) or "breast feed"
        if method == "bottle":
            parts = []
            vol = parsed.get("volume_oz")
            if vol:
                # Show 1 decimal only when needed
                vol_s = f"{vol:g}"
                parts.append(f"{vol_s}oz")
            parts.append("bottle")
            return " ".join(parts) or "bottle feed"
        if method == "solid":
            return "solids"
        return "feed"
    if event_type == "sleep":
        dur = parsed.get("duration_minutes")
        if dur:
            h, m = divmod(int(dur), 60)
            if h and m:
                return f"{h}h {m}m"
            return f"{h}h" if h else f"{m}m"
        return "sleep"
    if event_type == "diaper":
        kind = parsed.get("diaper_type")
        return kind or "diaper"
    if event_type == "supplement":
        kind = parsed.get("kind") or parsed.get("name")
        if kind == "vitamin_d":
            return "Vitamin D"
        if kind == "vitamin_k":
            return "Vitamin K"
        return _esc_supp(kind) if kind else "supplement"
    return event_type


def _esc_supp(s: str) -> str:
    """Tiny helper for supplement kind names — title-case, underscores → spaces."""
    return s.replace("_", " ").title()


async def _fetch_events_by_type(
    family_id: str,
    start: datetime,
    end: datetime,
    tz_str: str,
    conn: asyncpg.Connection,
) -> dict:
    """
    Pull today's events with member attribution, grouped by event_type and
    sorted chronologically within each group. Returns the dict shape that
    jobs/email_delivery._event_list_block expects:
      {feed: [{time_local, summary, member_name}, ...], sleep: [...], ...}
    """
    rows = await conn.fetch(
        """
        SELECT e.event_type, e.event_timestamp, e.parsed_data,
               m.name AS member_name
          FROM events e
          JOIN members m ON m.member_id = e.logged_by_member_id
         WHERE e.family_id = $1
           AND e.event_timestamp >= $2
           AND e.event_timestamp <  $3
         ORDER BY e.event_timestamp
        """,
        family_id, start, end,
    )
    tz = ZoneInfo(tz_str or "UTC")
    out: dict[str, list] = {}
    for r in rows:
        local_t = r["event_timestamp"].astimezone(tz)
        parsed = r["parsed_data"]
        # parsed_data is JSONB — asyncpg returns it as already-decoded dict
        # if you registered a codec, otherwise as a JSON string. Be tolerant.
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        kind = r["event_type"]
        out.setdefault(kind, []).append({
            "time_local": local_t.strftime("%H:%M"),
            "summary": _summarize_event(kind, parsed),
            "member_name": r["member_name"],
        })
    return out


async def _agg_notable(
    family_id: str, start: datetime, end: datetime, conn: asyncpg.Connection
) -> dict:
    """
    Counts from audit_log. No RLS on this table — admin access is fine here.
    family_id is a UUID column in audit_log (not a FK, but same type).
    """
    row = await conn.fetchrow(
        """
        SELECT
            COUNT(*) FILTER (WHERE action = 'detector_fired')    AS detector_fires,
            COUNT(*) FILTER (WHERE action = 'memory_confirmed')  AS memories_confirmed
          FROM audit_log
         WHERE family_id = $1::uuid
           AND created_at >= $2
           AND created_at <  $3
        """,
        family_id, start, end,
    )
    return {
        "detector_fires": int(row["detector_fires"]),
        "memories_confirmed": int(row["memories_confirmed"]),
    }


async def _already_sent_today(
    family_id: str, local_date_str: str, conn: asyncpg.Connection
) -> bool:
    """True if a daily newsletter was already sent for this family today."""
    row = await conn.fetchrow(
        """
        SELECT 1 FROM newsletters
         WHERE family_id   = $1
           AND frequency   = 'daily'
           AND period_start = $2::date
        """,
        family_id, local_date_str,
    )
    return row is not None


# ---------------------------------------------------------------------------
# Claude rendering
# ---------------------------------------------------------------------------

async def _render_via_claude(
    system_prompt: str,
    data: dict,
    api_key: str,
) -> str:
    client = anthropic.Anthropic(api_key=api_key)
    response = await asyncio.to_thread(
        client.messages.create,
        model=_CLAUDE_MODEL,
        max_tokens=600,
        system=system_prompt,
        messages=[{"role": "user", "content": json.dumps(data, default=str)}],
    )
    return response.content[0].text.strip()


# ---------------------------------------------------------------------------
# Telegram send helper (no httpx import in detector layer; fine to repeat)
# ---------------------------------------------------------------------------

async def _send_telegram(chat_id: str, text: str) -> bool:
    import httpx
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{_TELEGRAM_API}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"},
        )
        if r.status_code != 200:
            log.warning("Telegram send failed for chat %s: %s", chat_id, r.text)
            return False
        return True


async def _deliver_to_member(
    *,
    channel: str,
    member,  # asyncpg.Record with chat_id, email
    content: str,
    subject: str,
    date_label: str,
    render_data: dict | None = None,
    agent_name: str | None = None,
    events_by_type: dict | None = None,
) -> bool:
    """
    Dispatch a newsletter to one member per the family's newsletter_channel.

    Returns True if at least one channel succeeded for this member.

    Rules (see ADR-0002):
      - 'telegram': send Telegram only.
      - 'email':    send email only. If member has no email recorded, log a
                    WARN and fall back to Telegram (a single-channel family
                    should not have a silent delivery hole).
      - 'both':     send both. Success is OR — at least one succeeded.

    `render_data` is the structured payload that lets the email renderer
    produce KPI cards + AAP pill + delta arrows. Telegram is unaffected.
    """
    chat_id = member["chat_id"]
    email = member["email"]

    if channel == "telegram":
        return await _send_telegram(chat_id, content)

    if channel == "email":
        if not email:
            log.warning(
                "daily_summary: family on 'email' channel but member chat=%s "
                "has no email recorded; falling back to Telegram",
                chat_id,
            )
            return await _send_telegram(chat_id, content)
        return await send_newsletter_email(
            to_email=email,
            subject=subject,
            body_text=content,
            date_label=date_label,
            render_data=render_data,
            agent_name=agent_name,
            events_by_type=events_by_type,
        )

    if channel == "both":
        tg_ok = await _send_telegram(chat_id, content)
        em_ok = False
        if email:
            em_ok = await send_newsletter_email(
                to_email=email,
                subject=subject,
                body_text=content,
                date_label=date_label,
                render_data=render_data,
                agent_name=agent_name,
                events_by_type=events_by_type,
            )
        else:
            log.info(
                "daily_summary: 'both' channel but member chat=%s has no "
                "email; Telegram-only for this member",
                chat_id,
            )
        return tg_ok or em_ok

    log.error("daily_summary: unknown newsletter_channel %r; skipping send",
              channel)
    return False


# ---------------------------------------------------------------------------
# Main job logic
# ---------------------------------------------------------------------------

async def run_daily_summary(family_id: str, conn: asyncpg.Connection) -> None:
    """Run the daily summary job for one family. Caller provides an admin conn."""
    now = datetime.now(timezone.utc)

    # Load family row
    family = await conn.fetchrow(
        """
        SELECT family_id, baby_name, baby_dob, timezone,
               newsletter_frequency, newsletter_channel, daily_detail,
               agent_name, persona_tone, feeding_mode
          FROM families
         WHERE family_id = $1
        """,
        family_id,
    )
    if not family:
        return

    freq = family["newsletter_frequency"] or "weekly"
    if freq == "none":
        return

    channel = family["newsletter_channel"] or "telegram"
    detail_mode = family["daily_detail"] or "brief"

    tz = ZoneInfo(family["timezone"] or "UTC")
    local_now = now.astimezone(tz)

    # Only fire during the 8pm hour
    if local_now.hour != _TARGET_HOUR:
        return

    # Weekly mode: only send on Sunday
    if freq == "weekly" and local_now.weekday() != 6:  # 6 = Sunday
        return

    local_date_str = local_now.date().isoformat()

    # Skip if already sent today
    if await _already_sent_today(family_id, local_date_str, conn):
        log.debug("daily_summary: already sent today for family %s", family_id)
        return

    # --- Aggregate today and yesterday ---
    today_start, today_end = _local_day_bounds(family["timezone"], now)
    yest_start, yest_end = _yesterday_bounds(family["timezone"], now)

    feeds   = await _agg_feeds(family_id, today_start, today_end, conn)
    sleep   = await _agg_sleep(family_id, today_start, today_end, conn)
    diapers = await _agg_diapers(family_id, today_start, today_end, conn)
    notable = await _agg_notable(family_id, today_start, today_end, conn)

    yest_feeds  = await _agg_feeds(family_id, yest_start, yest_end, conn)
    yest_sleep  = await _agg_sleep(family_id, yest_start, yest_end, conn)

    age_weeks = baby_age_weeks(family["baby_dob"])
    aap = _assess_feeds(feeds["count"], age_weeks)

    # Build the data payload for Claude — only exact numbers, no prose
    data = {
        "baby_name": family["baby_name"],
        "date": local_now.strftime("%a %b %-d"),
        "age_weeks": round(age_weeks, 1),
        "feeds": {
            "count": feeds["count"],
            "total_nursing_duration": _format_duration(feeds["total_nursing_min"]),
            "total_bottle_oz": feeds["total_bottle_oz"],
            "longest_gap_h": feeds["longest_gap_h"],
            "shortest_gap_h": feeds["shortest_gap_h"],
        },
        "sleep": {
            "nap_count": sleep["nap_count"],
            "total_duration": _format_duration(sleep["total_min"]),
            "longest_stretch": _format_duration(sleep["longest_stretch_min"]),
            # Raw minutes exposed for the email renderer's highlight thresholds
            # (e.g. "🌟 longest stretch over 2 hours"). Claude doesn't use it.
            "longest_stretch_min": sleep["longest_stretch_min"],
        },
        "diapers": diapers,
        "yesterday": {
            "feed_count": yest_feeds["count"],
            "sleep_total_duration": _format_duration(yest_sleep["total_min"]),
        },
        "aap": aap,
        "notable": notable,
    }

    # Render via Claude
    api_key = os.environ.get("CLAUDE_API_KEY", "")
    if not api_key:
        log.error("CLAUDE_API_KEY not set — cannot render daily summary")
        return

    persona = family.get("persona_tone") or "warm_encouraging"
    system_prompt = build_summary_render_prompt(
        agent_name=family["agent_name"] or "Luna",
        baby_name=family["baby_name"],
        persona_tone=str(persona),
    )

    try:
        content = await _render_via_claude(system_prompt, data, api_key)
    except Exception:
        log.exception("daily_summary: Claude render failed for family %s", family_id)
        return

    # Store in newsletters table (sent_at stays NULL until delivery confirmed)
    newsletter_id = await conn.fetchval(
        """
        INSERT INTO newsletters
            (family_id, frequency, period_start, period_end, content)
        VALUES ($1, 'daily', $2::date, $2::date, $3)
        RETURNING newsletter_id
        """,
        family_id,
        local_date_str,
        content,
    )

    # Send to all active members per the family's newsletter_channel.
    # See ADR-0002 for dispatch rules.
    members = await conn.fetch(
        "SELECT chat_id, email FROM members WHERE family_id = $1 AND active = TRUE",
        family_id,
    )

    date_label = local_now.strftime("%a %b %-d")
    subject = build_subject(date_label)

    # Fetch the detailed event list only if the family opted in. Avoids the
    # extra DB round-trip and JOIN cost for brief-mode families (the default).
    events_by_type: dict | None = None
    if detail_mode == "detailed" and channel in ("email", "both"):
        events_by_type = await _fetch_events_by_type(
            family_id, today_start, today_end,
            family["timezone"] or "UTC", conn,
        )

    any_sent = False
    for m in members:
        sent_for_member = await _deliver_to_member(
            channel=channel,
            member=m,
            content=content,
            subject=subject,
            date_label=date_label,
            render_data=data,
            agent_name=family["agent_name"] or "Luna",
            events_by_type=events_by_type,
        )
        if sent_for_member:
            any_sent = True

    if any_sent:
        await conn.execute(
            "UPDATE newsletters SET sent_at = $1 WHERE newsletter_id = $2",
            now, newsletter_id,
        )

    await conn.execute(
        """
        INSERT INTO audit_log (family_id, action, new_value)
        VALUES ($1, 'newsletter_sent', $2)
        """,
        family_id,
        f"daily:{local_date_str}:{channel}",
    )

    log.info(
        "daily_summary: sent for family %s (%s) via %s, %d members",
        family_id, local_date_str, channel, len(members),
    )


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch("SELECT family_id FROM families")
    log.info("daily_summary: checking %d families", len(rows))
    for row in rows:
        family_id = str(row["family_id"])
        try:
            await run_daily_summary(family_id, conn)
        except Exception:
            log.exception("daily_summary: error for family %s", family_id)


async def run_daily_summary_job() -> None:
    """Entry point called by the scheduler."""
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping daily_summary job")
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
            await run_daily_summary_job()
        except Exception:
            log.exception("daily_summary scheduler error")
        await asyncio.sleep(60 * 60)
