"""
moon_baby — Agent loop

Builds the system prompt and calls the Claude API. The agent only returns
text — it never touches the database directly. All DB writes happen in
main.py after parsing the response.
"""

from __future__ import annotations

import os

import anthropic
from dotenv import load_dotenv

load_dotenv()

_client = anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"])

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 1024


async def run_agent(
    system_prompt: str,
    conversation_history: list[dict],
    user_message: str,
) -> str:
    """
    Append user_message to history and call Claude. Returns the assistant reply text.

    conversation_history: list of {"role": "user"|"assistant", "content": str}
    """
    messages = conversation_history + [{"role": "user", "content": user_message}]

    # anthropic.Anthropic is sync; wrapping in asyncio.to_thread keeps the
    # FastAPI event loop free during the API call.
    import asyncio

    response = await asyncio.to_thread(
        _client.messages.create,
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        messages=messages,
    )
    return response.content[0].text
