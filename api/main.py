"""
moon_baby — FastAPI application

Single responsibility: receive Telegram webhook POSTs, orchestrate the
agent loop, write results to Supabase, and reply to the sender.

Architectural rules enforced here:
  1. RLS set_rls_context() called before every DB query.
  2. Agent never touches the DB — it returns text only.
  3. SUPABASE_SERVICE_KEY stays server-side.
  4. /memory command is handled by the API layer, not the agent.
  5. Edit-flow state machine lives here; agent is not involved.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import tempfile
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request

from agent.system_prompt import build_system_prompt
from agent.welcome import render_welcome
from api.agent import run_agent, run_agent_loop, ToolContext
from api.db import (
    claim_invitation_and_provision_member,
    close_pool,
    get_conn,
    init_pool,
    is_chat_id_provisioned,
    delete_event,
    format_correction_confirmation,
    format_deletion_confirmation,
    format_logged_confirmation,
    load_conversation_history,
    load_family_memory,
    load_recent_events,
    load_recent_events_summary,
    lookup_invitation,
    record_invitation_claim_failure,
    resolve_family,
    save_event,
    save_message,
    update_event,
)
from api.event_extractor import extract_events, looks_like_event
from api.event_corrector import looks_like_correction, resolve_correction
from api.injection import check_for_injection
from api.middleware import set_rls_context
from data.models import Family, Member

load_dotenv()

log = logging.getLogger("moon_baby")
logging.basicConfig(level=logging.INFO)

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"

# Deduplication for Telegram webhook retries. Telegram retries if it doesn't
# receive a 200 within ~60s; each retry carries the same update_id. Bounded
# to avoid unbounded growth; cleared (not pruned) when full — safe because
# retries arrive within seconds, not across server restarts.
_SEEN_UPDATE_IDS: set[int] = set()
_SEEN_IDS_MAX = 500

WHISPER_CLI = os.environ.get("WHISPER_CLI", "/opt/homebrew/bin/whisper-cli")
WHISPER_MODEL = os.environ.get(
    "WHISPER_MODEL", "/usr/local/share/whisper-cpp/ggml-base.en.bin"
)

# Edit-flow timeout — how long a parent's next message is treated as the
# edit reply before we give up and treat it as a new conversation turn.
_EDIT_TIMEOUT_SECONDS = 300  # 5 minutes

# Section headers used when appending confirmed memories to family_memory.md
_SECTION_HEADERS: dict[str, str] = {
    "baby_patterns":      "## Baby Patterns",
    "what_works":         "## What Works",
    "what_doesnt_work":   "## What Doesn't Work",
    "family_preferences": "## Family Preferences",
}

# Telegram message character limit (reserve 96 for trailing notes)
_TG_LIMIT = 4000

# Memory archival — auto-propose when entry_count hits the threshold
_ARCHIVE_THRESHOLD = 50   # entries that trigger an archival proposal
_ARCHIVE_BATCH = 10       # oldest entries moved per archive run

# Threshold evolution — detectors eligible for self-tuning via confirmed memory
# Maps detector_id → (unit_label, min_delta_to_propose)
# feed_gap: threshold_value is in hours; awake_window: threshold_value is in minutes
_THRESHOLD_DETECTORS: dict[str, tuple[str, float]] = {
    "feed_gap":     ("hours",   0.5),   # propose if new value differs by ≥30 min
    "awake_window": ("minutes", 30.0),  # propose if new value differs by ≥30 min
}


# ---------------------------------------------------------------------------
# Lifespan: DB pool + detector schedulers
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    from detectors.vitamin_d import start_scheduler as vitd_sched
    from detectors.vitamin_k import start_scheduler as vitk_sched
    from jobs.daily_summary import start_scheduler as summary_sched
    from jobs.eod_recap import start_scheduler as eod_recap_sched
    from jobs.observe_patterns import start_scheduler as observe_sched
    from jobs.weekly_newsletter import start_scheduler as weekly_sched

    await init_pool()
    log.info("DB pool initialised")

    # Retired: feed_gap, data_freshness, awake_window, diaper_wet_low, feed_count_eod
    # Replaced by eod_recap — one daily reconcile recap at 8pm local with a
    # correction invite, instead of multiple real-time nudges.
    tasks = [
        asyncio.create_task(vitd_sched(),          name="vitamin_d"),
        asyncio.create_task(vitk_sched(),          name="vitamin_k"),
        asyncio.create_task(summary_sched(),       name="daily_summary"),
        asyncio.create_task(eod_recap_sched(),     name="eod_recap"),
        asyncio.create_task(weekly_sched(),        name="weekly_newsletter"),
        asyncio.create_task(observe_sched(),       name="observe_patterns"),
    ]
    log.info("Started %d schedulers", len(tasks))

    yield

    for t in tasks:
        t.cancel()
    await close_pool()
    log.info("DB pool closed")


app = FastAPI(title="moon_baby", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def _proposal_keyboard(pending_id: str) -> dict:
    """Inline keyboard with Save / Edit / Skip for a memory proposal."""
    return {
        "inline_keyboard": [[
            {"text": "✅ Save",  "callback_data": f"save:{pending_id}"},
            {"text": "✏️ Edit", "callback_data": f"edit:{pending_id}"},
            {"text": "⏭ Skip", "callback_data": f"skip:{pending_id}"},
        ]]
    }


def _append_to_memory_content(content: str, section: str, proposed_text: str) -> str:
    """
    Append proposed_text as a bullet under the right section header in the
    family_memory markdown. Creates the section if it doesn't exist yet.
    """
    header = _SECTION_HEADERS.get(
        section, f"## {section.replace('_', ' ').title()}"
    )
    entry = f"- {proposed_text}"
    lines = content.split("\n")
    header_lower = header.lower()

    # Find the section (case-insensitive) and locate the insertion point
    insert_at: int | None = None
    in_section = False
    for i, line in enumerate(lines):
        if line.strip().lower() == header_lower:
            in_section = True
        elif in_section and line.startswith("## "):
            insert_at = i
            break

    if in_section:
        # Append before the next section (or at EOF if insert_at is None)
        if insert_at is None:
            lines.append(entry)
        else:
            lines.insert(insert_at, entry)
        return "\n".join(lines)
    else:
        # Section doesn't exist — append at end of document
        sep = "\n\n" if content.strip() else ""
        return f"{content}{sep}{header}\n{entry}"


def _paginate(text: str, limit: int = _TG_LIMIT) -> list[str]:
    """Split text into Telegram-safe chunks."""
    chunks = []
    while text:
        chunks.append(text[:limit])
        text = text[limit:]
    return chunks or [""]


# ---------------------------------------------------------------------------
# Threshold evolution helpers (pure extraction + async propose/execute)
# ---------------------------------------------------------------------------

# feed_gap patterns → value in hours
_FEED_GAP_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:feeds?|feeding)\s+every\s+(\d+(?:\.\d+)?)\s*h(?:ours?)?", re.I),
    re.compile(r"(\d+(?:\.\d+)?)\s*h(?:ours?)?\s+between\s+feeds?", re.I),
    re.compile(r"goes\s+(\d+(?:\.\d+)?)\s*h(?:ours?)?\s+between\s+feeds?", re.I),
    re.compile(r"feed\s+gap\s+(?:of\s+)?(\d+(?:\.\d+)?)\s*h(?:ours?)?", re.I),
    re.compile(r"naturally\s+goes\s+(\d+(?:\.\d+)?)\s*h(?:ours?)?", re.I),
]

# awake_window patterns → value in minutes
_AWAKE_PATTERNS_HOURS: list[re.Pattern[str]] = [
    re.compile(r"awake\s+(?:for\s+|window\s+(?:of\s+|is\s+)?)?(\d+(?:\.\d+)?)\s*h(?:ours?)?", re.I),
    re.compile(r"awake\s+window\s+(?:of\s+)?(\d+(?:\.\d+)?)\s*h(?:ours?)?", re.I),
    re.compile(r"(\d+(?:\.\d+)?)\s*h(?:ours?)?\s+awake\s+window", re.I),
    re.compile(r"stays\s+awake\s+(\d+(?:\.\d+)?)\s*h(?:ours?)?", re.I),
]
_AWAKE_PATTERNS_MINUTES: list[re.Pattern[str]] = [
    re.compile(r"awake\s+(?:for\s+)?(\d+)\s*min(?:utes?)?", re.I),
    re.compile(r"(\d+)\s*min(?:utes?)?\s+awake\s+window", re.I),
    re.compile(r"awake\s+window.{0,25}?(\d+)\s*min(?:utes?)?", re.I),  # "awake window is about 90 min"
    re.compile(r"stays\s+awake\s+(\d+)\s*min(?:utes?)?", re.I),
]


def _extract_threshold_hints(text: str) -> list[dict]:
    """
    Scan confirmed memory text for numeric hints about detector thresholds.
    Returns a list of {detector_id, new_value} dicts where new_value is in
    the same units as detectors.threshold_value (hours for feed_gap, minutes
    for awake_window). Returns [] if no qualifying patterns found.

    Sprint 2 scope: feed_gap and awake_window only.
    """
    hints: list[dict] = []

    # feed_gap — value in hours
    for pattern in _FEED_GAP_PATTERNS:
        m = pattern.search(text)
        if m:
            val = float(m.group(1))
            if 1.0 <= val <= 8.0:  # sanity range: 1–8 hours
                hints.append({"detector_id": "feed_gap", "new_value": val})
                break  # one hint per detector

    # awake_window — value in minutes (convert hours → minutes where needed)
    for pattern in _AWAKE_PATTERNS_HOURS:
        m = pattern.search(text)
        if m:
            val = float(m.group(1)) * 60  # hours → minutes
            if 15 <= val <= 360:  # sanity range: 15min–6h
                hints.append({"detector_id": "awake_window", "new_value": val})
                break
    else:
        for pattern in _AWAKE_PATTERNS_MINUTES:
            m = pattern.search(text)
            if m:
                val = float(m.group(1))
                if 15 <= val <= 360:
                    hints.append({"detector_id": "awake_window", "new_value": val})
                    break

    return hints


def _format_threshold_proposed_text(
    detector_id: str,
    old_value: float,
    new_value: float,
    unit: str,
) -> str:
    """Human-readable proposed_text for a threshold update proposal."""
    if unit == "hours":
        return (
            f"Update {detector_id.replace('_', ' ')} alert threshold "
            f"from {old_value:.1f}h to {new_value:.1f}h"
        )
    else:
        return (
            f"Update {detector_id.replace('_', ' ')} alert threshold "
            f"from {int(old_value)}min to {int(new_value)}min"
        )


def _archive_keyboard(pending_id: str) -> dict:
    """Save / Skip only — no Edit button for archival proposals."""
    return {
        "inline_keyboard": [[
            {"text": "✅ Archive", "callback_data": f"save:{pending_id}"},
            {"text": "⏭ Skip",    "callback_data": f"skip:{pending_id}"},
        ]]
    }


def _parse_memory_entries(content: str) -> list[tuple[str, str]]:
    """
    Parse family_memory markdown into a flat list of (section_key, bullet_text)
    pairs in document order. Only '- ' bullets inside a known section are included.
    """
    header_to_key = {v.lower(): k for k, v in _SECTION_HEADERS.items()}
    entries: list[tuple[str, str]] = []
    current_key: str | None = None
    for line in content.split("\n"):
        stripped = line.strip()
        if stripped.lower() in header_to_key:
            current_key = header_to_key[stripped.lower()]
        elif stripped.startswith("- ") and current_key is not None:
            entries.append((current_key, stripped[2:]))
    return entries


def _rebuild_without_entries(
    content: str,
    to_remove: list[tuple[str, str]],
) -> str:
    """
    Return content with each (section_key, bullet_text) pair removed.
    Sections that become entirely empty are dropped from the output.
    """
    remove_set = set(to_remove)
    header_to_key = {v.lower(): k for k, v in _SECTION_HEADERS.items()}

    # Parse into ordered sections: [(header_line, [remaining_entry_lines]), ...]
    sections: list[tuple[str, list[str]]] = []
    current_header: str | None = None
    current_key: str | None = None
    current_entries: list[str] = []

    for line in content.split("\n"):
        stripped = line.strip()
        if stripped.lower() in header_to_key:
            if current_header is not None:
                sections.append((current_header, current_entries))
            current_header = line
            current_key = header_to_key[stripped.lower()]
            current_entries = []
        elif stripped.startswith("- ") and current_key is not None:
            bullet_text = stripped[2:]
            if (current_key, bullet_text) not in remove_set:
                current_entries.append(line)
        # Blank lines inside sections are collapsed — not preserved

    if current_header is not None:
        sections.append((current_header, current_entries))

    # Emit only non-empty sections
    parts: list[str] = []
    for header, entries in sections:
        if entries:
            if parts:
                parts.append("")  # blank line between sections
            parts.append(header)
            parts.extend(entries)

    return "\n".join(parts)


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


async def answer_callback_query(callback_query_id: str, text: str = "") -> None:
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{TELEGRAM_API}/answerCallbackQuery",
            json={"callback_query_id": callback_query_id, "text": text},
        )


async def _download_voice(file_id: str) -> bytes:
    async with httpx.AsyncClient() as client:
        r = await client.get(f"{TELEGRAM_API}/getFile", params={"file_id": file_id})
        r.raise_for_status()
        file_path = r.json()["result"]["file_path"]
        audio_url = (
            f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}"
        )
        audio_r = await client.get(audio_url)
        audio_r.raise_for_status()
        return audio_r.content


async def _transcribe_via_openai(audio_bytes: bytes) -> str | None:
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
        transcript = re.sub(
            r"\[\d{2}:\d{2}:\d{2}\.\d{3} --> \d{2}:\d{2}:\d{2}\.\d{3}\]",
            "",
            result.stdout,
        )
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
    try:
        audio_bytes = await _download_voice(file_id)
    except Exception as e:
        log.warning("Failed to download voice note %s: %s", file_id, e)
        return None
    transcript = await _transcribe_via_openai(audio_bytes)
    if transcript:
        log.info("OpenAI transcript: %r", transcript[:100])
        return transcript
    transcript = await _transcribe_via_whisper_cli(audio_bytes)
    if transcript:
        log.info("whisper-cli transcript: %r", transcript[:100])
        return transcript
    return None


# ---------------------------------------------------------------------------
# DB helpers (RLS must be set before calling these)
# ---------------------------------------------------------------------------

async def _load_family_row(family_id: str, conn) -> dict:
    row = await conn.fetchrow(
        "SELECT * FROM families WHERE family_id = $1", uuid.UUID(family_id)
    )
    if not row:
        raise ValueError(f"Family not found: {family_id}")
    return dict(row)


async def _load_member_row(member_id: str, conn) -> dict:
    row = await conn.fetchrow(
        "SELECT * FROM members WHERE member_id = $1", uuid.UUID(member_id)
    )
    if not row:
        raise ValueError(f"Member not found: {member_id}")
    return dict(row)


async def _load_active_reminders(family_id: str, conn) -> list[dict]:
    rows = await conn.fetch(
        "SELECT * FROM scheduled_reminders WHERE family_id = $1 AND active = TRUE",
        uuid.UUID(family_id),
    )
    return [dict(r) for r in rows]


async def _clear_edit_state_tx(member_id: str, conn) -> None:
    """Wipe the pending_edit_id/started_at fields. Must be inside a tx."""
    await conn.execute(
        """
        UPDATE members
           SET pending_edit_id = NULL, pending_edit_started_at = NULL
         WHERE member_id = $1
        """,
        uuid.UUID(member_id),
    )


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

    update_id = body.get("update_id")
    if update_id is not None:
        if update_id in _SEEN_UPDATE_IDS:
            log.warning("Duplicate update_id %d — webhook retry dropped", update_id)
            return {"ok": True}
        _SEEN_UPDATE_IDS.add(update_id)
        if len(_SEEN_UPDATE_IDS) > _SEEN_IDS_MAX:
            _SEEN_UPDATE_IDS.clear()

    # Inline button taps come through here (Telegram sends them to /webhook
    # unless a separate /callback URL is configured)
    if "callback_query" in body:
        await _handle_callback(body["callback_query"])
        return {"ok": True}

    message = body.get("message")
    if not message:
        return {"ok": True}

    chat_id = str(message["chat"]["id"])
    text = message.get("text", "").strip()

    # Transcribe voice notes
    if not text and "voice" in message:
        file_id = message["voice"]["file_id"]
        transcript = await transcribe_voice(file_id)
        if transcript:
            text = transcript
            log.info("Transcribed voice for chat %s: %s", chat_id, text[:80])
        else:
            await send_telegram_message(
                chat_id,
                "Sorry, I couldn't transcribe that. Try typing it instead.",
            )
            return {"ok": True}

    if not text:
        return {"ok": True}

    # /start [<code>] — invitation redemption (Sprint 3). Must run BEFORE
    # resolve_family() because the inviter's chat_id is by definition not yet
    # a member of any family.
    if text == "/start" or text.startswith("/start "):
        code = text[len("/start"):].strip()
        await _handle_start_command(chat_id, code)
        return {"ok": True}

    # Collected inside the transaction, consumed after it commits
    reply: str = ""
    reply_markup: dict | None = None
    extra_messages: list[str] = []       # overflow pages for /memory full
    pending_proposals: list[dict] = []   # propose_memory keyboard sends (Sprint 2)

    try:
        async for conn in get_conn():
            async with conn.transaction():
                # ── 1. Resolve identity (pre-RLS SECURITY DEFINER function) ──
                family_id, member_id = await resolve_family(chat_id, conn)

                # ── 2. Set RLS — all subsequent queries are family-scoped ──
                await set_rls_context(conn, family_id)

                # ── 3. Load member row early (needed for edit state check) ──
                member_row = await _load_member_row(member_id, conn)

                # ── 3b. Injection detection (audit only — no blocking) ──
                matched = check_for_injection(text)
                if matched:
                    log.warning(
                        "Injection patterns detected family=%s member=%s patterns=%s",
                        family_id, member_id, matched,
                    )
                    await conn.execute(
                        """
                        INSERT INTO audit_log
                            (family_id, member_id, action, new_value)
                        VALUES ($1, $2, 'injection_attempt_detected', $3)
                        """,
                        uuid.UUID(family_id),
                        uuid.UUID(member_id),
                        ", ".join(matched),
                    )

                # ── 4. /memory command — API layer, not the agent ──
                text_lower = text.lower().strip()
                if text_lower.startswith("/memory"):
                    full = "full" in text_lower
                    content = await load_family_memory(family_id, conn)
                    if not content:
                        reply = "_(no memory entries yet)_"
                    else:
                        pages = _paginate(content)
                        reply = pages[0]
                        if len(pages) > 1 and not full:
                            reply += (
                                "\n\n_…type `/memory full` to receive the rest_"
                            )
                        elif len(pages) > 1 and full:
                            extra_messages = pages[1:]
                    # Do not call the agent or save to conversation history

                # ── 5. Edit state machine ──
                elif member_row.get("pending_edit_id") is not None:
                    pending_edit_id = str(member_row["pending_edit_id"])
                    started_at = member_row.get("pending_edit_started_at")

                    if started_at is not None:
                        if started_at.tzinfo is None:
                            started_at = started_at.replace(tzinfo=timezone.utc)
                        age_sec = (
                            datetime.now(timezone.utc) - started_at
                        ).total_seconds()
                    else:
                        age_sec = _EDIT_TIMEOUT_SECONDS + 1  # treat as expired

                    if age_sec <= _EDIT_TIMEOUT_SECONDS:
                        # This message IS the edited proposed_text
                        now = datetime.now(timezone.utc)
                        await conn.execute(
                            """
                            UPDATE pending_memories
                               SET proposed_text = $1, updated_at = $2
                             WHERE pending_id = $3 AND status = 'pending'
                            """,
                            text,
                            now,
                            uuid.UUID(pending_edit_id),
                        )
                        await _clear_edit_state_tx(member_id, conn)
                        await conn.execute(
                            """
                            INSERT INTO audit_log
                                (family_id, member_id, action, field_changed, new_value)
                            VALUES ($1, $2, 'memory_edited', 'pending_id', $3)
                            """,
                            uuid.UUID(family_id),
                            uuid.UUID(member_id),
                            pending_edit_id,
                        )
                        log.info(
                            "Edit applied to pending %s by member %s",
                            pending_edit_id,
                            member_id,
                        )
                        # Re-send the proposal with the updated text
                        reply = text
                        reply_markup = _proposal_keyboard(pending_edit_id)
                        # Do not call the agent

                    else:
                        # Edit window expired — clear state and fall through
                        # to the normal agent path
                        await _clear_edit_state_tx(member_id, conn)
                        log.info(
                            "Edit state expired for member %s — treating as normal message",
                            member_id,
                        )
                        # (falls through to agent call below)

                # ── 6. Normal agent path ──
                if not reply and reply_markup is None:
                    family_row = await _load_family_row(family_id, conn)
                    tz_name = family_row.get("timezone") if family_row else None
                    family_memory_content = await load_family_memory(family_id, conn)
                    history = await load_conversation_history(member_id, conn)
                    reminder_rows = await _load_active_reminders(family_id, conn)
                    recent_events_summary = await load_recent_events_summary(
                        family_id,
                        conn,
                        tz_name=tz_name,
                    )

                    family = _row_to_family(family_row)
                    member = _row_to_member(member_row)

                    from data.models import (
                        ReminderFrequency,
                        ReminderType,
                        ScheduledReminder,
                    )
                    reminders = []
                    for r in reminder_rows:
                        try:
                            reminders.append(
                                ScheduledReminder(
                                    reminder_id=str(r["reminder_id"]),
                                    family_id=str(r["family_id"]),
                                    reminder_type=ReminderType(r["reminder_type"]),
                                    name=r["name"],
                                    frequency=ReminderFrequency(r["frequency"]),
                                    time_of_day=r.get("time_of_day"),
                                    day_of_week=r.get("day_of_week"),
                                    active=r["active"],
                                    notes=r.get("notes"),
                                )
                            )
                        except Exception:
                            pass

                    system_prompt = build_system_prompt(
                        family=family,
                        member=member,
                        family_memory_content=family_memory_content,
                        recent_events_summary=recent_events_summary or None,
                        active_reminders=reminders if reminders else None,
                        tz_name=tz_name,
                    )

                    # Appendix C — double-write-safe tool loop integration.
                    # The agent loop drives tool calls (log/correct/delete) inside
                    # this RLS transaction. If it took a data action, skip the Haiku
                    # extractor/corrector backstops to prevent double-writes. Backstops
                    # remain active when no tool was called (Sprint 4 retires them).
                    ctx = ToolContext(
                        conn=conn,
                        family_id=family_id,
                        member_id=member_id,
                        tz_name=tz_name,
                        baby_name=family.baby_name,
                    )
                    reply = await run_agent_loop(system_prompt, history, text, ctx)
                    await save_message(family_id, member_id, "user", text, conn)

                    if not ctx.took_data_action:
                        # Backstop path: agent took no data action this turn.
                        # Run the Haiku corrector/extractor to preserve logging
                        # reliability during the transition (retire in Sprint 4).
                        applied, reply = await _maybe_apply_correction(
                            text=text, reply=reply, family_id=family_id, family=family,
                            member_id=member_id, tz_name=tz_name, conn=conn,
                        )
                        if not applied:
                            reply = await _extract_and_confirm(
                                text=text, reply=reply, family_id=family_id, family=family,
                                member_id=member_id, tz_name=tz_name, conn=conn,
                            )
                    else:
                        # Tool path: build deterministic verify-then-confirm footer from
                        # every write that actually persisted (logged + corrected + deleted).
                        footer_parts: list[str] = []
                        if ctx.saved_events:
                            footer_parts.append(
                                format_logged_confirmation(ctx.saved_events, family.baby_name, tz_name)
                            )
                        for m in ctx.mutations:
                            if m["type"] == "correct":
                                footer_parts.append(
                                    format_correction_confirmation(m["event"], family.baby_name, tz_name)
                                )
                            elif m["type"] == "delete":
                                footer_parts.append(
                                    format_deletion_confirmation(m["event"], family.baby_name, tz_name)
                                )
                        if footer_parts:
                            reply = reply.rstrip() + "\n\n" + "\n\n".join(footer_parts)

                        # Collect memory proposals to send as keyboard messages after commit
                        pending_proposals.extend(ctx.pending_proposals)

                    await save_message(family_id, member_id, "assistant", reply, conn)

    except ValueError as e:
        log.warning("Webhook resolve error: %s", e)
        await send_telegram_message(
            chat_id,
            "Sorry, I don't recognise this chat. "
            "Ask the family admin to add you via provision_user.py.",
        )
        return {"ok": True}
    except Exception as e:
        log.exception("Unhandled webhook error: %s", e)
        await send_telegram_message(
            chat_id, "Something went wrong on my end. Try again in a moment."
        )
        return {"ok": True}

    # Send after the transaction commits
    if reply_markup:
        await send_telegram_message_with_buttons(chat_id, reply, reply_markup)
    elif reply:
        await send_telegram_message(chat_id, reply)
    for page in extra_messages:
        await send_telegram_message(chat_id, page)

    # Memory proposals from propose_memory tool: each gets its own keyboard message
    for proposal in pending_proposals:
        await send_telegram_message_with_buttons(
            chat_id,
            f"💭 Worth saving to memory?\n\n_{proposal['proposed_text']}_",
            _proposal_keyboard(proposal["pending_id"]),
        )

    return {"ok": True}


# ---------------------------------------------------------------------------
# Logging / correction helpers (called from the webhook's normal agent path)
# ---------------------------------------------------------------------------

async def _maybe_apply_correction(
    *, text: str, reply: str, family_id: str, family, member_id: str, tz_name, conn,
) -> tuple[bool, str]:
    """
    If this turn corrects or deletes one of the family's recent events, apply it
    via the RLS-scoped primitive and append a deterministic confirmation.
    Returns (applied, reply). Non-fatal: any failure returns (False, reply) so
    the turn falls through to normal logging.
    """
    if not looks_like_correction(text):
        return False, reply
    try:
        recent = await load_recent_events(family_id, conn, hours=24, tz_name=tz_name)
        if not recent:
            return False, reply
        corr = await resolve_correction(
            user_message=text, agent_reply=reply, recent_events=recent, tz_name=tz_name,
        )
        if corr is None:
            return False, reply
        if corr.action == "delete":
            removed = await delete_event(
                event_id=corr.event_id, family_id=family_id,
                member_id=member_id, conn=conn,
            )
            if removed:
                log.info("event deleted via correction: family=%s", family_id)
                conf = format_deletion_confirmation(removed, family.baby_name, tz_name=tz_name)
                return True, f"{reply}\n\n{conf}"
        elif corr.action == "correct":
            updated = await update_event(
                event_id=corr.event_id, family_id=family_id, member_id=member_id,
                event_type=corr.event_type, event_timestamp=corr.event_timestamp,
                parsed_data=corr.parsed_data, conn=conn,
            )
            if updated:
                log.info("event corrected via correction: family=%s", family_id)
                conf = format_correction_confirmation(updated, family.baby_name, tz_name=tz_name)
                return True, f"{reply}\n\n{conf}"
    except Exception:
        log.exception("correction handling failed for family=%s — falling through", family_id)
    return False, reply


async def _extract_and_confirm(
    *, text: str, reply: str, family_id: str, family, member_id: str, tz_name, conn,
) -> str:
    """
    Second-pass structured extraction (Haiku) + verify-then-confirm footer. The
    agent never touches the DB; this is where free-form text becomes rows in
    `events`. A single message can describe several events, so we extract a LIST
    and write each. Returns the reply augmented with a deterministic 'Logged'
    confirmation built only from rows that actually persisted (so the line can
    never be a lie), or an honest miss. Extraction failures are non-fatal.
    """
    saved_events = []
    try:
        extracted = await extract_events(
            user_message=text, agent_reply=reply,
            baby_name=family.baby_name, tz_name=tz_name,
        )
        for ev in extracted:
            try:
                await save_event(
                    family_id=family_id, logged_by_member_id=member_id,
                    event_type=ev.event_type, event_timestamp=ev.event_timestamp,
                    parsed_data=ev.parsed_data, raw_transcript=text, conn=conn,
                )
                saved_events.append(ev)
            except Exception:
                log.exception(
                    "save_event failed for family=%s type=%s", family_id, ev.event_type
                )
        if saved_events:
            log.info(
                "events logged: family=%s count=%d types=%s",
                family_id, len(saved_events), [e.event_type for e in saved_events],
            )
    except Exception:
        log.exception(
            "event extraction failed for family=%s — caregiver reply unaffected", family_id
        )

    if saved_events:
        confirmation = format_logged_confirmation(saved_events, family.baby_name, tz_name=tz_name)
        return f"{reply}\n\n{confirmation}"
    if looks_like_event(text, reply) and "?" not in reply[-3:]:
        return (
            f"{reply}\n\n⚠️ I didn't catch specific enough details to "
            "log that — mind telling me again with the time?"
        )
    return reply


# ---------------------------------------------------------------------------
# Threshold evolution helpers (async)
# ---------------------------------------------------------------------------

async def _maybe_propose_threshold_updates(
    family_id: str,
    confirmed_text: str,
    conn,
) -> None:
    """
    After a memory is confirmed, check whether its text hints at a new
    detector threshold. For each qualifying hint (feed_gap, awake_window):
      - Compare to the current threshold_value in the detectors table.
      - If the difference exceeds the minimum delta, insert a pending proposal.
    Sprint 2 scope: feed_gap and awake_window only.
    """
    hints = _extract_threshold_hints(confirmed_text)
    if not hints:
        return

    for hint in hints:
        detector_id = hint["detector_id"]
        new_value = hint["new_value"]
        unit, min_delta = _THRESHOLD_DETECTORS[detector_id]

        # Fetch current threshold for this family
        row = await conn.fetchrow(
            """
            SELECT threshold_value, enabled
              FROM detectors
             WHERE detector_id = $1
               AND family_id   = $2
            """,
            detector_id,
            uuid.UUID(family_id),
        )
        if not row or not row["enabled"]:
            continue

        current_value = float(row["threshold_value"] or 0)
        if abs(new_value - current_value) < min_delta:
            log.debug(
                "threshold: delta too small for %s (%.1f vs %.1f) — skipping",
                detector_id, new_value, current_value,
            )
            continue

        # Check if a threshold proposal already exists for this detector
        existing = await conn.fetchval(
            """
            SELECT pending_id FROM pending_memories
             WHERE family_id   = $1
               AND detector_id = $2
               AND status      = 'pending'
            """,
            uuid.UUID(family_id),
            detector_id,
        )
        if existing:
            log.debug(
                "threshold: proposal already pending for %s — skipping", detector_id
            )
            continue

        proposed_text = _format_threshold_proposed_text(
            detector_id, current_value, new_value, unit
        )
        await conn.fetchval(
            """
            INSERT INTO pending_memories
                (family_id, proposed_by, detector_id, section, proposed_text,
                 expires_at)
            VALUES ($1, 'agent', $2, 'family_preferences', $3,
                    NOW() + INTERVAL '7 days')
            RETURNING pending_id
            """,
            uuid.UUID(family_id),
            detector_id,
            proposed_text,
        )
        log.info(
            "threshold: proposal created for %s — %.1f → %.1f %s (family=%s)",
            detector_id, current_value, new_value, unit, family_id,
        )


async def _execute_threshold_update(
    family_id: str,
    member_id: str,
    pending_id: str,
    detector_id: str,
    proposed_text: str,
    conn,
) -> bool:
    """
    Apply a confirmed threshold update to the detectors table.
    Extracts the new value from proposed_text (format: '... to Xh' or '... to Xmin').
    Returns True if the update was applied, False if the value couldn't be parsed.
    Writes audit_log with old and new values.
    """
    # Extract new numeric value from the proposed_text
    m = re.search(r"to\s+([\d.]+)\s*(?:h(?:ours?)?|min(?:utes?)?)", proposed_text, re.I)
    if not m:
        log.warning(
            "threshold: could not parse new value from: %r", proposed_text
        )
        return False

    new_value = float(m.group(1))

    # Adjust units: if "min" in the match, value is already minutes; if "h", it's hours
    match_str = proposed_text[m.start():m.end()].lower()
    if "min" in match_str and detector_id == "feed_gap":
        new_value = new_value / 60  # convert to hours for feed_gap

    # Fetch current value for audit log
    row = await conn.fetchrow(
        "SELECT threshold_value FROM detectors WHERE detector_id = $1 AND family_id = $2",
        detector_id,
        uuid.UUID(family_id),
    )
    old_value = float(row["threshold_value"]) if row and row["threshold_value"] else None

    now = datetime.now(timezone.utc)
    await conn.execute(
        """
        UPDATE detectors
           SET threshold_value = $1, updated_at = $2
         WHERE detector_id = $3
           AND family_id   = $4
        """,
        new_value,
        now,
        detector_id,
        uuid.UUID(family_id),
    )

    # Confirm the proposal
    await conn.execute(
        """
        UPDATE pending_memories
           SET status = 'confirmed', confirmed_by = $1, updated_at = $2
         WHERE pending_id = $3
        """,
        uuid.UUID(member_id),
        now,
        uuid.UUID(pending_id),
    )

    await conn.execute(
        """
        INSERT INTO audit_log
            (family_id, member_id, action, field_changed, old_value, new_value)
        VALUES ($1, $2, 'detector_threshold_updated', 'threshold_value', $3, $4)
        """,
        uuid.UUID(family_id),
        uuid.UUID(member_id),
        str(old_value) if old_value is not None else None,
        str(new_value),
    )

    log.info(
        "threshold: updated %s for family %s: %.2f → %.2f",
        detector_id, family_id, old_value or 0, new_value,
    )
    return True


# ---------------------------------------------------------------------------
# Memory archival helpers
# ---------------------------------------------------------------------------

async def _maybe_create_archive_proposal(
    family_id: str,
    conn,
) -> str | None:
    """
    If no archival proposal is already pending for this family, create one.
    Returns the new pending_id (str) or None if one already exists.

    The proposal uses detector_id='memory_archive' to distinguish it from
    ordinary learned-pattern proposals. Section is 'family_preferences' as a
    required placeholder — it is never used for an append operation.
    """
    existing = await conn.fetchval(
        """
        SELECT pending_id FROM pending_memories
         WHERE family_id   = $1
           AND detector_id = 'memory_archive'
           AND status      = 'pending'
        """,
        uuid.UUID(family_id),
    )
    if existing:
        return None  # already waiting for a decision

    # Build a short preview of the oldest entries
    mem = await conn.fetchrow(
        "SELECT content FROM family_memory WHERE family_id = $1",
        uuid.UUID(family_id),
    )
    entries = _parse_memory_entries(mem["content"] if mem else "")
    preview_items = "; ".join(t for _, t in entries[:_ARCHIVE_BATCH])
    proposed_text = (
        f"Archive {_ARCHIVE_BATCH} oldest entries: {preview_items[:200]}"
    )

    pending_id = await conn.fetchval(
        """
        INSERT INTO pending_memories
            (family_id, proposed_by, detector_id, section, proposed_text,
             expires_at)
        VALUES ($1, 'agent', 'memory_archive', 'family_preferences', $2,
                NOW() + INTERVAL '7 days')
        RETURNING pending_id
        """,
        uuid.UUID(family_id),
        proposed_text,
    )
    log.info(
        "Archive proposal created: pending=%s family=%s", pending_id, family_id
    )
    return str(pending_id)


async def _execute_archive(
    family_id: str,
    member_id: str,
    pending_id: str,
    conn,
) -> int:
    """
    Move the oldest _ARCHIVE_BATCH entries from family_memory.content to
    family_memory_archive. Marks the proposal confirmed. Returns entry count.
    """
    mem = await conn.fetchrow(
        "SELECT content, entry_count FROM family_memory WHERE family_id = $1",
        uuid.UUID(family_id),
    )
    if not mem:
        return 0

    entries = _parse_memory_entries(mem["content"])
    to_archive = entries[:_ARCHIVE_BATCH]
    if not to_archive:
        return 0

    now = datetime.now(timezone.utc)

    for section_key, text in to_archive:
        await conn.execute(
            """
            INSERT INTO family_memory_archive
                (family_id, archived_section, archived_text, archived_at)
            VALUES ($1, $2, $3, $4)
            """,
            uuid.UUID(family_id),
            section_key,
            text,
            now,
        )

    new_content = _rebuild_without_entries(mem["content"], to_archive)
    new_count = max(0, (mem["entry_count"] or 0) - len(to_archive))

    await conn.execute(
        """
        UPDATE family_memory
           SET content = $1, entry_count = $2, updated_at = $3
         WHERE family_id = $4
        """,
        new_content,
        new_count,
        now,
        uuid.UUID(family_id),
    )

    # Confirm the pending proposal
    await conn.execute(
        """
        UPDATE pending_memories
           SET status = 'confirmed', confirmed_by = $1, updated_at = $2
         WHERE pending_id = $3
        """,
        uuid.UUID(member_id),
        now,
        uuid.UUID(pending_id),
    )

    await conn.execute(
        """
        INSERT INTO audit_log (family_id, member_id, action, new_value)
        VALUES ($1, $2, 'memory_archived', $3)
        """,
        uuid.UUID(family_id),
        uuid.UUID(member_id),
        f"{len(to_archive)} entries",
    )

    log.info(
        "Archived %d memory entries for family %s", len(to_archive), family_id
    )
    return len(to_archive)


# ---------------------------------------------------------------------------
# Invitation flow — /start [<code>] handler (Sprint 3 Theme 1)
# ---------------------------------------------------------------------------

async def _handle_start_command(chat_id: str, code: str) -> None:
    """
    Handle /start [<code>] from a Telegram client. Five cases:

      1. Bare /start, unknown chat_id        → guide them to ask for an invite
      2. Bare /start, already-provisioned     → friendly "you're already set up"
      3. /start <code>, already-provisioned   → friendly "no need to use that link"
      4. /start <code>, valid invite          → claim + welcome
      5. /start <code>, expired/claimed/unknown → friendly rejection + audit if possible

    Runs before resolve_family() in the webhook, so the inviter's chat_id
    being unknown is expected, not an error.
    """
    try:
        async for conn in get_conn():
            # Case 1 + 2: bare /start
            if not code:
                async with conn.transaction():
                    already = await is_chat_id_provisioned(chat_id, conn)
                if already:
                    await send_telegram_message(
                        chat_id,
                        "You're already set up — just talk to me anytime. "
                        "Try /memory to see what I've learned, or /summary for today's overview.",
                    )
                else:
                    await send_telegram_message(
                        chat_id,
                        "Hi! I'm moon_baby. You'll need an invite code to get started — "
                        "ask the person who invited you to send the link they generated for you.",
                    )
                return

            # Case 3: code provided, but chat_id is already in a family
            async with conn.transaction():
                already = await is_chat_id_provisioned(chat_id, conn)
            if already:
                await send_telegram_message(
                    chat_id,
                    "You're already set up — start logging anytime. "
                    "(No need to use that invite link.)",
                )
                return

            # Look up the invitation (pre-RLS, SECURITY DEFINER)
            async with conn.transaction():
                invitation = await lookup_invitation(code, conn)

            # Case 5a: unknown code — no family_id to audit against
            if not invitation:
                log.info(
                    "Invitation lookup failed: chat_id=%s code=%s (unknown)",
                    chat_id,
                    code,
                )
                await send_telegram_message(
                    chat_id,
                    "I don't recognise that invite code. Double-check what was sent to you, "
                    "or ask for a fresh link.",
                )
                return

            # Case 5b: already-claimed
            if invitation["claimed_at"] is not None:
                await _audit_failed_claim(invitation, chat_id, "already_claimed")
                await send_telegram_message(
                    chat_id,
                    "That invite was already used. If that wasn't you, ask the sender for a new link.",
                )
                return

            # Case 5c: expired
            now = datetime.now(timezone.utc)
            expires_at = invitation["expires_at"]
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at < now:
                await _audit_failed_claim(invitation, chat_id, "expired")
                await send_telegram_message(
                    chat_id,
                    "That invite has expired. Ask for a fresh link — they're good for 7 days.",
                )
                return

            # Case 4: valid — claim under RLS, render welcome
            async with conn.transaction():
                await set_rls_context(conn, str(invitation["family_id"]))
                member_id = await claim_invitation_and_provision_member(
                    invitation, chat_id, conn,
                )
                family_row = await _load_family_row(
                    str(invitation["family_id"]), conn
                )

            welcome = render_welcome(
                family_row["agent_name"], family_row["baby_name"]
            )
            await send_telegram_message(chat_id, welcome)
            log.info(
                "Invitation claimed: code=%s chat_id=%s member=%s family=%s",
                code,
                chat_id,
                member_id,
                invitation["family_id"],
            )
    except Exception:
        log.exception(
            "Error handling /start command (chat_id=%s, code=%s)", chat_id, code
        )
        await send_telegram_message(
            chat_id,
            "Something went wrong on my end. Try the link again in a moment.",
        )


async def _audit_failed_claim(invitation: dict, chat_id: str, reason: str) -> None:
    """Best-effort audit_log write for a failed claim attempt."""
    try:
        async for conn in get_conn():
            async with conn.transaction():
                await set_rls_context(conn, str(invitation["family_id"]))
                await record_invitation_claim_failure(
                    invitation, chat_id, reason, conn
                )
    except Exception:
        log.warning(
            "Failed to audit invitation claim failure: code=%s reason=%s",
            invitation.get("invite_code"),
            reason,
        )


# ---------------------------------------------------------------------------
# Callback handlers (Save / Edit / Skip inline buttons)
# ---------------------------------------------------------------------------

async def _handle_callback(cq: dict) -> None:
    callback_query_id = cq["id"]
    chat_id = str(cq["message"]["chat"]["id"])
    data: str = cq.get("data", "")

    if data.startswith("save:"):
        await _confirm_memory(data.split(":", 1)[1], chat_id, callback_query_id)
    elif data.startswith("edit:"):
        await _start_edit(data.split(":", 1)[1], chat_id, callback_query_id)
    elif data.startswith("skip:"):
        await _reject_memory(data.split(":", 1)[1], chat_id, callback_query_id)
    elif data == "log_feed":
        # Legacy Sprint 1 button — keep working
        await answer_callback_query(callback_query_id)
        await send_telegram_message(chat_id, "Go ahead — tell me about the feed.")
    else:
        await answer_callback_query(callback_query_id)


async def _confirm_memory(
    pending_id: str, chat_id: str, callback_query_id: str
) -> None:
    """
    Save: append proposed_text to family_memory, mark proposal confirmed.
    If detector_id == 'memory_archive', route to _execute_archive instead.
    After a normal confirm, check whether entry_count >= _ARCHIVE_THRESHOLD
    and create an archival proposal if so.
    Audit: memory_confirmed | memory_archived.
    """
    is_archive = False
    archive_count = 0
    archive_pending_id: str | None = None

    try:
        async for conn in get_conn():
            async with conn.transaction():
                family_id, member_id = await resolve_family(chat_id, conn)
                await set_rls_context(conn, family_id)

                proposal = await conn.fetchrow(
                    """
                    SELECT section, proposed_text, status, detector_id
                      FROM pending_memories
                     WHERE pending_id = $1
                    """,
                    uuid.UUID(pending_id),
                )
                if not proposal or proposal["status"] != "pending":
                    await answer_callback_query(
                        callback_query_id, "This proposal is no longer active."
                    )
                    return

                # ── Archive branch ──────────────────────────────────────────
                if proposal["detector_id"] == "memory_archive":
                    is_archive = True
                    archive_count = await _execute_archive(
                        family_id, member_id, pending_id, conn
                    )

                # ── Threshold update branch ──────────────────────────────────
                elif proposal["detector_id"] in _THRESHOLD_DETECTORS:
                    await _execute_threshold_update(
                        family_id,
                        member_id,
                        pending_id,
                        proposal["detector_id"],
                        proposal["proposed_text"],
                        conn,
                    )
                    # Reply is handled below (same "Saved!" toast)

                # ── Normal memory confirm ────────────────────────────────────
                else:
                    mem = await conn.fetchrow(
                        "SELECT content, entry_count FROM family_memory WHERE family_id = $1",
                        uuid.UUID(family_id),
                    )
                    current_content = mem["content"] if mem else ""
                    current_count = mem["entry_count"] if mem else 0
                    new_content = _append_to_memory_content(
                        current_content, proposal["section"], proposal["proposed_text"]
                    )
                    new_count = current_count + 1
                    await conn.execute(
                        """
                        UPDATE family_memory
                           SET content = $1, entry_count = $2, updated_at = $3
                         WHERE family_id = $4
                        """,
                        new_content,
                        new_count,
                        datetime.now(timezone.utc),
                        uuid.UUID(family_id),
                    )

                    # Confirm the proposal
                    await conn.execute(
                        """
                        UPDATE pending_memories
                           SET status = 'confirmed', confirmed_by = $1, updated_at = $2
                         WHERE pending_id = $3
                        """,
                        uuid.UUID(member_id),
                        datetime.now(timezone.utc),
                        uuid.UUID(pending_id),
                    )

                    # Clear edit state if this member was mid-edit on this proposal
                    await _clear_edit_state_tx(member_id, conn)

                    await conn.execute(
                        """
                        INSERT INTO audit_log
                            (family_id, member_id, action, field_changed, new_value)
                        VALUES ($1, $2, 'memory_confirmed', 'pending_id', $3)
                        """,
                        uuid.UUID(family_id),
                        uuid.UUID(member_id),
                        pending_id,
                    )
                    log.info(
                        "Memory confirmed: pending=%s family=%s", pending_id, family_id
                    )

                    # Check whether the confirmed text hints at a new threshold
                    await _maybe_propose_threshold_updates(
                        family_id, proposal["proposed_text"], conn
                    )

                    # Threshold check — propose archival inside the same tx
                    if new_count >= _ARCHIVE_THRESHOLD:
                        archive_pending_id = await _maybe_create_archive_proposal(
                            family_id, conn
                        )

        await answer_callback_query(callback_query_id, "Saved!")

        if is_archive:
            await send_telegram_message(
                chat_id,
                f"Done — archived *{archive_count}* older entries. "
                "Luna will keep learning from your most recent patterns. 💛",
            )
        else:
            await send_telegram_message(chat_id, "Got it — I'll remember that. 💛")
            if archive_pending_id:
                await send_telegram_message_with_buttons(
                    chat_id,
                    "🗂 *Memory is getting full* — *50+ entries* stored.\n\n"
                    "Archive the 10 oldest? They'll be safely stored but won't "
                    "influence summaries or detector context going forward.",
                    _archive_keyboard(archive_pending_id),
                )

    except Exception:
        log.exception("Error confirming memory %s", pending_id)
        await answer_callback_query(callback_query_id, "Something went wrong.")


async def _start_edit(
    pending_id: str, chat_id: str, callback_query_id: str
) -> None:
    """
    Edit: set pending_edit_id on the member, send the current draft text.
    Audit: memory_edit_started.
    The parent's next message within _EDIT_TIMEOUT_SECONDS becomes the new
    proposed_text (handled in telegram_webhook above).
    """
    draft_text = ""
    try:
        async for conn in get_conn():
            async with conn.transaction():
                family_id, member_id = await resolve_family(chat_id, conn)
                await set_rls_context(conn, family_id)

                proposal = await conn.fetchrow(
                    "SELECT proposed_text, status FROM pending_memories WHERE pending_id = $1",
                    uuid.UUID(pending_id),
                )
                if not proposal or proposal["status"] != "pending":
                    await answer_callback_query(
                        callback_query_id, "This proposal is no longer active."
                    )
                    return

                draft_text = proposal["proposed_text"]
                now = datetime.now(timezone.utc)

                # Arm the edit state machine
                await conn.execute(
                    """
                    UPDATE members
                       SET pending_edit_id = $1, pending_edit_started_at = $2
                     WHERE member_id = $3
                    """,
                    uuid.UUID(pending_id),
                    now,
                    uuid.UUID(member_id),
                )
                await conn.execute(
                    """
                    INSERT INTO audit_log
                        (family_id, member_id, action, field_changed, new_value)
                    VALUES ($1, $2, 'memory_edit_started', 'pending_id', $3)
                    """,
                    uuid.UUID(family_id),
                    uuid.UUID(member_id),
                    pending_id,
                )
                log.info(
                    "Edit started: pending=%s member=%s", pending_id, member_id
                )

        await answer_callback_query(callback_query_id)
        await send_telegram_message(
            chat_id,
            f"Here's my draft — reply with your edits:\n\n{draft_text}",
        )

    except Exception:
        log.exception("Error starting edit for pending %s", pending_id)
        await answer_callback_query(callback_query_id, "Something went wrong.")


async def _reject_memory(
    pending_id: str, chat_id: str, callback_query_id: str
) -> None:
    """
    Skip: mark the proposal rejected.
    Audit: memory_rejected.
    """
    try:
        async for conn in get_conn():
            async with conn.transaction():
                family_id, member_id = await resolve_family(chat_id, conn)
                await set_rls_context(conn, family_id)

                await conn.execute(
                    """
                    UPDATE pending_memories
                       SET status = 'rejected', updated_at = $1
                     WHERE pending_id = $2 AND status = 'pending'
                    """,
                    datetime.now(timezone.utc),
                    uuid.UUID(pending_id),
                )
                await conn.execute(
                    """
                    INSERT INTO audit_log
                        (family_id, member_id, action, field_changed, new_value)
                    VALUES ($1, $2, 'memory_rejected', 'pending_id', $3)
                    """,
                    uuid.UUID(family_id),
                    uuid.UUID(member_id),
                    pending_id,
                )
                log.info(
                    "Memory rejected: pending=%s family=%s", pending_id, family_id
                )

        await answer_callback_query(callback_query_id, "Got it, noted.")

    except Exception:
        log.warning("Error rejecting memory %s", pending_id)
        await answer_callback_query(callback_query_id)


# ---------------------------------------------------------------------------
# POST /callback — separate endpoint (only used if Telegram is configured
# to post callbacks to a different URL than /webhook)
# ---------------------------------------------------------------------------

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
