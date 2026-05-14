# scripts/

Operational and provisioning scripts for moon_baby.

## Planned scripts

### `provision_user.py`
Adds a new user to the system. Steps:
1. Create user record in DB (name, baby info, agent preferences)
2. Register `chat_id` to user
3. Trigger Google OAuth flow and store token
4. Send welcome message via Telegram

**Priority: High** — needed before Friends & Family Alpha.

### `send_newsletter.py`
Generates and sends the recurring digest for a given user. Called by cron or webhook.

### `check_gaps.py`
Scans recent events for all active users and sends proactive alerts where gaps exceed threshold.

### `onboard_check.py`
Runs through the onboarding checklist for a given user and reports any incomplete steps.
