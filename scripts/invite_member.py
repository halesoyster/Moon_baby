#!/usr/bin/env python3
"""
moon_baby — Invite Member Script

Founder-run CLI that creates an invitation row and prints a Telegram
deep link the invitee can tap to redeem.

Usage:
    python scripts/invite_member.py
    python scripts/invite_member.py --family-id <uuid> --name "Friend" --role parent
    python scripts/invite_member.py --family-id <uuid> --name "Friend" --expires-days 14

Replaces the pre-Sprint 3 "ask the caregiver to /start the bot first so I
can grab their chat_id" workflow. After this script runs, the founder
sends the printed deep link to the invitee; the bot handles the rest
via the /start <code> handler in api/main.py.

Environment variables (from scripts/load_env.sh):
    SUPABASE_DB_URL          — required
    TELEGRAM_BOT_USERNAME    — preferred; e.g. "moon_baby_bot"
    TELEGRAM_BOT_TOKEN       — fallback (used to fetch the username via getMe)
"""

import argparse
import os
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import asyncpg
import httpx
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

load_dotenv()


SUPABASE_DB_URL       = os.environ.get("SUPABASE_DB_URL", "")
TELEGRAM_BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "").lstrip("@")
TELEGRAM_BOT_TOKEN    = os.environ.get("TELEGRAM_BOT_TOKEN", "")

# Readable alphabet — no 0/O, 1/I/l, 5/S confusion. 32 characters.
INVITE_ALPHABET = "ABCDEFGHJKMNPQRTUVWXY2346789"
INVITE_PREFIX   = "BABY"
INVITE_BODY_LEN = 4      # → "BABY-AB23" style; ~20 bits + the prefix
DEFAULT_EXPIRES_DAYS = 7

VALID_ROLES = {"parent", "nanny", "grandparent", "other"}


def generate_invite_code() -> str:
    body = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_BODY_LEN))
    return f"{INVITE_PREFIX}-{body}"


async def resolve_bot_username() -> str:
    if TELEGRAM_BOT_USERNAME:
        return TELEGRAM_BOT_USERNAME
    if not TELEGRAM_BOT_TOKEN:
        print(
            "\n  ❌  Neither TELEGRAM_BOT_USERNAME nor TELEGRAM_BOT_TOKEN is set.\n"
            "      Source scripts/load_env.sh, or pass --bot-username explicitly.\n"
        )
        sys.exit(1)
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getMe")
        resp.raise_for_status()
        data = resp.json()
    if not data.get("ok"):
        print(f"\n  ❌  Telegram getMe failed: {data}\n")
        sys.exit(1)
    return data["result"]["username"]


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


async def list_families(conn) -> list[dict]:
    rows = await conn.fetch(
        "SELECT family_id, baby_name, agent_name FROM families ORDER BY created_at"
    )
    return [dict(r) for r in rows]


async def pick_family(conn, family_id_arg: Optional[str]) -> dict:
    families = await list_families(conn)
    if not families:
        print("\n  ❌  No families found. Run scripts/provision_user.py first.\n")
        sys.exit(1)
    if family_id_arg:
        for f in families:
            if str(f["family_id"]) == family_id_arg:
                return f
        print(f"\n  ❌  family_id {family_id_arg} not found.\n")
        sys.exit(1)
    if len(families) == 1:
        return families[0]
    print("\n👨‍👩‍👧  Families:")
    for i, f in enumerate(families, start=1):
        print(f"    {i}. {f['baby_name']}  (agent: {f['agent_name']})  {f['family_id']}")
    raw = prompt("Choose family number", "1")
    try:
        return families[int(raw) - 1]
    except (ValueError, IndexError):
        print("\n  ❌  Invalid selection.\n")
        sys.exit(1)


