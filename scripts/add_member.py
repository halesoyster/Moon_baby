#!/usr/bin/env python3
"""
moon_baby — Add Member Script

Adds a new caregiver (member) to an EXISTING family. Distinct from
`provision_user.py`, which creates a fresh family.

Usage:
    python scripts/add_member.py
    python scripts/add_member.py --family-id <uuid>

Run as the founder during Friends & Family Alpha. Pre-Beta workflow:
the new caregiver `/start`s the moon_baby Telegram bot first; the founder
captures their `chat_id` from the webhook logs (or asks the caregiver
directly), then runs this script.

Sprint 3 will replace this with `scripts/invite_member.py` (one-shot
deep-link invitation) — but Phase B of the Fiona Switchover Gate needs
to happen before that lands, so this script exists to unblock it.
"""

import argparse
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from typing import Optional

import asyncpg
from dotenv import load_dotenv

load_dotenv()


SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")

VALID_ROLES = {
    "1": "parent",
    "2": "nanny",
    "3": "grandparent",
    "4": "other",
}

# Hide families seeded by tests/test_rls.py and tests/integration/conftest.py
# from the interactive chooser. tests/conftest.py sweeps these on session
# start + finish, but this filter is defense-in-depth in case a sweep is
# skipped or a script run lands between seed and teardown. Explicit
# --family-id lookups bypass the filter so dev access to a test family
# remains possible.
_TEST_BABY_NAME_RE = re.compile(r"^(IntTestBaby|TestBaby-[0-9a-f]{6})$")

WELCOME_MESSAGE_TEMPLATE = (
    "👋 Welcome to moon_baby!\n\n"
    "I'm {agent_name}, your baby care assistant. "
    "You can tell me about {baby_name}'s feeds, sleep, and diapers anytime — "
    "just speak naturally.\n\n"
    "Try something like:\n"
    "• \"She just finished nursing on the left side, about 15 minutes\"\n"
    "• \"He's been asleep since 2pm\"\n"
    "• \"Wet diaper, nothing unusual\"\n\n"
    "I'll handle the rest. Type /summary anytime for today's overview. 🌙"
)


def prompt(label: str, default: Optional[str] = None, required: bool = True) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        val = input(f"  {label}{suffix}: ").strip()
        if val:
            return val
        if default is not None:
            return default
        if not required:
            return ""
        print(f"    ⚠️  {label} is required.")


def prompt_choice(label: str, options: dict, default: str = "1") -> str:
    for key, val in options.items():
        marker = " (default)" if key == default else ""
        print(f"    {key}. {val}{marker}")
    choice = prompt(label, default)
    return options.get(choice, options[default])


async def list_families(conn) -> list[dict]:
    rows = await conn.fetch(
        """
        SELECT family_id, baby_name, agent_name
        FROM families
        ORDER BY created_at
        """
    )
    return [dict(r) for r in rows]


async def pick_family(conn, family_id_arg: Optional[str]) -> dict:
    families = await list_families(conn)
    if not families:
        print("\n  ❌  No families found. Run scripts/provision_user.py first.\n")
        sys.exit(1)

    if family_id_arg:
        # Explicit --family-id bypasses the test-family filter so a dev can
        # still target a test family on purpose.
        for f in families:
            if str(f["family_id"]) == family_id_arg:
                return f
        print(f"\n  ❌  family_id {family_id_arg} not found.\n")
        sys.exit(1)

    chooser = [f for f in families if not _TEST_BABY_NAME_RE.match(f["baby_name"])]
    if not chooser:
        print(
            "\n  ❌  No non-test families found. Run scripts/provision_user.py first, "
            "or pass --family-id to target a test family explicitly.\n"
        )
        sys.exit(1)

    if len(chooser) == 1:
        f = chooser[0]
        print(f"\n  Using only family: {f['baby_name']}  ({f['family_id']})")
        return f

    print("\n👨‍👩‍👧  Families:")
    for i, f in enumerate(chooser, start=1):
        print(f"    {i}. {f['baby_name']}  (agent: {f['agent_name']})  {f['family_id']}")
    raw = prompt("Choose family number", "1")
    try:
        idx = int(raw) - 1
        return chooser[idx]
    except (ValueError, IndexError):
        print("\n  ❌  Invalid selection.\n")
        sys.exit(1)


