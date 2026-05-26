"""
moon_baby — welcome message

Single source of truth for the new-member welcome message.
Used by scripts/provision_user.py, scripts/add_member.py, and (Sprint 3)
the bot's /start <code> handler in api/main.py.
"""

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


def render_welcome(agent_name: str, baby_name: str) -> str:
    return WELCOME_MESSAGE_TEMPLATE.format(agent_name=agent_name, baby_name=baby_name)
