#!/usr/bin/env python3
"""
moon_baby — User Provisioning Script

Interactively onboards a new family: creates Family and Member records
in Supabase, seeds detectors and family_memory, then prints next steps.

Usage:
    python scripts/provision_user.py

Requirements:
    pip install -r requirements.txt

Environment variables (copy .env.example → .env and fill in):
    SUPABASE_URL, SUPABASE_SERVICE_KEY, SUPABASE_DB_URL

This script is designed to be run by the founder during Friends & Family Alpha.
Before Beta, this flow will be replaced by a self-serve onboarding API endpoint.
"""

import json
import os
import sys
import uuid
from datetime import date, datetime, timezone
from typing import Optional

import asyncpg
from dotenv import load_dotenv

load_dotenv()


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "")

VALID_SOURCES = {
    "1": "AAP",
    "2": "TakeCareofBabies",
    "3": "CDC",
}

VALID_TONES = {
    "1": "warm_encouraging",
    "2": "clinical_precise",
    "3": "friendly_casual",
}

VALID_ROLES = {
    "1": "parent",
    "2": "nanny",
    "3": "grandparent",
    "4": "other",
}

VALID_FEEDING_MODES = {
    "1": "breastfeeding_only",
    "2": "bottle_breastmilk",
    "3": "combo",
    "4": "formula_only",
}

FEEDING_MODE_LABELS = {
    "breastfeeding_only": "Breastfeeding only",
    "bottle_breastmilk":  "Bottle feeding with pumped breast milk",
    "combo":              "Combination — breast + formula",
    "formula_only":       "Formula only",
}

# Reminders auto-suggested based on feeding mode (AAP-grounded)
FEEDING_MODE_REMINDERS = {
    "breastfeeding_only": [
        {"name": "Vitamin K drops",  "frequency": "once_daily",  "notes": "0.5ml oral drops — give with a feed (AAP)"},
        {"name": "Vitamin D drops",  "frequency": "once_daily",  "notes": "400 IU daily for breastfed babies (AAP)"},
        {"name": "Daily summary",    "frequency": "once_daily",  "notes": None},
        {"name": "Weekly digest",    "frequency": "weekly",      "notes": None},
    ],
    "bottle_breastmilk": [
        {"name": "Vitamin K drops",  "frequency": "once_daily",  "notes": "0.5ml oral drops — give with a feed (AAP)"},
        {"name": "Vitamin D drops",  "frequency": "once_daily",  "notes": "400 IU daily (AAP)"},
        {"name": "Daily summary",    "frequency": "once_daily",  "notes": None},
        {"name": "Weekly digest",    "frequency": "weekly",      "notes": None},
    ],
    "combo": [
        {"name": "Vitamin D drops",  "frequency": "once_daily",  "notes": "400 IU if breastfeeding portion is significant (AAP)"},
        {"name": "Daily summary",    "frequency": "once_daily",  "notes": None},
        {"name": "Weekly digest",    "frequency": "weekly",      "notes": None},
    ],
    "formula_only": [
        {"name": "Daily summary",    "frequency": "once_daily",  "notes": None},
        {"name": "Weekly digest",    "frequency": "weekly",      "notes": None},
    ],
}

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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def prompt(label: str, default: Optional[str] = None, required: bool = True) -> str:
    """Prompt the user for input, with an optional default."""
    suffix = f" [{default}]" if default else ""
    while True:
        val = input(f"  {label}{suffix}: ").strip()
        if val:
            return val
        if default:
            return default
        if not required:
            return ""
        print(f"    ⚠️  {label} is required.")


def prompt_date(label: str) -> date:
    """Prompt for a date in YYYY-MM-DD format."""
    while True:
        raw = input(f"  {label} (YYYY-MM-DD): ").strip()
        try:
            return date.fromisoformat(raw)
        except ValueError:
            print("    ⚠️  Please use YYYY-MM-DD format (e.g. 2026-01-15)")


