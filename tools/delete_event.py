"""
moon_baby — delete_event tool handler

Removes one of the family's own events. Audit-logged; RLS-scoped; returns None
for any cross-family or unknown event_id. Always triggers a deletion confirmation
footer via ctx.mutations so the caregiver sees exactly what was removed.
"""

from __future__ import annotations

import logging

from api.db import delete_event as db_delete_event

log = logging.getLogger("moon_baby.tools.delete_event")


async def handle_delete_event(tool_input: dict, ctx) -> dict:
    """
    Delete an event by event_id. The agent must have confirmed the deletion
    intent with the caregiver before calling this — the verify-then-confirm
    footer is appended deterministically by the webhook from ctx.mutations.
    """
    from api.agent import ToolContext  # avoid circular at module load
    ctx: ToolContext  # type: ignore[assignment]

    event_id = tool_input.get("event_id", "").strip()
    if not event_id:
        return {"success": False, "error": "event_id is required"}

    deleted = await db_delete_event(
        event_id=event_id,
        family_id=ctx.family_id,
        member_id=ctx.member_id,
        conn=ctx.conn,
    )

    if deleted is None:
        log.warning(
            "delete_event: event_id=%s not found for family=%s", event_id, ctx.family_id
        )
        return {
            "success": False,
            "error": f"Event {event_id!r} not found (may belong to another family or not exist)",
        }

    ctx.mutations.append({"type": "delete", "event": deleted})
    ctx.took_data_action = True

    log.info(
        "delete_event: family=%s event_id=%s type=%s",
        ctx.family_id, event_id, deleted.get("event_type"),
    )

    return {
        "success": True,
        "deleted_event_type": deleted.get("event_type"),
    }
