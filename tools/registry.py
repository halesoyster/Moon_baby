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

from tools.correct_event import handle_correct_event
from tools.delete_event import handle_delete_event
from tools.get_daily_summary import handle_get_daily_summary
from tools.log_event import handle_log_event
from tools.propose_memory import handle_propose_memory
from tools.query_events import handle_query_events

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
            "tool returns success=true. The tool converts local time to UTC automatically."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "event_type": {
                    "type": "string",
                    "enum": ["feed", "sleep", "diaper", "supplement"],
                },
                "occurred_at_local": {
                    "type": "string",
                    "description": "When the event happened in local 24h HH:MM (e.g. '07:15', '19:30') or 'now'.",
                },
                "feed_method":          {"type": "string", "enum": ["breast", "bottle", "solid"]},
                "feed_side":            {"type": "string", "enum": ["left", "right", "both"]},
                "feed_volume_oz":       {"type": "number"},
                "feed_duration_minutes":{"type": "integer"},
                "sleep_start_time":     {"type": "string"},
                "sleep_end_time":       {"type": "string"},
                "sleep_duration_minutes":{"type": "integer"},
                "diaper_type":          {"type": "string", "enum": ["wet", "dirty", "both"]},
                "notes":                {"type": "string"},
            },
            "required": ["event_type", "occurred_at_local"],
        },
    },
    {
        "name": "query_events",
        "description": (
            "Query the family's event history to answer questions like 'how many feeds "
            "today?', 'when was the last diaper?', or 'compare naps this week vs last'. "
            "Use this to retrieve event_ids before correcting or deleting. Returns event "
            "details including event_id for follow-up tool calls."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "types": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["feed", "sleep", "diaper", "supplement"]},
                    "description": "Event types to include. Omit for all types.",
                },
                "since": {
                    "type": "string",
                    "description": (
                        "Start of the query window. Accepts: ISO datetime, '24h', '7d', "
                        "'today', 'yesterday'. Omit for no lower bound."
                    ),
                },
                "until": {
                    "type": "string",
                    "description": "End of query window as ISO datetime. Defaults to now.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max events to return (default 20, max 100).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "correct_event",
        "description": (
            "Correct one or more fields of an existing event. First use query_events to "
            "find the event_id, then call this with only the fields that changed. Patches "
            "in place — does not create a duplicate. Returns an error (not an exception) "
            "if the event_id doesn't exist or belongs to another family."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "event_id":             {"type": "string", "description": "UUID from query_events."},
                "event_type":           {"type": "string", "enum": ["feed", "sleep", "diaper", "supplement"]},
                "occurred_at_local":    {"type": "string", "description": "New time in local HH:MM."},
                "feed_method":          {"type": "string", "enum": ["breast", "bottle", "solid"]},
                "feed_side":            {"type": "string", "enum": ["left", "right", "both"]},
                "feed_volume_oz":       {"type": "number"},
                "feed_duration_minutes":{"type": "integer"},
                "sleep_start_time":     {"type": "string"},
                "sleep_end_time":       {"type": "string"},
                "sleep_duration_minutes":{"type": "integer"},
                "diaper_type":          {"type": "string", "enum": ["wet", "dirty", "both"]},
                "notes":                {"type": "string"},
            },
            "required": ["event_id"],
        },
    },
    {
        "name": "delete_event",
        "description": (
            "Delete one of the family's own events. Only call after the caregiver has "
            "confirmed they want to remove it. Use query_events to find the event_id first. "
            "Returns an error (not an exception) for unknown or cross-family event_ids."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string", "description": "UUID of the event to delete."},
            },
            "required": ["event_id"],
        },
    },
    {
        "name": "get_daily_summary",
        "description": (
            "Get a compact summary of one day's events: feed count, total nursing time or "
            "bottle oz, sleep sessions and total minutes, diaper count. Use when the "
            "caregiver asks for a daily overview or when grounding advice in today's data."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "ISO date 'YYYY-MM-DD'. Omit for today.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "propose_memory",
        "description": (
            "Propose adding a note to the family's persistent memory (baby patterns, what "
            "works, what doesn't, family preferences). The caregiver must confirm before "
            "anything is saved — a Save/Edit/Skip prompt will be sent automatically. Do "
            "NOT call this for transient observations; only for patterns worth keeping long-term."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": ["baby_patterns", "what_works", "what_doesnt_work", "family_preferences"],
                },
                "text": {
                    "type": "string",
                    "description": "The memory bullet text (one sentence, factual, caregiver-facing).",
                },
            },
            "required": ["section", "text"],
        },
    },
]

# ---------------------------------------------------------------------------
# Handler dispatch
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, object] = {
    "log_event":         handle_log_event,
    "query_events":      handle_query_events,
    "correct_event":     handle_correct_event,
    "delete_event":      handle_delete_event,
    "get_daily_summary": handle_get_daily_summary,
    "propose_memory":    handle_propose_memory,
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
