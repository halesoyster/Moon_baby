"""
moon_baby — Weekly newsletter

Fires once a week (Sunday 8am local family time). Aggregates the past 7 days
of events, compares to the prior week, and pulls in recent family_memory
additions. Renders via Claude, stores in `newsletters`, dispatches to all
active members through the same channel pipeline as `daily_summary`.

Architecture notes:
- Runs as postgres admin role (BYPASSRLS); every query filters by family_id.
- Reuses `_agg_feeds`, `_agg_sleep`, `_agg_diapers`, `_format_duration` from
  `jobs.daily_summary` so the SQL shape stays in one place.
- Newsletter row: frequency='weekly', period_start = last Sunday 00:00 local,
  period_end = this Sunday 00:00 local.
- Daily_summary currently also fires on Sunday for weekly-mode families
  (legacy stand-in pattern from Sprint 2). Once this job lands the daily
  job should be narrowed to freq='daily' only — see follow-up task.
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

from agent.weekly_summary_prompt import build_weekly_render_prompt
from detectors.baselines import baby_age_weeks
from jobs.daily_summary import (
    _agg_diapers,
    _agg_feeds,
    _agg_sleep,
    _format_duration,
    _deliver_to_member,
)
from jobs.email_delivery import build_subject

load_dotenv()

log = logging.getLogger("moon_baby.jobs.weekly_newsletter")

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")
_CLAUDE_MODEL = "claude-sonnet-4-6"
_TARGET_HOUR = 8        # 8am local
_SUNDAY = 6             # datetime weekday(): Monday=0 ... Sunday=6


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def _local_week_bounds(tz_str: str, ref_dt: datetime) -> tuple[datetime, datetime]:
    """
    Return (this_sunday_00_utc, last_sunday_00_utc) for a Sunday-anchored
    rolling 7-day window. Anchors on the Sunday-midnight boundary so the
    week always covers a clean 7-day stretch.
    """
    tz = ZoneInfo(tz_str or "UTC")
    local = ref_dt.astimezone(tz)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    # Walk back to the most recent Sunday midnight (inclusive)
    days_since_sunday = (midnight.weekday() - _SUNDAY) % 7
    this_sunday = midnight - timedelta(days=days_since_sunday)
    last_sunday = this_sunday - timedelta(days=7)
    return this_sunday.astimezone(timezone.utc), last_sunday.astimezone(timezone.utc)


def _delta(now: int | float | None, prev: int | float | None) -> int | float | None:
    """Return now-prev when both present, else None."""
    if now is None or prev is None:
        return None
    return now - prev


# ---------------------------------------------------------------------------
# SQL helpers — week-specific
# ---------------------------------------------------------------------------

async def _recent_memory_additions(
    family_id: str,
    start: datetime,
    end: datetime,
    conn: asyncpg.Connection,
    limit: int = 5,
) -> list[str]:
    """
    Memory entries CONFIRMED during this period (via audit_log → pending_memories).
    Returns up to `limit` proposed_text strings, most recent first.
    """
    rows = await conn.fetch(
        """
        SELECT pm.proposed_text
          FROM audit_log a
          JOIN pending_memories pm
            ON pm.pending_id::text = a.new_value
         WHERE a.family_id  = $1
           AND a.action     = 'memory_confirmed'
           AND a.created_at >= $2
           AND a.created_at <  $3
         ORDER BY a.created_at DESC
         LIMIT $4
        """,
        family_id, start, end, limit,
    )
    return [r["proposed_text"] for r in rows]


async def _threshold_updates(
    family_id: str,
    start: datetime,
    end: datetime,
    conn: asyncpg.Connection,
) -> list[dict]:
    """detector_threshold_updated audit rows during the week."""
    rows = await conn.fetch(
        """
        SELECT field_changed, old_value, new_value, created_at
          FROM audit_log
         WHERE family_id  = $1
           AND action     = 'detector_threshold_updated'
           AND created_at >= $2
           AND created_at <  $3
         ORDER BY created_at
        """,
        family_id, start, end,
    )
    return [dict(r) for r in rows]


async def _quiet_observations(
    family_id: str,
    start: datetime,
    end: datetime,
    conn: asyncpg.Connection,
) -> list[str]:
    """
    Lightly named "what didn't happen this week" notes. Currently a small
    fixed set; future versions can derive these from the detector library.
    Returns 0-2 strings.
    """
    obs: list[str] = []

    # Diaper-rash-style mentions in raw_transcript? Look for the keyword in events.
    rash = await conn.fetchval(
        """
        SELECT COUNT(*) FROM events
         WHERE family_id = $1
           AND event_timestamp >= $2
           AND event_timestamp <  $3
           AND COALESCE(raw_transcript, '') ILIKE '%rash%'
        """,
        family_id, start, end,
    )
    if not rash:
        obs.append("no diaper-rash notes this week")

    # Detector fires this week?
    fires = await conn.fetchval(
        """
        SELECT COUNT(*) FROM audit_log
         WHERE family_id  = $1
           AND action     = 'detector_fired'
           AND created_at >= $2
           AND created_at <  $3
        """,
        family_id, start, end,
    )
    if not fires:
        obs.append("no proactive check-ins needed this week")

    return obs[:2]


async def _already_sent_this_week(
    family_id: str,
    period_start: datetime,
    conn: asyncpg.Connection,
) -> bool:
    row = await conn.fetchval(
        """
        SELECT 1 FROM newsletters
         WHERE family_id    = $1
           AND frequency    = 'weekly'
           AND period_start = $2::date
         LIMIT 1
        """,
        family_id, period_start.date(),
    )
    return row is not None


async def _render_via_claude(system_prompt: str, data: dict, api_key: str) -> str:
    client = anthropic.AsyncAnthropic(api_key=api_key)
    message = await client.messages.create(
        model=_CLAUDE_MODEL,
        max_tokens=1200,
        system=system_prompt,
        messages=[{"role": "user", "content": json.dumps(data, default=str)}],
    )
    return "".join(b.text for b in message.content if hasattr(b, "text")).strip()


# ---------------------------------------------------------------------------
# Main job
# ---------------------------------------------------------------------------

async def run_weekly_newsletter(family_id: str, conn: asyncpg.Connection) -> None:
    now = datetime.now(timezone.utc)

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
    if freq != "weekly":
        return  # daily_summary handles 'daily'; 'none' opts out; 'monthly' is post-Beta

    channel = family["newsletter_channel"] or "telegram"
    tz_str = family["timezone"] or "UTC"
    tz = ZoneInfo(tz_str)
    local_now = now.astimezone(tz)

    # Only fire during the Sunday 8am hour
    if local_now.weekday() != _SUNDAY or local_now.hour != _TARGET_HOUR:
        return

    this_sunday_utc, last_sunday_utc = _local_week_bounds(tz_str, now)
    period_start_utc = last_sunday_utc           # week being summarised
    period_end_utc   = this_sunday_utc           # exclusive
    prior_start_utc  = period_start_utc - timedelta(days=7)
    prior_end_utc    = period_start_utc

    # Skip if already sent this week (idempotent)
    if await _already_sent_this_week(family_id, period_start_utc, conn):
        log.debug("weekly_newsletter: already sent for family %s this week", family_id)
        return

    # --- Aggregate this week and prior week ---
    feeds   = await _agg_feeds(family_id, period_start_utc, period_end_utc, conn)
    sleep   = await _agg_sleep(family_id, period_start_utc, period_end_utc, conn)
    diapers = await _agg_diapers(family_id, period_start_utc, period_end_utc, conn)

    prior_feeds   = await _agg_feeds(family_id, prior_start_utc, prior_end_utc, conn)
    prior_sleep   = await _agg_sleep(family_id, prior_start_utc, prior_end_utc, conn)
    prior_diapers = await _agg_diapers(family_id, prior_start_utc, prior_end_utc, conn)

    memory_adds      = await _recent_memory_additions(
        family_id, period_start_utc, period_end_utc, conn
    )
    threshold_updates = await _threshold_updates(
        family_id, period_start_utc, period_end_utc, conn
    )
    quiet_obs        = await _quiet_observations(
        family_id, period_start_utc, period_end_utc, conn
    )

    age_weeks = baby_age_weeks(family["baby_dob"])

    period_start_local = period_start_utc.astimezone(tz)
    period_end_local   = period_end_utc.astimezone(tz)
    # period_end is exclusive; display the last full day
    period_end_display = period_end_local - timedelta(days=1)

    data = {
        "baby_name": family["baby_name"],
        "date_range": (
            f"{period_start_local.strftime('%b %-d')} – "
            f"{period_end_display.strftime('%b %-d')}"
        ),
        "age_weeks": round(age_weeks, 1),
        "feeds": {
            "count": feeds["count"],
            "total_nursing_duration": _format_duration(feeds["total_nursing_min"]),
            "total_bottle_oz": feeds["total_bottle_oz"],
            "longest_gap_h": feeds["longest_gap_h"],
        },
        "sleep": {
            "total_duration": _format_duration(sleep["total_min"]),
            "nap_count": sleep["nap_count"],
            "longest_stretch": _format_duration(sleep["longest_stretch_min"]),
        },
        "diapers": diapers,
        "prior_week": {
            "feed_count_delta": _delta(feeds["count"], prior_feeds["count"]),
            "sleep_total_delta_min": _delta(sleep["total_min"], prior_sleep["total_min"]),
            "wet_delta": _delta(diapers["wet"], prior_diapers["wet"]),
        },
        "notable": {
            "memory_additions": memory_adds,
            "threshold_updates": [
                {
                    "field": t["field_changed"],
                    "old": t["old_value"],
                    "new": t["new_value"],
                }
                for t in threshold_updates
            ],
            "quiet_observations": quiet_obs,
        },
    }

    api_key = os.environ.get("CLAUDE_API_KEY", "")
    if not api_key:
        log.error("CLAUDE_API_KEY not set — cannot render weekly newsletter")
        return

    persona = family.get("persona_tone") or "warm_encouraging"
    system_prompt = build_weekly_render_prompt(
        agent_name=family["agent_name"] or "Luna",
        baby_name=family["baby_name"],
        persona_tone=str(persona),
    )

    try:
        content = await _render_via_claude(system_prompt, data, api_key)
    except Exception:
        log.exception("weekly_newsletter: Claude render failed for family %s", family_id)
        return

    # Store the newsletter row before sending so we have an id to update.
    newsletter_id = await conn.fetchval(
        """
        INSERT INTO newsletters
            (family_id, frequency, period_start, period_end, content)
        VALUES ($1, 'weekly', $2::date, $3::date, $4)
        RETURNING newsletter_id
        """,
        family_id,
        period_start_utc.date(),
        period_end_utc.date(),
        content,
    )

    # Channel dispatch — same helper as daily_summary
    members = await conn.fetch(
        "SELECT chat_id, email FROM members WHERE family_id = $1 AND active = TRUE",
        family_id,
    )
    date_label = data["date_range"]
    subject = build_subject(date_label, kind="weekly")

    any_sent = False
    for m in members:
        sent = await _deliver_to_member(
            channel=channel,
            member=m,
            content=content,
            subject=subject,
            date_label=date_label,
            render_data=data,
            agent_name=family["agent_name"] or "Luna",
            events_by_type=None,  # weekly does not include the per-event appendix
        )
        if sent:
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
        f"weekly:{period_start_utc.date().isoformat()}:{channel}",
    )

    log.info(
        "weekly_newsletter: sent for family %s (%s) via %s, %d members",
        family_id, data["date_range"], channel, len(members),
    )


async def run_for_all_families(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch("SELECT family_id FROM families")
    log.info("weekly_newsletter: checking %d families", len(rows))
    for row in rows:
        family_id = str(row["family_id"])
        try:
            await run_weekly_newsletter(family_id, conn)
        except Exception:
            log.exception("weekly_newsletter: error for family %s", family_id)


async def run_weekly_newsletter_job() -> None:
    if not SUPABASE_DB_URL:
        log.error("SUPABASE_DB_URL not set — skipping weekly_newsletter job")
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
    """Polls every hour; fires once per week at Sunday 8am local time per family."""
    while True:
        try:
            await run_weekly_newsletter_job()
        except Exception:
            log.exception("weekly_newsletter scheduler error")
        await asyncio.sleep(60 * 60)
