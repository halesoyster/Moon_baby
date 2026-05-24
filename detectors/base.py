"""
moon_baby — Detector abstract base class

Every detector subclasses Detector and implements:
  - detector_id: str  — matches the row in the detectors table
  - should_fire(family_id, conn, config) → (bool, context_dict | None)
  - compose_message(family_row, context_dict) → str

The base class run() handles the outer skeleton shared by every detector:
load config, quiet-hours enforcement (in the family's IANA timezone), dedup
against existing pending rows, DB writes, Telegram dispatch, and audit log.

Scheduled detector jobs run as the postgres admin role (BYPASSRLS) — they
scan all families. set_rls_context() is NOT called here; that belongs only
in the webhook/agent request path.
"""

from __future__ import annotations

import logging
import os
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import asyncpg
import httpx
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("moon_baby.detectors")

_TELEGRAM_API = (
    f"https://api.telegram.org/bot{os.environ.get('TELEGRAM_BOT_TOKEN', '')}"
)


class Detector(ABC):
    detector_id: str       # must match the row in the detectors table
    section: str = "baby_patterns"  # pending_memories.section; override if needed

    @abstractmethod
    async def should_fire(
        self,
        family_id: str,
        conn: asyncpg.Connection,
        config: asyncpg.Record,
        family: asyncpg.Record,
    ) -> tuple[bool, dict | None]:
        """
        Decide whether this detector should fire for the given family.

        config: row from detectors table (threshold_value, quiet_start,
                quiet_end, last_fired_at, enabled).
        family: row from families table (baby_name, baby_dob, feeding_mode,
                timezone, ...).

        Return (True, context_dict) to fire; context is passed to
        compose_message. Return (False, None) to skip silently.
        """

    @abstractmethod
    def compose_message(self, family: asyncpg.Record, context: dict) -> str:
        """
        Build the Telegram message text from family data and fire context.
        Plain text / Telegram Markdown only — no JSON, no technical copy.
        """

    async def run(self, family_id: str, conn: asyncpg.Connection) -> None:
        """
        Outer skeleton. Call this from the scheduler for each family.

          1. Load detector config row; bail if disabled.
          2. Load family row (timezone, baby metadata).
          3. Check quiet hours in the family's local IANA timezone.
          4. Skip if a non-expired pending proposal already exists.
          5. Call should_fire; bail if False.
          6. Insert pending_memories row.
          7. Send Telegram proposal (Save / Edit / Skip) to all active members.
          8. Update detectors.last_fired_at.
          9. Write audit_log entry (action='detector_fired').
        """
        now = datetime.now(timezone.utc)

        # 1. Detector config
        config = await conn.fetchrow(
            """
            SELECT threshold_value, quiet_start, quiet_end, enabled, last_fired_at
              FROM detectors
             WHERE detector_id = $1 AND family_id = $2
            """,
            self.detector_id,
            uuid.UUID(family_id),
        )
        if config is None or not config["enabled"]:
            return

        # 2. Family metadata (timezone is required for quiet-hours enforcement)
        family = await conn.fetchrow(
            """
            SELECT family_id, baby_name, baby_dob, feeding_mode, timezone
              FROM families
             WHERE family_id = $1
            """,
            uuid.UUID(family_id),
        )
        if family is None:
            return

        # 3. Quiet hours in family's local timezone
        tz = ZoneInfo(family["timezone"] or "UTC")
        local_time = now.astimezone(tz).time()
        if _is_quiet(local_time, config["quiet_start"], config["quiet_end"]):
            log.debug(
                "%s: quiet hours (%s) — skipping family %s",
                self.detector_id,
                family["timezone"],
                family_id,
            )
            return

        # 4. Dedup — one open proposal per detector+family at a time
        existing = await conn.fetchrow(
            """
            SELECT pending_id FROM pending_memories
             WHERE family_id   = $1
               AND detector_id = $2
               AND status      = 'pending'
               AND expires_at  > $3
            """,
            uuid.UUID(family_id),
            self.detector_id,
            now,
        )
        if existing:
            log.debug(
                "%s: open pending row exists for family %s — skipping",
                self.detector_id,
                family_id,
            )
            return

        # 5. Subclass decision
        should, context = await self.should_fire(family_id, conn, config, family)
        if not should or context is None:
            return

        # 6. Insert pending_memories row
        pending_id = uuid.uuid4()
        proposed_text = self.compose_message(family, context)
        await conn.execute(
            """
            INSERT INTO pending_memories
                (pending_id, family_id, proposed_by, detector_id,
                 section, proposed_text, status)
            VALUES ($1, $2, 'agent', $3, $4, $5, 'pending')
            """,
            pending_id,
            uuid.UUID(family_id),
            self.detector_id,
            self.section,
            proposed_text,
        )

        # 7. Telegram: proposal with Save / Edit / Skip
        members = await conn.fetch(
            "SELECT chat_id FROM members WHERE family_id = $1 AND active = TRUE",
            uuid.UUID(family_id),
        )
        for m in members:
            await _send_proposal(m["chat_id"], proposed_text, str(pending_id))

        # 8. Update last_fired_at
        await conn.execute(
            """
            UPDATE detectors
               SET last_fired_at = $1, updated_at = $1
             WHERE detector_id = $2 AND family_id = $3
            """,
            now,
            self.detector_id,
            uuid.UUID(family_id),
        )

        # 9. Audit log
        await conn.execute(
            """
            INSERT INTO audit_log (family_id, action, field_changed, new_value)
            VALUES ($1, 'detector_fired', 'detector_id', $2)
            """,
            uuid.UUID(family_id),
            self.detector_id,
        )

        log.info("%s: fired for family %s", self.detector_id, family_id)


async def _send_proposal(chat_id: str, text: str, pending_id: str) -> None:
    """Send a memory proposal with Save / Edit / Skip inline keyboard."""
    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Save",  "callback_data": f"save:{pending_id}"},
            {"text": "✏️ Edit", "callback_data": f"edit:{pending_id}"},
            {"text": "⏭ Skip", "callback_data": f"skip:{pending_id}"},
        ]]
    }
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{_TELEGRAM_API}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "Markdown",
                "reply_markup": keyboard,
            },
        )
        if r.status_code != 200:
            log.warning(
                "Telegram send failed for chat_id %s: %s", chat_id, r.text
            )


def _is_quiet(now_time, quiet_start, quiet_end) -> bool:
    """True if now_time falls inside the configured quiet window."""
    if quiet_start is None or quiet_end is None:
        return False
    if quiet_start <= quiet_end:
        return quiet_start <= now_time < quiet_end
    # Wraps midnight (e.g. 22:00–06:00)
    return now_time >= quiet_start or now_time < quiet_end