async def insert_invitation(
    conn,
    family_id: uuid.UUID,
    name: str,
    role: str,
    email: Optional[str],
    expires_at: datetime,
    created_by_member_id: Optional[uuid.UUID],
) -> str:
    for _ in range(10):
        code = generate_invite_code()
        try:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO invitations
                        (invite_code, family_id, name, role, email,
                         created_by_member_id, expires_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    """,
                    code, family_id, name, role, email,
                    created_by_member_id, expires_at,
                )
                await conn.execute(
                    """
                    INSERT INTO audit_log (log_id, family_id, action, new_value, created_at)
                    VALUES ($1, $2, 'invitation_created', $3, NOW())
                    """,
                    uuid.uuid4(), family_id, f"{name} ({role}) → {code}",
                )
            return code
        except asyncpg.UniqueViolationError:
            # Collision on invite_code; retry with a new code.
            continue
    print("\n  ❌  Could not generate a unique invite_code after 10 attempts.\n")
    sys.exit(1)


def print_invitation(
    code: str,
    bot_username: str,
    family: dict,
    name: str,
    expires_at: datetime,
) -> None:
    deep_link = f"https://t.me/{bot_username}?start={code}"
    print(f"\n✅  Invitation created.")
    print(f"   code:        {code}")
    print(f"   family:      {family['baby_name']} ({family['family_id']})")
    print(f"   invitee:     {name}")
    print(f"   expires:     {expires_at.isoformat()}")
    print(f"   deep link:   {deep_link}")
    print(f"\n💬  Copy-paste message to send to {name}:")
    print("─" * 50)
    print(
        f"Hi {name} — I'd love to share moon_baby with you, the assistant we use "
        f"to keep notes on {family['baby_name']}.\n\n"
        f"Tap this link on your phone to get set up — it only takes a second:\n"
        f"{deep_link}\n\n"
        f"You'll get a welcome message from {family['agent_name']} (our agent) once "
        f"you do. After that, you can just talk to it like you would me — "
        f"\"she just finished nursing\", \"he's been asleep since 2\" — and it'll "
        f"keep track.\n\n"
        f"(Link expires {expires_at.strftime('%b %d')}.)"
    )
    print("─" * 50)


async def _run(args: argparse.Namespace) -> None:
    if not SUPABASE_DB_URL:
        print("\n  ❌  SUPABASE_DB_URL is not set. Source scripts/load_env.sh first.\n")
        sys.exit(1)

    bot_username = args.bot_username or await resolve_bot_username()

    print("\n🌙  moon_baby — Create Invitation")
    print("─" * 50)

    conn = await asyncpg.connect(SUPABASE_DB_URL)
    try:
        family = await pick_family(conn, args.family_id)

        name = args.name or prompt("Invitee's name")
        role = (args.role or prompt(
            "Role (parent / nanny / grandparent / other)", "parent"
        )).lower()
        if role not in VALID_ROLES:
            print(f"\n  ❌  Invalid role: {role}\n")
            sys.exit(1)
        email = args.email or prompt("Email (optional)", default="", required=False)
        email = email.lower() if email else None

        expires_days = args.expires_days or DEFAULT_EXPIRES_DAYS
        expires_at = datetime.now(timezone.utc) + timedelta(days=expires_days)

        code = await insert_invitation(
            conn,
            family_id=family["family_id"],
            name=name,
            role=role,
            email=email,
            expires_at=expires_at,
            created_by_member_id=None,
        )
        print_invitation(code, bot_username, family, name, expires_at)
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create an invitation for a new caregiver.")
    parser.add_argument("--family-id",   help="Skip the family chooser; pass family_id explicitly.")
    parser.add_argument("--name",        help="Invitee display name (otherwise prompted).")
    parser.add_argument("--role",        help="parent | nanny | grandparent | other.")
    parser.add_argument("--email",       help="Optional recipient email for newsletter delivery.")
    parser.add_argument("--expires-days", type=int, help=f"Override the {DEFAULT_EXPIRES_DAYS}-day expiry.")
    parser.add_argument("--bot-username", help="Override the bot username used in the deep link.")
    args = parser.parse_args()

    import asyncio
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