def prompt_choice(label: str, options: dict, default: str = "1") -> str:
    """Display a numbered menu and return the selected value."""
    for key, val in options.items():
        marker = " (default)" if key == default else ""
        print(f"    {key}. {val}{marker}")
    choice = prompt(label, default)
    return options.get(choice, options[default])


def prompt_multi_choice(label: str, options: dict, default: str = "1") -> list[str]:
    """Display a numbered menu and return multiple selected values."""
    for key, val in options.items():
        print(f"    {key}. {val}")
    raw = prompt(label + " (comma-separated, e.g. 1,2)", default)
    selected = [options[k.strip()] for k in raw.split(",") if k.strip() in options]
    return selected if selected else [options[default]]


DEFAULT_DETECTORS = [
    {"detector_id": "feed_gap",       "threshold_value": 4.0},
    {"detector_id": "feed_count_eod", "threshold_value": 8.0},
    {"detector_id": "diaper_wet_low", "threshold_value": 6.0},
    {"detector_id": "awake_window",   "threshold_value": 1.5},
    {"detector_id": "vitamin_d",      "threshold_value": None},
    {"detector_id": "vitamin_k",      "threshold_value": None},
    {"detector_id": "data_freshness", "threshold_value": 3.0},
]

VITAMIN_DETECTORS = {"vitamin_d", "vitamin_k"}
VITAMIN_FEEDING_MODES = {"breastfeeding_only", "combo"}


# ---------------------------------------------------------------------------
# Provisioning logic
# ---------------------------------------------------------------------------

def collect_family_info() -> dict:
    print("\n👶  Baby Information")
    baby_name = prompt("Baby's name")
    baby_dob  = prompt_date("Baby's date of birth")

    print("\n🤖  Agent Preferences")
    agent_name   = prompt("Agent name", "Luna")
    print("  Persona tone:")
    persona_tone = prompt_choice("Choose tone", VALID_TONES, "1")
    print("  Preferred guidance sources:")
    sources      = prompt_multi_choice("Choose sources", VALID_SOURCES, "1")

    print("  Newsletter frequency:")
    freq_opts = {"1": "weekly", "2": "daily", "3": "monthly", "4": "none"}
    for k, v in freq_opts.items():
        print(f"    {k}. {v}" + (" (default)" if k == "1" else ""))
    freq_choice = prompt("Choose frequency", "1")
    newsletter_frequency = freq_opts.get(freq_choice, "weekly")

    print("  Newsletter delivery channel (see ADR-0006):")
    channel_opts = {"1": "telegram", "2": "email", "3": "both"}
    for k, v in channel_opts.items():
        print(f"    {k}. {v}" + (" (default)" if k == "1" else ""))
    channel_choice = prompt("Choose channel", "1")
    newsletter_channel = channel_opts.get(channel_choice, "telegram")

    print("  Daily summary depth:")
    print("    1. brief    — KPI cards + prose (default)")
    print("    2. detailed — also appends a chronological event list per type")
    detail_choice = prompt("Choose depth", "1")
    daily_detail = {"1": "brief", "2": "detailed"}.get(detail_choice, "brief")

    alert_hours = prompt("Gap alert threshold (hours before flagging missed feed)", "2")
    try:
        alert_hours = int(alert_hours)
    except ValueError:
        alert_hours = 2

    print("\n🍼  Feeding Mode")
    print("  How is the baby currently being fed?")
    for k, label in VALID_FEEDING_MODES.items():
        display = FEEDING_MODE_LABELS[label]
        print(f"    {k}. {display}")
    feeding_choice = prompt("Choose (1/2/3/4)", "1")
    feeding_mode = VALID_FEEDING_MODES.get(feeding_choice, "breastfeeding_only")

    return {
        "family_id":             str(uuid.uuid4()),
        "baby_name":             baby_name,
        "baby_dob":              str(baby_dob),
        "agent_name":            agent_name,
        "persona_tone":          persona_tone,
        "preferred_sources":     json.dumps(sources),
        "newsletter_frequency":  newsletter_frequency,
        "newsletter_channel":    newsletter_channel,
        "daily_detail":          daily_detail,
        "alert_threshold_hours": alert_hours,
        "feeding_mode":          feeding_mode,
    }


