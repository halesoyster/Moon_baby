"""
moon_baby — query_events tool handler

The retrieval unlock: lets the agent answer questions like "how many feeds today?",
"when was the last diaper?", "compare naps to last week?" by querying the family's
event history. All queries run inside the caller's RLS transaction.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

log = logging.getLogger("moon_baby.tools.query_events")

_VALID_TYPES = {"feed", "sleep", "diaper", "supplement"}
_DEFAULT_LIMIT = 20
_MAX_LIMIT = 100


def _parse_since(since: str | None, tz: ZoneInfo) -> datetime | None:
    """Parse a since string into an aware UTC datetime. Accepts:
    - ISO datetime (with or without tz)
    - "Xh" or "Xd" relative offsets (e.g. "24h", "7d")
    - "today" — start of today in local tz
    - "yesterday" — start of yesterday in local tz
    Returns None if since is None (no lower bound).
    """
    if since is None:
        return None

    s = since.strip().lower()
    now_utc = datetime.now(timezone.utc)

    if s == "today":
        local = now_utc.astimezone(tz)
        return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    if s == "yesterday":
        local = now_utc.astimezone(tz)
        yesterday = (local - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return yesterday.astimezone(timezone.utc)

    if s.endswith("h") and s[:-1].isdigit():
        return now_utc - timedelta(hours=int(s[:-1]))

    if s.endswith("d") and s[:-1].isdigit():
        return now_utc - timedelta(days=int(s[:-1]))

    try:
        dt = datetime.fromisoformat(since)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc)
    except ValueError:
        log.warning("query_events: could not parse since=%r — no lower bound", since)
        return None


def _parse_until(until: str | None, tz: ZoneInfo) -> datetime:
    """Parse an until string into an aware UTC datetime. Defaults to now."""
    if until is None:
        return datetime.now(timezone.utc)

    try:
        dt = datetime.fromisoformat(until)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _format_event_row(r: dict, tz: ZoneInfo) -> dict:
    """Format one DB row into the dict returned to the agent."""
    parsed = r.get("parsed_data") or {}
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except ValueError:
            parsed = {}

    dt = r["event_timestamp"]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    summary: dict = {
        "event_id": str(r["event_id"]),
        "event_type": r["event_type"],
        "local_time": dt.astimezone(tz).strftime("%a %b %d %-I:%M %p"),
    }

    if r["event_type"] == "feed":
        if parsed.get("method"):
            summary["method"] = parsed["method"]
        if parsed.get("volume_oz"):
            summary["volume_oz"] = parsed["volume_oz"]
        if parsed.get("duration_minutes"):
            summary["duration_minutes"] = parsed["duration_minutes"]
        if parsed.get("side"):
            summary["side"] = parsed["side"]
    elif r["event_type"] == "sleep":
        if parsed.get("duration_minutes"):
            summary["duration_minutes"] = parsed["duration_minutes"]
    elif r["event_type"] == "diaper":
        if parsed.get("diaper_type"):
            summary["diaper_type"] = parsed["diaper_type"]

    if parsed.get("notes"):
        summary["notes"] = parsed["notes"]

    return summary


async def handle_query_events(tool_input: dict, ctx) -> dict:
    """
    Query the family's event history. Returns structured rows the agent can
    reason about (count, event_ids for follow-up corrections, key fields).
    """
    from api.agent import ToolContext  # avoid circular at module load
    ctx: ToolContext  # type: ignore[assignment]

    types_raw = tool_input.get("types")
    since_raw = tool_input.get("since")
    until_raw = tool_input.get("until")
    limit = min(int(tool_input.get("limit", _DEFAULT_LIMIT)), _MAX_LIMIT)

    try:
        tz = ZoneInfo(ctx.tz_name) if ctx.tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    since_dt = _parse_since(since_raw, tz)
    until_dt = _parse_until(until_raw, tz)

    # Build type filter
    type_filter: list[str] = []
    if types_raw:
        type_filter = [t.lower() for t in types_raw if t.lower() in _VALID_TYPES]

    # Build query
    conditions = ["family_id = $1", "event_timestamp < $2"]
    params: list = [uuid.UUID(ctx.family_id), until_dt]

    if since_dt is not None:
        conditions.append(f"event_timestamp >= ${len(params) + 1}")
        params.append(since_dt)

    if type_filter:
        placeholders = ", ".join(f"${len(params) + i + 1}" for i in range(len(type_filter)))
        conditions.append(f"event_type IN ({placeholders})")
        params.extend(type_filter)

    params.append(limit)
    limit_clause = f"LIMIT ${len(params)}"

    sql = f"""
        SELECT event_id::text, event_type, event_timestamp, parsed_data
          FROM events
         WHERE {' AND '.join(conditions)}
         ORDER BY event_timestamp DESC
         {limit_clause}
    """

    try:
        rows = await ctx.conn.fetch(sql, *params)
    except Exception as exc:
        log.exception("query_events failed: family=%s", ctx.family_id)
        return {"success": False, "error": str(exc), "events": []}

    events = [_format_event_row(dict(r), tz) for r in rows]

    log.info(
        "query_events: family=%s count=%d types=%s",
        ctx.family_id, len(events), type_filter or "all",
    )

    return {
        "success": True,
        "count": len(events),
        "events": events,
    }
