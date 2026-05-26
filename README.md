# 🌙 moon_baby

[![CI](https://github.com/halesoyster/Moon_baby/actions/workflows/ci.yml/badge.svg)](https://github.com/halesoyster/Moon_baby/actions/workflows/ci.yml)

**Hands-free baby tracking powered by a Claude AI agent.**

moon_baby lets new parents log feeds, sleep, and diapers by leaving a voice memo — no manual entry, no app to open mid-feed. A conversational AI agent parses the memo, logs the event, and responds in a warm, customizable voice.

---

## Why moon_baby?

Every other baby tracking app requires you to stop what you're doing, unlock your phone, find the app, tap through a form, and submit. That's a 60-second interruption, at 2am, with a baby in your arms.

moon_baby flips this: **speak naturally, and let the agent figure it out.**

> "She just finished nursing on the left side, about 20 minutes. She seemed satisfied."

That's a logged feed event. No tapping required.

---

## Core Features

- **Voice memo → structured log** — Wispr transcribes speech in near-real-time; the agent parses feeding type, duration, side, time, and any notes
- **Hands-free UX** — works entirely through a conversational interface (currently Telegram; native iOS app planned)
- **Customizable agent persona** — parents can set the agent's tone, name, and personality
- **Source-grounded recommendations** — agent draws from user-specified sources (AAP, TakeCareofBabies, etc.)
- **Week-by-week milestones** — developmental previews so parents know what to expect
- **Proactive gap detection** — end-of-day summaries and alerts for missed or overdue logs (e.g., no feed logged in 2+ hours)
- **Customizable newsletter** — recurring digest (daily, weekly, or monthly) with trends, milestones, and highlights

---

## Current Tech Stack

| Layer | Tool |
|---|---|
| Voice capture | Wispr (phone) → Telegram voice note |
| Voice transcription | OpenAI Whisper API (`whisper-1`); local whisper-cli fallback |
| Messaging interface | Telegram bot |
| AI agent | Claude `claude-sonnet-4-6` (Anthropic) |
| Agent orchestration | FastAPI + asyncpg (custom) |
| Data storage | Supabase — Postgres with Row Level Security |
| Hosting | Render |

---

## Project Status

**Proof of Concept** — active with 2 users (founders)

See [`docs/roadmap.md`](docs/roadmap.md) for the full stage breakdown.

---

## Repo Structure

```
moon_baby/
├── README.md
├── api/                       # FastAPI app — webhook, agent loop, state machines
├── agent/                     # System prompt, summary/observation prompts, welcome
├── detectors/                 # Scheduled pattern detectors (feed_gap, awake_window, …)
├── jobs/                      # Scheduled jobs (daily summary, observe_patterns)
├── data/                      # Pydantic models + schema.sql (migrations in data/migrations/)
├── scripts/                   # Provisioning and ops scripts (provision_user, add_member)
├── tests/                     # Unit + integration test suite
├── docs/                      # Architecture, sprint briefs, ADRs, security model
└── onboarding/                # Onboarding checklist + switchover tracker
```

---

## Getting Started (Local Setup)

> Full onboarding guide coming during Alpha. For now, contact the team directly.

**Prerequisites:**
- Telegram account
- Wispr (voice transcription app)
- Anthropic API key
- Google account (for calendar/email integrations)

### Python environment

All Python commands below assume you're in the repo root (`cd` there first):

```bash
cd /path/to/moon_baby
```

One-time setup of a project-local virtualenv:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

`.venv/` is gitignored. Re-activate it any time you open a new terminal:

```bash
source .venv/bin/activate
```

### Local secrets — Keychain workflow

Local dev secrets live in macOS Keychain rather than a plaintext `.env`
file on disk. The pattern: one-time migration into Keychain, then source
a helper script in each new shell to populate `os.environ` / `$ENV`.

```bash
# One-time: seed Keychain from your existing .env (idempotent — re-run anytime)
./scripts/setup_keychain.sh                  # uses ./.env by default

# Each new shell session, before running pytest / uvicorn / etc.:
source scripts/load_env.sh
```

Once Keychain is seeded, you can `rm .env` — `scripts/load_env.sh` reads
the variable list from `.env.example` and exports each value from Keychain.

To add a new var later: append `NEW_VAR=` to `.env.example`, then
`security add-generic-password -a moon_baby -s NEW_VAR -w "<value>" -U`.

Production (Render) is unaffected — env vars are injected by the platform,
and these scripts are macOS-only.

### Running the tests

From the repo root, with the venv activated and Keychain loaded:

```bash
source scripts/load_env.sh      # if you haven't already this shell
pytest                          # run everything
pytest tests/test_rls.py -v     # one file, verbose
```

Tests that hit Supabase (e.g. `tests/test_rls.py`) read `SUPABASE_DB_URL`
from the environment — same path as the FastAPI app.

---

## Roadmap

| Stage | Users | Status |
|---|---|---|
| Proof of Concept | 2 | ✅ Active |
| Friends & Family Alpha | 5–15 | 🔜 Next |
| Private Beta | 25–75 | Planned |
| Public Beta | 100–500 | Planned |
| GA / Paid | Open | Planned |

---

## Contributing

This is currently a private founder project. Contribution guidelines will be published before Public Beta.

---

## License

TBD — proprietary until further notice.
