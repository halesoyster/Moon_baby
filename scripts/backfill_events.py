#!/usr/bin/env python3
"""
moon_baby — Events Backfill Script

Re-derives structured `events` rows from historical `conversations` by replaying
each caregiver turn through the same Haiku extractor the live webhook uses.

Why this exists: the conversational record (`conversations`) is always written,
but a turn only becomes an `events` row if the second-pass extractor succeeds.
When the extractor is improved (e.g. the multi-event array fix), past turns that
silently failed can be recovered by re-running this over history. It is also the
recovery path after any incident where writes were dropped.

The script is idempotent: it skips any (event_type, event_timestamp) already
present for the family, so re-running never double-writes.

Usage:
    python scripts/backfill_events.py [--dry-run] [--hours N] [--family <uuid>]

    --dry-run     Extract and report, but write nothing.
    --hours N     Only replay conversations from the last N hours (default: all).
    --family ID   Restrict to a single family_id (default: all families).

Environment variables (copy .env.example → .env and fill in):
    SUPABASE_DB_URL, CLAUDE_API_KEY

Founder-operated, like the other scripts in this directory. Contains no PII:
family/baby identifiers are read from the database at runtime, never hardcoded.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import ssl
import sys
from datetime import timezone

import asyncpg
from dotenv import load_dotenv

# Allow running as `python scripts/backfill_events.py` from the repo root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.event_extractor import extract_events  # noqa: E402
from api.middleware import set_rls_context  # noqa: E402

load_dotenv()

SUPABASE_DB_URL = os.environ["SUPABASE_DB_URL"]


def _pair_turns(rows: list) -> list[tuple]:
    """Pair each user turn with the assistant turn that immediately follows it."""
    pairs = []
    i = 0
    while i < len(rows):
        if (
            rows[i]["role"] == "user"
            and i + 1 < len(rows)
            and rows[i + 1]["role"] == "assistant"
        ):
            pairs.append((rows[i], rows[i + 1]))
            i += 2
        else:
            i += 1
    return pairs


async def _backfill_family(conn, family_id, baby_name, hours, dry_run) -> dict:
    await set_rls_context(conn, str(family_id))

    existing = await conn.fetch(
        "SELECT event_type, event_timestamp FROM events WHERE family_id = $1",
        family_id,
    )
    seen = {(r["event_type"], r["event_timestamp"]) for r in existing}

    if hours:
        convos = await conn.fetch(
            """
            SELECT member_id, role, content, created_at FROM conversations
             WHERE family_id = $1 AND created_at > now() - make_interval(hours => $2)
             ORDER BY created_at ASC
            """,
            family_id,
            hours,
        )
    else:
        convos = await conn.fetch(
            """
            SELECT member_id, role, content, created_at FROM conversations
             WHERE family_id = $1 ORDER BY created_at ASC
            """,
            family_id,
        )

    pairs = _pair_turns(convos)
    inserted = 0
    multi = 0

    for user_turn, assistant_turn in pairs:
        now = user_turn["created_at"]
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        events = await extract_events(
            user_message=user_turn["content"],
            agent_reply=assistant_turn["content"],
            baby_name=baby_name,
            now=now,
        )
        if len(events) > 1:
            multi += 1

        for ev in events:
            key = (ev.event_type, ev.event_timestamp)
            if key in seen:
                continue
            seen.add(key)
            inserted += 1
            if dry_run:
                continue
            await conn.execute(
                """
                INSERT INTO events
                    (family_id, logged_by_member_id, event_type,
                     event_timestamp, raw_transcript, parsed_data)
                VALUES ($1, $2, $3, $4, $5, $6::jsonb)
                """,
                family_id,
                user_turn["member_id"],
                ev.event_type,
                ev.event_timestamp,
                user_turn["content"],
                json.dumps(ev.parsed_data),
            )

    return {"pairs": len(pairs), "inserted": inserted, "multi": multi}


async def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill events from conversations.")
    parser.add_argument("--dry-run", action="store_true", help="extract but write nothing")
    parser.add_argument("--hours", type=int, default=0, help="only the last N hours (0=all)")
    parser.add_argument("--family", type=str, default=None, help="restrict to one family_id")
    args = parser.parse_args()

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    conn = await asyncpg.connect(SUPABASE_DB_URL, ssl=ctx)

    try:
        if args.family:
            fams = await conn.fetch(
                "SELECT family_id, baby_name FROM families WHERE family_id = $1",
                args.family,
            )
        else:
            fams = await conn.fetch("SELECT family_id, baby_name FROM families")

        mode = "DRY RUN — no writes" if args.dry_run else "WRITING"
        window = f"last {args.hours}h" if args.hours else "all history"
        print(f"Backfill ({mode}, {window}) across {len(fams)} family(ies)\n")

        grand = 0
        for fam in fams:
            res = await _backfill_family(
                conn, fam["family_id"], fam["baby_name"], args.hours, args.dry_run
            )
            grand += res["inserted"]
            print(
                f"  family {str(fam['family_id'])[:8]}…  "
                f"pairs={res['pairs']:4d}  multi-event={res['multi']:3d}  "
                f"{'would insert' if args.dry_run else 'inserted'}={res['inserted']}"
            )
        print(f"\nTotal {'(dry-run) ' if args.dry_run else ''}events: {grand}")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
