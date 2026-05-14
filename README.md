# 🌙 moon_baby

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
| Voice transcription | Wispr |
| Messaging interface | Telegram bot |
| AI agent | Claude (Anthropic) |
| Agent orchestration | OpenCLAW |
| Data storage | TBD (S3 / structured DB) |

---

## Project Status

**Proof of Concept** — active with 2 users (founders)

See [`docs/roadmap.md`](docs/roadmap.md) for the full stage breakdown.

---

## Repo Structure

```
moon_baby/
├── README.md                  # You are here
├── docs/
│   ├── product-brief.md       # Full feature set, SWOT, open questions
│   ├── architecture.md        # How the pieces connect
│   └── roadmap.md             # Stages, user counts, cost framework
├── agent/                     # Core agent logic and prompt templates
├── integrations/
│   └── telegram/              # Telegram bot wiring (to be deprecated)
├── data/                      # Data models and schemas
├── scripts/                   # Provisioning and ops scripts
└── onboarding/                # User onboarding tracker and checklist
```

---

## Getting Started (Local Setup)

> Full setup guide coming during Alpha. For now, contact the team directly.

**Prerequisites:**
- Telegram account
- Wispr (voice transcription app)
- Anthropic API key
- Google account (for calendar/email integrations)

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
