"""
moon_baby — Tool registry

Single source of truth for:
  - TOOL_SCHEMAS  : Anthropic tool definitions passed to the API on every call
  - dispatch()    : name → handler routing for tool_use blocks

Adding a new tool = one new file in tools/ + one entry here. The dispatch map
is intentional (not a dynamic import) so it's easy to audit what the agent
can call.
"""

from __future__ import annotations

from tools.log_event import handle_log_event

# ---------------------------------------------------------------------------
# Anthropic tool schemas
# ---------------------------------------------------------------------------

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "log_event",
        "description": (
            "Log a baby care event (feed, sleep, diaper, supplement) to the family "
            "record. Call once per event; for multiple events in one message, call "
            "this tool once per event. Do NOT claim you logged something unless this "
            "tool returns success=true — the verify-then-confirm guarantee depends on "
            "it. The tool converts the local timestamp to UTC automatically."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "event_type": {
                    "type": "string",
                    "enum": ["feed", "sleep", "diaper", "supplement"],
                    "description": "Type of event to log.",
                },
                "occurred_at_local": {
                    "type": "string",
                    "description": (
                        "When the event happened in local time. Prefer 24h HH:MM "
                        "format (e.g. '07:15', '19:30'). Use 'now' if the event "
                        "is happening right now. If only an approximate time was "
                        "mentioned, use your best reading of the caregiver's intent."
                    ),
                },
                # Feed fields
                "feed_method": {
                    "type": "string",
                    "enum": ["breast", "bottle", "solid"],
                    "description": "Required for feed events.",
                },
                "feed_side": {
                    "type": "string",
                    "enum": ["left", "right", "both"],
                    "description": "For breast feeds only.",
                },
                "feed_volume_oz": {
                    "type": "number",
                    "description": "Volume in ounces for bottle feeds.",
                },
                "feed_duration_minutes": {
                    "type": "integer",
                    "description": "Duration in minutes for breast feeds.",
                },
                # Sleep fields
                "sleep_start_time": {
                    "type": "string",
                    "description": "Sleep start in local HH:MM (for open sleep intervals).",
                },
                "sleep_end_time": {
                    "type": "string",
                    "description": "Sleep end in local HH:MM (for wakeup events).",
                },
                "sleep_duration_minutes": {
                    "type": "integer",
                    "description": "Duration of completed sleep in minutes.",
                },
                # Diaper fields
                "diaper_type": {
                    "type": "string",
                    "enum": ["wet", "dirty", "both"],
                    "description": "Required for diaper events.",
                },
                # Common
                "notes": {
                    "type": "string",
                    "description": "Any additional context or notes.",
                },
            },
            "required": ["event_type", "occurred_at_local"],
        },
    },
]

# ---------------------------------------------------------------------------
# Handler dispatch
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, object] = {
    "log_event": handle_log_event,
}


async def dispatch(name: str, tool_input: dict, ctx) -> dict:
    """
    Route a tool_use block to its handler. Unknown tool names return an error
    dict (never raise) so the loop can continue gracefully.
    """
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"error": f"Unknown tool: {name!r}"}
    return await handler(tool_input, ctx)  # type: ignore[operator]
