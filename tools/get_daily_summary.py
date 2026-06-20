"""
moon_baby — get_daily_summary tool handler

Returns a compact text summary of one day's events for the family: feed count,
total nursing time or bottle oz, sleep count + total minutes, diaper count.
Uses the same aggregation queries as jobs/daily_summary.py but runs inside the
caller's RLS transaction (no admin connection needed — RLS scopes the data).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

log = logging.getLogger("moon_baby.tools.get_daily_summary")


def _day_bounds(date_str: str | None, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Return (midnight_utc, next_midnight_utc) for the requested date in local tz."""
    now_local = datetime.now(timezone.utc).astimezone(tz)

    if date_str:
        try:
            from datetime import date as _date
            d = _date.fromisoformat(date_str)
            local_midnight = datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=tz)
        except ValueError:
            local_midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        local_midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)

    start = local_midnight.astimezone(timezone.utc)
    end = (local_midnight + timedelta(days=1)).astimezone(timezone.utc)
    return start, end


async def handle_get_daily_summary(tool_input: dict, ctx) -> dict:
    """
    Aggregate one day's events and return a compact summary the agent can
    quote back to the caregiver or use as context for advice.
    """
    from api.agent import ToolContext  # avoid circular at module load
    ctx: ToolContext  # type: ignore[assignment]

    date_str = tool_input.get("date")  # optional ISO date "YYYY-MM-DD", defaults to today

    try:
        tz = ZoneInfo(ctx.tz_name) if ctx.tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    start, end = _day_bounds(date_str, tz)
    fam_uuid = uuid.UUID(ctx.family_id)

    try:
        # Feeds
        feed_rows = await ctx.conn.fetch(
            """
            SELECT (parsed_data->>'duration_minutes')::int  AS dur_min,
                   (parsed_data->>'volume_oz')::float       AS vol_oz
              FROM events
             WHERE family_id  = $1
               AND event_type = 'feed'
               AND event_timestamp >= $2
               AND event_timestamp <  $3
            """,
            fam_uuid, start, end,
        )
        feed_count = len(feed_rows)
        total_nursing_min = sum(r["dur_min"] for r in feed_rows if r["dur_min"]) or None
        total_bottle_oz = sum(r["vol_oz"] for r in feed_rows if r["vol_oz"]) or None

        # Sleep
        sleep_row = await ctx.conn.fetchrow(
            """
            SELECT COUNT(*)::int                                               AS nap_count,
                   COALESCE(SUM((parsed_data->>'duration_minutes')::int), 0)  AS total_min,
                   MAX((parsed_data->>'duration_minutes')::int)               AS longest_min
              FROM events
             WHERE family_id  = $1
               AND event_type = 'sleep'
               AND event_timestamp >= $2
               AND event_timestamp <  $3
            """,
            fam_uuid, start, end,
        )

        # Diapers
        diaper_row = await ctx.conn.fetchrow(
            """
            SELECT COUNT(*) FILTER (WHERE parsed_data->>'diaper_type' IN ('wet','both'))   AS wet,
                   COUNT(*) FILTER (WHERE parsed_data->>'diaper_type' IN ('dirty','both')) AS dirty
              FROM events
             WHERE family_id  = $1
               AND event_type = 'diaper'
               AND event_timestamp >= $2
               AND event_timestamp <  $3
            """,
            fam_uuid, start, end,
        )

    except Exception as exc:
        log.exception("get_daily_summary failed: family=%s", ctx.family_id)
        return {"success": False, "error": str(exc)}

    # Build human-readable summary
    from datetime import date as _date
    date_label = date_str or datetime.now(tz).date().isoformat()
    parts: list[str] = [f"Summary for {date_label}:"]

    # Feeds
    if feed_count == 0:
        parts.append("• No feeds logged")
    else:
        feed_line = f"• Feeds: {feed_count}"
        details = []
        if total_nursing_min:
            h, m = divmod(int(total_nursing_min), 60)
            details.append(f"{h}h {m}m nursing" if h else f"{m}m nursing")
        if total_bottle_oz:
            details.append(f"{total_bottle_oz:.1f} oz bottle")
        if details:
            feed_line += f" ({', '.join(details)})"
        parts.append(feed_line)

    # Sleep
    nap_count = sleep_row["nap_count"] or 0
    total_sleep_min = sleep_row["total_min"] or 0
    longest_min = sleep_row["longest_min"]
    if nap_count == 0:
        parts.append("• Sleep: none logged")
    else:
        sh, sm = divmod(total_sleep_min, 60)
        sleep_line = f"• Sleep: {nap_count} session{'s' if nap_count != 1 else ''}"
        sleep_line += f" ({sh}h {sm}m total)" if sh else f" ({sm}m total)"
        if longest_min:
            lh, lm = divmod(longest_min, 60)
            sleep_line += f", longest {lh}h {lm}m" if lh else f", longest {lm}m"
        parts.append(sleep_line)

    # Diapers
    wet = int(diaper_row["wet"] or 0)
    dirty = int(diaper_row["dirty"] or 0)
    if wet == 0 and dirty == 0:
        parts.append("• Diapers: none logged")
    else:
        diaper_parts = []
        if wet:
            diaper_parts.append(f"{wet} wet")
        if dirty:
            diaper_parts.append(f"{dirty} dirty")
        parts.append(f"• Diapers: {', '.join(diaper_parts)}")

    summary_text = "\n".join(parts)

    log.info("get_daily_summary: family=%s date=%s", ctx.family_id, date_label)

    return {
        "success": True,
        "date": date_label,
        "summary": summary_text,
        "feeds": feed_count,
        "sleep_sessions": nap_count,
        "total_sleep_minutes": total_sleep_min,
        "diapers_wet": wet,
        "diapers_dirty": dirty,
    }
