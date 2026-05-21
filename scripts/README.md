# scripts/

Operational and provisioning scripts for moon_baby.

## Active scripts

### `morning_brief.py` + `run_morning_brief.sh` + `install_morning_brief.sh`

Daily HTML brief synthesized by Claude that walks Hale through one section of the codebase, the engineering choices behind it, and what shipped in the last 24 hours. Goal: interview-prep training disguised as a morning standup.

**Structure per brief:**
- Spotlight (~60%) on one repo area, rotated to avoid rehash
- What shipped (~25%) in the last 24h, technical-but-readable
- What's next (~15%) for sprint orientation

**Run manually:**

```bash
source scripts/load_env.sh        # loads CLAUDE_API_KEY from Keychain
python scripts/morning_brief.py   # generates today's brief, opens in browser
```

Flags: `--dry-run` (print to stdout), `--no-open` (save but don't open).

**Install the daily LaunchAgent (runs at 9am):**

```bash
bash scripts/install_morning_brief.sh
```

Logs land in `~/Library/Logs/moon-baby/morning-brief.log`. Output briefs land in `.brief/YYYY-MM-DD.html` (gitignored). Spotlight rotation state in `.brief/coverage.json`.

**Cost:** ~$0.10/day in Claude API (Sonnet 4.6).

**Uninstall:**

```bash
launchctl unload ~/Library/LaunchAgents/com.moon-baby.morning-brief.plist
rm ~/Library/LaunchAgents/com.moon-baby.morning-brief.plist
```

---

### `provision_user.py`
Adds a new family to the system. See file header for full flow.

### `setup_keychain.sh` + `load_env.sh`
One-time `.env` → Keychain migration + sourceable Keychain → env loader. See files for usage.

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
