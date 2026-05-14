# agent/

Core agent logic for moon_baby.

This directory will contain:
- `system_prompt.py` — parameterized system prompt builder (takes user profile → returns Claude system prompt)
- `parser.py` — event extraction logic (transcript → structured event)
- `responder.py` — response generation with persona voice
- `gap_detector.py` — logic for detecting missed logs and triggering alerts
- `newsletter.py` — weekly/daily digest generation

**Status:** Not yet built. Currently handled by OpenCLAW. See `docs/architecture.md` for migration plan.
