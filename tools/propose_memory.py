"""
moon_baby — propose_memory tool handler

Writes a pending_memories row so the caregiver can Save / Edit / Skip it via
the existing Telegram keyboard flow. CLAUDE.md rule #7: no memory write without
parent confirmation. The tool writes the pending row; the webhook sends the
keyboard after the transaction commits.
"""

from __future__ import annotations

import logging
import uuid

log = logging.getLogger("moon_baby.tools.propose_memory")

_VALID_SECTIONS = {
    "baby_patterns",
    "what_works",
    "what_doesnt_work",
    "family_preferences",
}


async def handle_propose_memory(tool_input: dict, ctx) -> dict:
    """
    Propose a memory addition for caregiver confirmation. The webhook picks up
    ctx.pending_proposals after the loop and sends the Save/Edit/Skip keyboard.
    Rule #7 preserved: nothing is written to family_memory until the caregiver
    taps Save.
    """
    from api.agent import ToolContext  # avoid circular at module load
    ctx: ToolContext  # type: ignore[assignment]

    section = tool_input.get("section", "").strip().lower()
    text = (tool_input.get("text") or "").strip()

    if section not in _VALID_SECTIONS:
        return {
            "success": False,
            "error": f"Invalid section {section!r}. Valid: {sorted(_VALID_SECTIONS)}",
        }
    if not text:
        return {"success": False, "error": "text is required"}

    try:
        pending_id = await ctx.conn.fetchval(
            """
            INSERT INTO pending_memories
                (family_id, proposed_by, section, proposed_text, expires_at)
            VALUES ($1, 'agent', $2, $3, NOW() + INTERVAL '7 days')
            RETURNING pending_id::text
            """,
            uuid.UUID(ctx.family_id),
            section,
            text,
        )
    except Exception as exc:
        log.exception("propose_memory failed: family=%s", ctx.family_id)
        return {"success": False, "error": str(exc)}

    ctx.pending_proposals.append({"pending_id": str(pending_id), "proposed_text": text})

    log.info(
        "propose_memory: family=%s pending_id=%s section=%s",
        ctx.family_id, pending_id, section,
    )

    return {
        "success": True,
        "pending_id": str(pending_id),
        "message": "Proposal created — caregiver will be asked to confirm.",
    }
