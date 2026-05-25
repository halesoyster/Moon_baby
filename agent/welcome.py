"""
moon_baby — Welcome message renderer.

Single source of truth for the new-caregiver greeting. Used by:
- scripts/provision_user.py (founder creates a new family)
- scripts/add_member.py (founder adds a caregiver to an existing family)
- api/main.py /start <code> handler (Sprint 3 invitation redemption)

Keep this lightweight — no DB access, no agent calls. Pure string render.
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
    """Render the welcome message for a given family's agent + baby."""
    return WELCOME_MESSAGE_TEMPLATE.format(
        agent_name=agent_name,
        baby_name=baby_name,
    )