def collect_member_info(
    family_id: str,
    label: str = "Primary Caregiver",
    *,
    newsletter_channel: str = "telegram",
) -> dict:
    print(f"\n👤  {label}")
    name    = prompt("Name")
    chat_id = prompt("Telegram chat_id (have them send /start to the bot first)")

    email_required = newsletter_channel in ("email", "both")
    email_label = (
        "Email (required for selected newsletter channel)"
        if email_required
        else "Email (optional — leave blank if not using email newsletter)"
    )
    email = prompt(email_label, required=email_required).strip().lower() or None

    print("  Role:")
    role    = prompt_choice("Choose role", VALID_ROLES, "1")
    return {
        "member_id": str(uuid.uuid4()),
        "family_id": family_id,
        "chat_id":   chat_id,
        "name":      name,
        "email":     email,
        "role":      role,
    }


async def write_to_db(family: dict, members: list[dict]) -> None:
    if not SUPABASE_DB_URL:
        print("\n  ❌  SUPABASE_DB_URL is not set. Copy .env.example to .env and fill it in.\n")
        sys.exit(1)

    now = datetime.now(timezone.utc)
    conn = await asyncpg.connect(SUPABASE_DB_URL)

    try:
        async with conn.transaction():
            # Insert family
            await conn.execute(
                """
                INSERT INTO families
                    (family_id, baby_name, baby_dob, agent_name, persona_tone,
                     preferred_sources, newsletter_frequency, newsletter_channel,
                     daily_detail, alert_threshold_hours, feeding_mode,
                     created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9, $10, $11, $12, $13)
                """,
                uuid.UUID(family["family_id"]),
                family["baby_name"],
                date.fromisoformat(family["baby_dob"]),
                family["agent_name"],
                family["persona_tone"],
                family["preferred_sources"],  # already JSON string
                family["newsletter_frequency"],
                family["newsletter_channel"],
                family["daily_detail"],
                family["alert_threshold_hours"],
                family["feeding_mode"],
                now,
                now,
            )

            # Seed detectors — enable vitamin detectors only for breastfeeding modes
            feeding_mode = family["feeding_mode"]
            for det in DEFAULT_DETECTORS:
                if det["detector_id"] in VITAMIN_DETECTORS and feeding_mode not in VITAMIN_FEEDING_MODES:
                    enabled = False
                else:
                    enabled = True
                await conn.execute(
                    """
                    INSERT INTO detectors (detector_id, family_id, enabled, threshold_value)
                    VALUES ($1, $2, $3, $4)
                    """,
                    det["detector_id"],
                    uuid.UUID(family["family_id"]),
                    enabled,
                    det["threshold_value"],
                )

            # Seed empty family_memory row
            await conn.execute(
                "INSERT INTO family_memory (family_id, content) VALUES ($1, '')",
                uuid.UUID(family["family_id"]),
            )

            # Auto-provision reminders based on feeding mode
            suggested = FEEDING_MODE_REMINDERS.get(family["feeding_mode"], [])
            for r in suggested:
                if "drops" in r["name"].lower():
                    reminder_type = "medication"
                elif "summary" in r["name"].lower():
                    reminder_type = "daily_summary"
                else:
                    reminder_type = "weekly_newsletter"
                await conn.execute(
                    """
                    INSERT INTO scheduled_reminders
                        (reminder_id, family_id, reminder_type, name, frequency, notes, created_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    """,
                    uuid.uuid4(),
                    uuid.UUID(family["family_id"]),
                    reminder_type,
                    r["name"],
                    r["frequency"],
                    r.get("notes"),
                    now,
                )

            # Insert members
            for m in members:
                await conn.execute(
                    """
                    INSERT INTO members
                        (member_id, family_id, chat_id, name, email, role, created_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    """,
                    uuid.UUID(m["member_id"]),
                    uuid.UUID(m["family_id"]),
                    m["chat_id"],
                    m["name"],
                    m.get("email"),
                    m["role"],
                    now,
                )

            # Audit log
            await conn.execute(
                """
                INSERT INTO audit_log (log_id, family_id, action, new_value, created_at)
                VALUES ($1, $2, 'provision_family', $3, $4)
                """,
                uuid.uuid4(),
                uuid.UUID(family["family_id"]),
                family["baby_name"],
                now,
            )
    finally:
        await conn.close()


