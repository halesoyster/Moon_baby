"""
moon_baby — FastAPI application

Single responsibility: receive Telegram webhook POSTs, orchestrate the
agent loop, write results to Supabase, and reply to the sender.

Architectural rules enforced here:
  1. RLS set_rls_context() called before every DB query.
  2. Agent never touches the DB — it returns text only.
  3. SUPABASE_SERVICE_KEY stays server-side.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response

from agent.system_prompt import build_system_prompt
from api.agent import run_agent
from api.db import (
    close_pool,
    get_conn,
    init_pool,
    load_conversation_history,
    load_family_memory,
    resolve_family,
    save_message,
)
from api.middleware import set_rls_context
from data.models import Family, Member

load_dotenv()

log = logging.getLogger("moon_baby")
logging.basicConfig(level=logging.INFO)

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"

WHISPER_CLI = os.environ.get("WHISPER_CLI", "/opt/homebrew/bin/whisper-cli")
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "/usr/local/share/whisper-cpp/ggml-base.en.bin")


# ---------------------------------------------------------------------------
# Lifespan: init / teardown DB pool
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio
    from detectors.feed_gap import start_scheduler

    await init_pool()
    log.info("DB pool initialised")

    scheduler_task = asyncio.create_task(start_scheduler())
    log.info("feed_gap scheduler started")

    yield

    scheduler_task.cancel()
    await close_pool()
    log.info("DB pool closed")


app = FastAPI(title="moon_baby", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Telegram helpers
# ---------------------------------------------------------------------------

async def send_telegram_message(chat_id: str, text: str) -> None:
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{TELEGRAM_API}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"},
        )
        r.raise_for_status()


async def send_telegram_message_with_buttons(
    chat_id: str, text: str, reply_markup: dict
) -> dict:
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{TELEGRAM_API}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "Markdown",
                "reply_markup": reply_markup,
            },
        )
        r.raise_for_status()
        return r.json()


async def _download_voice(file_id: str) -> bytes:
    """Download a Telegram voice note and return raw bytes."""
    async with httpx.AsyncClient() as client:
        r = await client.get(f"{TELEGRAM_API}/getFile", params={"file_id": file_id})
        r.raise_for_status()
        file_path = r.json()["result"]["file_path"]
        audio_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}"
        audio_r = await client.get(audio_url)
        audio_r.raise_for_status()
        return audio_r.content


async def _transcribe_via_openai(audio_bytes: bytes) -> str | None:
    """Transcribe audio using OpenAI Whisper API. Requires OPENAI_API_KEY."""
    openai_key = os.environ.get("OPENAI_API_KEY")
    if not openai_key:
        return None

    try:
        import openai
    except ImportError:
        log.warning("openai package not installed — skipping OpenAI transcription")
        return None

    client = openai.AsyncOpenAI(api_key=openai_key)
    try:
        response = await client.audio.transcriptions.create(
            model="whisper-1",
            file=("voice.oga", audio_bytes, "audio/ogg"),
        )
        return response.text.strip() or None
    except Exception as e:
        log.warning("OpenAI transcription failed: %s", e)
        return None


async def _transcribe_via_whisper_cli(audio_bytes: bytes) -> str | None:
    """Transcribe audio using local whisper-cli + ffmpeg. Local dev only."""
    with tempfile.NamedTemporaryFile(suffix=".oga", delete=False) as f:
        f.write(audio_bytes)
        oga_path = f.name

    wav_path = oga_path.replace(".oga", ".wav")
    try:
        ffmpeg = os.environ.get("FFMPEG", "/opt/homebrew/bin/ffmpeg")
        conv = await asyncio.to_thread(
            subprocess.run,
            [ffmpeg, "-y", "-i", oga_path, "-ar", "16000", "-ac", "1", wav_path],
            capture_output=True,
            timeout=30,
        )
        if conv.returncode != 0:
            return None

        result = await asyncio.to_thread(
            subprocess.run,
            [WHISPER_CLI, "-m", WHISPER_MODEL, "-f", wav_path, "-np", "-nt"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            return None
        import re
        transcript = re.sub(r"\[\d{2}:\d{2}:\d{2}\.\d{3} --> \d{2}:\d{2}:\d{2}\.\d{3}\]", "", result.stdout)
        return transcript.strip() or None
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    finally:
        for p in (oga_path, wav_path):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass


async def transcribe_voice(file_id: str) -> str | None:
    """
    Transcribe a Telegram voice note.
    Tier 1 (prod + local): Claude API — no local binaries required.
    Tier 2 (local fallback): whisper-cli + ffmpeg.
    """
    try:
        audio_bytes = await _download_voice(file_id)
    except Exception as e:
        log.warning("Failed to download voice note %s: %s", file_id, e)
        return None

    # Try OpenAI Whisper API first (prod)
    transcript = await _transcribe_via_openai(audio_bytes)
    if transcript:
        log.info("OpenAI transcript: %r", transcript[:100])
        return transcript

    # Fall back to whisper-cli for local dev
    transcript = await _transcribe_via_whisper_cli(audio_bytes)
    if transcript:
        log.info("whisper-cli transcript: %r", transcript[:100])
        return transcript

    return None


async def answer_callback_query(callback_query_id: str, text: str = "") -> None:
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{TELEGRAM_API}/answerCallbackQuery",
            json={"callback_query_id": callback_query_id, "text": text},
        )


# ---------------------------------------------------------------------------
# DB helpers that need RLS set first
# ---------------------------------------------------------------------------

async def _load_family_row(family_id: str, conn) -> dict:
    row = await conn.fetchrow("SELECT * FROM families WHERE family_id = $1", family_id)
    if not row:
        raise ValueError(f"Family not found: {family_id}")
    return dict(row)


async def _load_member_row(member_id: str, conn) -> dict:
    row = await conn.fetchrow("SELECT * FROM members WHERE member_id = $1", member_id)
    if not row:
        raise ValueError(f"Member not found: {member_id}")
    return dict(row)


async def _load_active_reminders(family_id: str, conn) -> list[dict]:
    rows = await conn.fetch(
        "SELECT * FROM scheduled_reminders WHERE family_id = $1 AND active = TRUE",
        family_id,
    )
    return [dict(r) for r in rows]


def _row_to_family(row: dict) -> Family:
    from data.models import FeedingMode, NewsletterFrequency, PersonaTone

    sources = row["preferred_sources"]
    if isinstance(sources, str):
        sources = json.loads(sources)

    return Family(
        family_id=str(row["family_id"]),
        baby_name=row["baby_name"],
        baby_dob=row["baby_dob"],
        agent_name=row["agent_name"],
        persona_tone=PersonaTone(row["persona_tone"]),
        preferred_sources=sources,
        newsletter_frequency=NewsletterFrequency(row["newsletter_frequency"] or "weekly"),
        alert_threshold_hours=row["alert_threshold_hours"],
        feeding_mode=FeedingMode(row["feeding_mode"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_member(row: dict) -> Member:
    from data.models import MemberRole

    return Member(
        member_id=str(row["member_id"]),
        family_id=str(row["family_id"]),
        chat_id=row["chat_id"],
        name=row["name"],
        role=MemberRole(row["role"]),
        active=row["active"],
        created_at=row["created_at"],
    )


# ---------------------------------------------------------------------------
# POST /webhook — main entry point
# ---------------------------------------------------------------------------

@app.post("/webhook")
async def telegram_webhook(request: Request) -> dict:
    body: dict[str, Any] = await request.json()

    # Handle inline button callbacks
    if "callback_query" in body:
        await _handle_callback(body["callback_query"])
        return {"ok": True}

    message = body.get("message")
    if not message:
        return {"ok": True}

    chat_id = str(message["chat"]["id"])
    text = message.get("text", "").strip()

    # Handle voice notes via whisper-cli transcription
    if not text and "voice" in message:
        file_id = message["voice"]["file_id"]
        transcript = await transcribe_voice(file_id)
        if transcript:
            text = transcript
            log.info("Transcribed voice note for chat %s: %s", chat_id, text[:80])
        else:
            await send_telegram_message(chat_id, "Sorry, I couldn't transcribe that voice note. Try typing it instead.")
            return {"ok": True}

    if not text:
        return {"ok": True}

    try:
        async for conn in get_conn():
            # Wrap the whole DB block in a transaction so SET LOCAL ROLE
            # and set_config(..., TRUE) inside set_rls_context() persist
            # across queries. On commit, both auto-discard and the pooled
            # connection returns to postgres role.
            async with conn.transaction():
                # 1. Resolve family — uses SECURITY DEFINER function so it
                #    works before RLS context is set.
                family_id, member_id = await resolve_family(chat_id, conn)

                # 2. Set RLS context — subsequent queries run as moon_baby_app
                #    and are filtered by the family_isolation policies.
                await set_rls_context(conn, family_id)

                # 3. Load family profile, member, memory, history
                family_row = await _load_family_row(family_id, conn)
                member_row = await _load_member_row(member_id, conn)
                family_memory = await load_family_memory(family_id, conn)
                history = await load_conversation_history(member_id, conn)
                reminder_rows = await _load_active_reminders(family_id, conn)

                family = _row_to_family(family_row)
                member = _row_to_member(member_row)

                # 4. Build system prompt
                from data.models import ScheduledReminder, ReminderType, ReminderFrequency
                reminders = []
                for r in reminder_rows:
                    try:
                        reminders.append(ScheduledReminder(
                            reminder_id=str(r["reminder_id"]),
                            family_id=str(r["family_id"]),
                            reminder_type=ReminderType(r["reminder_type"]),
                            name=r["name"],
                            frequency=ReminderFrequency(r["frequency"]),
                            time_of_day=r.get("time_of_day"),
                            day_of_week=r.get("day_of_week"),
                            active=r["active"],
                            notes=r.get("notes"),
                        ))
                    except Exception:
                        pass  # skip any reminder with unexpected enum values

                system_prompt = build_system_prompt(
                    family=family,
                    member=member,
                    family_memory_content=family_memory,
                    active_reminders=reminders if reminders else None,
                )

                # 5. Call Claude
                reply = await run_agent(system_prompt, history, text)

                # 6. Persist both sides of the exchange
                await save_message(family_id, member_id, "user", text, conn)
                await save_message(family_id, member_id, "assistant", reply, conn)

    except ValueError as e:
        log.warning("Webhook error: %s", e)
        await send_telegram_message(
            chat_id,
            "Sorry, I don't recognise this chat. Ask the family admin to add you via provision_user.py.",
        )
        return {"ok": True}
    except Exception as e:
        log.exception("Unhandled error in webhook: %s", e)
        await send_telegram_message(chat_id, "Something went wrong on my end. Try again in a moment.")
        return {"ok": True}

    await send_telegram_message(chat_id, reply)
    return {"ok": True}


# ---------------------------------------------------------------------------
# POST /callback — inline button responses
# ---------------------------------------------------------------------------

async def _handle_callback(cq: dict) -> None:
    callback_query_id = cq["id"]
    chat_id = str(cq["message"]["chat"]["id"])
    data: str = cq.get("data", "")

    if data.startswith("skip:"):
        pending_id = data.split(":", 1)[1]
        await _dismiss_pending_memory(pending_id, chat_id)
        await answer_callback_query(callback_query_id, "Got it, noted.")
    elif data == "log_feed":
        await answer_callback_query(callback_query_id)
        await send_telegram_message(chat_id, "Go ahead — tell me about the feed.")
    else:
        await answer_callback_query(callback_query_id)


async def _dismiss_pending_memory(pending_id: str, chat_id: str) -> None:
    try:
        async for conn in get_conn():
            async with conn.transaction():
                family_id, _ = await resolve_family(chat_id, conn)
                await set_rls_context(conn, family_id)
                await conn.execute(
                    "UPDATE pending_memories SET status = 'rejected', updated_at = $1 WHERE pending_id = $2",
                    datetime.now(timezone.utc),
                    pending_id,
                )
    except Exception as e:
        log.warning("Could not dismiss pending memory %s: %s", pending_id, e)


@app.post("/callback")
async def telegram_callback(request: Request) -> dict:
    body = await request.json()
    if "callback_query" in body:
        await _handle_callback(body["callback_query"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "moon_baby"}
