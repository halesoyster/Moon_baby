"""
moon_baby — log_event tool handler

Wraps db.save_event and converts the agent's local-time string to UTC before
writing, killing the v1 timezone bug at the root. All writes run inside the
caller's RLS transaction (moon_baby_app role, app.current_family_id already set).
"""

from __future__ import annotations

import logging
from datetime import datetime, date
from zoneinfo import ZoneInfo

from api.db import save_event

log = logging.getLogger("moon_baby.tools.log_event")

# Time format strings tried in order. The agent is instructed to send HH:MM
# (24h) but we accept 12h as a fallback.
_TIME_FORMATS = ["%H:%M", "%I:%M %p", "%I:%M%p", "%I %p"]


def _parse_local_time(occurred_at_local: str, tz: ZoneInfo) -> datetime:
    """
    Parse a local wall-clock time string and anchor it to today in `tz`.
    Accepts HH:MM (24h), h:MM AM/PM, or 'now'. Falls back to current time.
    Returns an aware UTC datetime.
    """
    s = occurred_at_local.strip()
    now_local = datetime.now(tz)

    if s.lower() == "now":
        return now_local.astimezone(ZoneInfo("UTC"))

    # Try ISO datetime first (agent may send a full timestamp in edge cases)
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(ZoneInfo("UTC"))
    except ValueError:
        pass

    for fmt in _TIME_FORMATS:
        try:
            parsed = datetime.strptime(s.upper(), fmt.upper())
            local_dt = now_local.replace(
                hour=parsed.hour,
                minute=parsed.minute,
                second=0,
                microsecond=0,
            )
            return local_dt.astimezone(ZoneInfo("UTC"))
        except ValueError:
            continue

    log.warning("Could not parse occurred_at_local=%r — using current time", s)
    return now_local.astimezone(ZoneInfo("UTC"))


def _build_parsed_data(event_type: str, inp: dict) -> dict:
    """Assemble the parsed_data JSON from flat tool input fields."""
    if event_type == "feed":
        data: dict = {"method": inp.get("feed_method", "bottle")}
        if inp.get("feed_side"):
            data["side"] = inp["feed_side"]
        if inp.get("feed_volume_oz") is not None:
            data["volume_oz"] = float(inp["feed_volume_oz"])
        if inp.get("feed_duration_minutes") is not None:
            data["duration_minutes"] = int(inp["feed_duration_minutes"])
        if inp.get("notes"):
            data["notes"] = inp["notes"]
        return data

    if event_type == "sleep":
        data = {}
        if inp.get("sleep_start_time"):
            data["start_time"] = inp["sleep_start_time"]
        if inp.get("sleep_end_time"):
            data["end_time"] = inp["sleep_end_time"]
        if inp.get("sleep_duration_minutes") is not None:
            data["duration_minutes"] = int(inp["sleep_duration_minutes"])
        if inp.get("notes"):
            data["notes"] = inp["notes"]
        return data

    if event_type == "diaper":
        data = {"diaper_type": inp.get("diaper_type", "wet")}
        if inp.get("notes"):
            data["notes"] = inp["notes"]
        return data

    if event_type == "supplement":
        data = {}
        if inp.get("notes"):
            data["notes"] = inp["notes"]
        return data

    return {}


async def handle_log_event(tool_input: dict, ctx) -> dict:
    """
    Tool handler for log_event. Parses the local time, builds parsed_data,
    writes the row, and updates ctx so the webhook can build the footer and
    skip the Haiku extractor backstop.

    Returns a dict suitable for the Anthropic tool_result content.
    """
    from api.agent import ToolContext  # avoid circular at module load

    ctx: ToolContext  # type: ignore[assignment]

    event_type = tool_input.get("event_type", "").lower()
    occurred_at_local = tool_input.get("occurred_at_local", "now")

    try:
        tz = ZoneInfo(ctx.tz_name) if ctx.tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    event_ts_utc = _parse_local_time(occurred_at_local, tz)
    parsed_data = _build_parsed_data(event_type, tool_input)

    try:
        event_id = await save_event(
            family_id=ctx.family_id,
            logged_by_member_id=ctx.member_id,
            event_type=event_type,
            event_timestamp=event_ts_utc,
            parsed_data=parsed_data,
            raw_transcript=None,  # raw transcript lives on the conversations row
            conn=ctx.conn,
        )
    except Exception as exc:
        log.exception(
            "log_event failed: family=%s event_type=%s", ctx.family_id, event_type
        )
        return {"success": False, "error": str(exc)}

    saved = {
        "event_id": event_id,
        "event_type": event_type,
        "event_timestamp": event_ts_utc,
        "parsed_data": parsed_data,
    }
    ctx.saved_events.append(saved)
    ctx.took_data_action = True

    log.info(
        "log_event: family=%s type=%s at=%s id=%s",
        ctx.family_id, event_type, event_ts_utc.isoformat(), event_id,
    )

    return {
        "success": True,
        "event_id": event_id,
        "event_type": event_type,
        "logged_at_utc": event_ts_utc.isoformat(),
    }