def print_summary(family: dict, members: list[dict]) -> None:
    sources = json.loads(family["preferred_sources"])
    feeding_label = FEEDING_MODE_LABELS.get(family["feeding_mode"], family["feeding_mode"])
    suggested_reminders = FEEDING_MODE_REMINDERS.get(family["feeding_mode"], [])
    print("\n" + "─" * 50)
    print("📋  Review before provisioning:\n")
    print(f"  Baby:     {family['baby_name']}, born {family['baby_dob']}")
    print(f"  Agent:    {family['agent_name']} · {family['persona_tone']}")
    print(f"  Sources:  {', '.join(sources)}")
    print(f"  Feeding:  {feeding_label}")
    print(f"  Newsletter: {family['newsletter_frequency']} via {family['newsletter_channel']} ({family['daily_detail']})")
    print(f"  Gap alert: {family['alert_threshold_hours']}h")
    if suggested_reminders:
        print(f"  Auto-reminders ({len(suggested_reminders)}):")
        for r in suggested_reminders:
            note = f" — {r['notes']}" if r.get("notes") else ""
            print(f"    • {r['name']} ({r['frequency'].replace('_',' ')}){note}")
    for i, m in enumerate(members):
        label = "Primary" if i == 0 else "Secondary"
        email_part = f", email: {m['email']}" if m.get("email") else ""
        print(f"  {label}: {m['name']} ({m['role']}) — chat_id: {m['chat_id']}{email_part}")


def print_next_steps(family: dict, members: list[dict]) -> None:
    agent_name = family["agent_name"]
    baby_name  = family["baby_name"]
    print(f"\n✅  Provisioned successfully!")
    print(f"   family_id:  {family['family_id']}")
    for m in members:
        print(f"   member_id:  {m['member_id']}  ({m['name']})")
    print(f"\n📋  Next steps:")
    print(f"   1. Update onboarding/user-tracker.csv with this family")
    print(f"   2. Tell caregivers to message the bot on Telegram")
    print(f"   3. Walk through Google OAuth if calendar/email integration is needed")
    print(f"   4. Send a test voice memo and confirm it parses correctly")
    print(f"   5. Check back in 48h — see onboarding/checklist.md")
    print(f"\n💬  Welcome message to send:")
    print("─" * 50)
    print(WELCOME_MESSAGE_TEMPLATE.format(agent_name=agent_name, baby_name=baby_name))
    print("─" * 50)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def _run() -> None:
    print("\n🌙  moon_baby — New User Provisioning")
    print("─" * 50)
    print(f"  Supabase: {os.environ.get('SUPABASE_URL', '(SUPABASE_URL not set)')}\n")

    family  = collect_family_info()
    channel = family["newsletter_channel"]
    members = [collect_member_info(
        family["family_id"], "Primary Caregiver", newsletter_channel=channel,
    )]

    add_second = prompt("\nAdd a second caregiver?", "n").lower()
    if add_second in ("y", "yes"):
        members.append(collect_member_info(
            family["family_id"], "Second Caregiver", newsletter_channel=channel,
        ))

    print_summary(family, members)

    confirm = prompt("\nProceed with provisioning?", "y").lower()
    if confirm not in ("y", "yes"):
        print("\n  Aborted — no changes made.\n")
        sys.exit(0)

    await write_to_db(family, members)
    print_next_steps(family, members)


def main() -> None:
    import asyncio
    asyncio.run(_run())


if __name__ == "__main__":
    main()
