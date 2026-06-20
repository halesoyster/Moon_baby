"""
moon_baby — Agent loop

Builds the system prompt and drives the Claude tool-use loop. The agent returns
text and tool calls — it never touches the database directly. All DB writes
happen via tool handlers in tools/ which run inside the caller's RLS transaction.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field

import anthropic
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("moon_baby.agent")

_client = anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"])

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 1024
MAX_LOOP_ITERATIONS = 6


# ---------------------------------------------------------------------------
# ToolContext — passed through the loop to every tool handler
# ---------------------------------------------------------------------------

@dataclass
class ToolContext:
    """
    Shared state threaded through the tool-use loop. Tool handlers read from
    this for the RLS-scoped connection and family context, and write back their
    results so the webhook can build footers and apply the double-write-safe rule.
    """
    conn: object              # asyncpg.Connection (typed as object to avoid circular import)
    family_id: str
    member_id: str
    tz_name: str | None
    baby_name: str

    # Accumulators written by tool handlers
    saved_events: list = field(default_factory=list)        # items from log_event
    mutations: list = field(default_factory=list)            # items from correct_event / delete_event
    pending_proposals: list = field(default_factory=list)   # items from propose_memory (pending_id + text)
    took_data_action: bool = False                           # True if any write tool was called


# ---------------------------------------------------------------------------
# Tool-use loop
# ---------------------------------------------------------------------------

async def run_agent_loop(
    system_prompt: str,
    conversation_history: list[dict],
    user_message: str,
    ctx: ToolContext,
) -> str:
    """
    Drive the Claude tool-use loop for one request.

    1. Builds the initial messages list (history + user turn).
    2. Calls Claude with the registered tool schemas.
    3. If stop_reason == 'tool_use', dispatches each tool_use block, appends
       tool_result blocks, and calls Claude again.
    4. Repeats up to MAX_LOOP_ITERATIONS times.
    5. Returns the final assistant text.

    All tool handlers in tools/ run inside the caller's RLS transaction, so
    every write the agent triggers inherits the pre-set family_id boundary.
    """
    from tools.registry import TOOL_SCHEMAS, dispatch  # late import avoids circular

    messages = conversation_history + [{"role": "user", "content": user_message}]
    iterations = 0

    while iterations < MAX_LOOP_ITERATIONS:
        iterations += 1

        response = await asyncio.to_thread(
            _client.messages.create,
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=system_prompt,
            tools=TOOL_SCHEMAS,
            messages=messages,
        )

        if response.stop_reason != "tool_use":
            # Extract text from the final response
            for block in response.content:
                if hasattr(block, "text"):
                    return block.text
            return ""

        # Collect all tool_use blocks from this turn
        tool_uses = [b for b in response.content if b.type == "tool_use"]

        # Append the assistant turn (which contains tool_use blocks) to messages
        messages.append({"role": "assistant", "content": response.content})

        # Dispatch each tool and collect results
        tool_results = []
        for tool_use in tool_uses:
            result = await dispatch(tool_use.name, tool_use.input, ctx)
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tool_use.id,
                "content": json.dumps(result),
            })

        messages.append({"role": "user", "content": tool_results})

    # Guard: loop limit hit — return a graceful degradation message
    log.warning(
        "agent loop hit max iterations (%d) for family=%s",
        MAX_LOOP_ITERATIONS, ctx.family_id,
    )
    return (
        "I ran into a snag working through that — could you try again? "
        "If this keeps happening, let Hale know."
    )


# ---------------------------------------------------------------------------
# Legacy single-call shim (kept for any callers not yet migrated)
# ---------------------------------------------------------------------------

async def run_agent(
    system_prompt: str,
    conversation_history: list[dict],
    user_message: str,
) -> str:
    """
    Non-tool single Claude call. Retained so existing callers (tests, jobs)
    continue to work during the transition. Sprint 4 retires this.
    """
    messages = conversation_history + [{"role": "user", "content": user_message}]

    response = await asyncio.to_thread(
        _client.messages.create,
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        messages=messages,
    )
    return response.content[0].text