async def chat_id_in_use(conn, chat_id: str) -> Optional[dict]:
    row = await conn.fetchrow(
        """
        SELECT m.member_id, m.name, f.baby_name
        FROM members m
        JOIN families f ON f.family_id = m.family_id
        WHERE m.chat_id = $1
        """,
        chat_id,
    )
    return dict(row) if row else None


def collect_member_info() -> dict:
    print("\n👤  New Caregiver")
    name    = prompt("Name")
    chat_id = prompt("Telegram chat_id (have them /start the bot first)")
    email   = prompt("Email (optional, for newsletter delivery)", default="", required=False)
    print("  Role:")
    role    = prompt_choice("Choose role", VALID_ROLES, "1")
    return {
        "name":    name,
        "chat_id": chat_id,
        "email":   email.lower() if email else None,
        "role":    role,
    }


async def insert_member(conn, family_id: uuid.UUID, member: dict) -> uuid.UUID:
    member_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    async with conn.transaction():
        await conn.execute(
            """
            INSERT INTO members (member_id, family_id, chat_id, name, email, role, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            member_id,
            family_id,
            member["chat_id"],
            member["name"],
            member["email"],
            member["role"],
            now,
        )

        await conn.execute(
            """
            INSERT INTO audit_log (log_id, family_id, action, new_value, created_at)
            VALUES ($1, $2, 'add_member', $3, $4)
            """,
            uuid.uuid4(),
            family_id,
            f"{member['name']} ({member['role']})",
            now,
        )

    return member_id


def print_summary(family: dict, member: dict) -> None:
    print("\n" + "─" * 50)
    print("📋  Review before adding:\n")
    print(f"  Family:  {family['baby_name']}")
    print(f"  Name:    {member['name']}")
    print(f"  Role:    {member['role']}")
    print(f"  chat_id: {member['chat_id']}")
    print(f"  Email:   {member['email'] or '(none)'}")


def print_welcome(family: dict, member_id: uuid.UUID, member: dict) -> None:
    print(f"\n✅  Added successfully!")
    print(f"   member_id:  {member_id}")
    print(f"   family_id:  {family['family_id']}")
    print(f"\n💬  Welcome message to send to {member['name']}:")
    print("─" * 50)
    print(WELCOME_MESSAGE_TEMPLATE.format(
        agent_name=family["agent_name"],
        baby_name=family["baby_name"],
    ))
    print("─" * 50)
    print("\n📋  Next steps:")
    print("   1. Send the welcome message above on Telegram")
    print(f"   2. Verify the bot responds to {member['name']}'s first message")
    print("   3. Update onboarding/user-tracker.csv")


async def _run(family_id_arg: Optional[str]) -> None:
    if not SUPABASE_DB_URL:
        print("\n  ❌  SUPABASE_DB_URL is not set. Source scripts/load_env.sh first.\n")
        sys.exit(1)

    print("\n🌙  moon_baby — Add Caregiver")
    print("─" * 50)

    conn = await asyncpg.connect(SUPABASE_DB_URL)
    try:
        family = await pick_family(conn, family_id_arg)
        member = collect_member_info()

        existing = await chat_id_in_use(conn, member["chat_id"])
        if existing:
            print(
                f"\n  ❌  chat_id {member['chat_id']} is already a member "
                f"({existing['name']} → {existing['baby_name']}).\n"
                f"      Re-using a chat_id across families is not supported.\n"
            )
            sys.exit(1)

        print_summary(family, member)

        confirm = prompt("\nProceed?", "y").lower()
        if confirm not in ("y", "yes"):
            print("\n  Aborted — no changes made.\n")
            sys.exit(0)

        member_id = await insert_member(conn, family["family_id"], member)
        print_welcome(family, member_id, member)
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Add a caregiver to an existing family.")
    parser.add_argument("--family-id", help="Skip the family chooser; pass family_id explicitly.")
    args = parser.parse_args()

    import asyncio
    asyncio.run(_run(args.family_id))


if __name__ == "__main__":
    main()
