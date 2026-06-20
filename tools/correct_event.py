"""
moon_baby — correct_event tool handler

Applies an in-place correction to one of the family's own events. The agent
finds the target event_id via query_events first, then calls this with the
fields to change. Audit-logged; RLS-scoped; returns None for any cross-family
or unknown event_id (never an error, never a cross-tenant write).
"""

from __future__ import annotations

import logging
from zoneinfo import ZoneInfo

from api.db import update_event
from tools.log_event import _parse_local_time, _build_parsed_data

log = logging.getLogger("moon_baby.tools.correct_event")


async def handle_correct_event(tool_input: dict, ctx) -> dict:
    """
    Correct one or more fields of an existing event. Only fields present in
    tool_input are changed; omitted fields are preserved.

    Returns the updated event snapshot on success, or an error dict if the
    event_id doesn't exist / belongs to another family.
    """
    from api.agent import ToolContext  # avoid circular at module load
    ctx: ToolContext  # type: ignore[assignment]

    event_id = tool_input.get("event_id", "").strip()
    if not event_id:
        return {"success": False, "error": "event_id is required"}

    try:
        tz = ZoneInfo(ctx.tz_name) if ctx.tz_name else ZoneInfo("UTC")
    except Exception:
        tz = ZoneInfo("UTC")

    # Build the fields to update — only those explicitly provided
    new_event_type = tool_input.get("event_type")
    new_ts = None
    if tool_input.get("occurred_at_local"):
        new_ts = _parse_local_time(tool_input["occurred_at_local"], tz)

    # Build new parsed_data only if any parsed fields are present
    parsed_fields = {
        "feed_method", "feed_side", "feed_volume_oz", "feed_duration_minutes",
        "sleep_start_time", "sleep_end_time", "sleep_duration_minutes",
        "diaper_type", "notes",
    }
    has_parsed_changes = any(k in tool_input for k in parsed_fields)
    new_parsed = None
    if has_parsed_changes:
        # Determine event type for parsed_data shape
        event_type_for_parse = new_event_type or tool_input.get("_current_event_type", "feed")
        new_parsed = _build_parsed_data(event_type_for_parse, tool_input)

    updated = await update_event(
        event_id=event_id,
        family_id=ctx.family_id,
        member_id=ctx.member_id,
        event_type=new_event_type,
        event_timestamp=new_ts,
        parsed_data=new_parsed,
        conn=ctx.conn,
    )

    if updated is None:
        log.warning(
            "correct_event: event_id=%s not found for family=%s", event_id, ctx.family_id
        )
        return {
            "success": False,
            "error": f"Event {event_id!r} not found (may belong to another family or not exist)",
        }

    ctx.mutations.append({"type": "correct", "event": updated})
    ctx.took_data_action = True

    log.info(
        "correct_event: family=%s event_id=%s type=%s",
        ctx.family_id, event_id, updated.get("event_type"),
    )

    return {
        "success": True,
        "event_id": updated["event_id"],
        "event_type": updated["event_type"],
    }
