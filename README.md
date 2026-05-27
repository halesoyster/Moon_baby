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

## See It In Action

<!-- Drop a screenshot or screen recording here -->
<!-- Suggested: place file at docs/assets/screenshot.png and update the path below -->

![moon_baby conversation preview](docs/assets/screenshot.png)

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

## Adaptive Memory

Most baby apps treat every log as an isolated event. moon_baby builds a longitudinal picture of your baby over time.

A two-layer system runs continuously in the background:

- **Built-in detectors** watch for patterns grounded in AAP guidelines and tuned to your baby's age — feed gaps, awake windows, sleep regressions. They fire proactively; you don't have to ask.
- **Learned patterns** emerge from the agent observing your specific event log. If your baby naturally feeds every 3.5 hours overnight, that becomes the baseline — not a population average. When the agent notices a pattern, it proposes a memory update via Telegram. Nothing is written without a parent tap.

The result: an agent that gets more useful every week, calibrated to your family's actual rhythms rather than generic defaults.

---

## Security

moon_baby handles infant health data for families who are sleep-deprived and trusting. Security is not a Beta concern — it's baked in from the start.

**Row-Level Security at the database layer.** Every query is automatically scoped to a `family_id` enforced by Postgres RLS policies. A bug in the application layer cannot expose one family's data to another. Cross-family isolation is verified in the test suite with a real two-family fixture on every CI run.

**No free text in the system prompt.** User customization flows through a validated schema — tone, agent name, alert thresholds, preferred sources. Users fill out a form; they never write prompt logic. This closes the prompt injection surface before it opens.

**Memory writes require explicit confirmation.** Every change to a family's persistent memory passes through a `pending_memories` queue, a Telegram confirmation button, and an append-only audit log. The agent proposes; the parent decides.

**Service keys stay server-side.** The Supabase service key is never exposed to any client, log, or external call. The agent returns text; the API layer writes data.

---

## Current Tech Stack

| Layer | Tool |
|---|---|
| Voice capture | Wispr (phone) → Telegram voice note |
| Voice transcription | OpenAI Whisper API (`whisper-1`) |
| Messaging interface | Telegram bot |
| AI agent | Claude `claude-sonnet-4-6` (Anthropic) |
| Agent orchestration | FastAPI + asyncpg (custom) |
| Data storage | Supabase — Postgres with Row Level Security |
| Hosting | Render |

---

## Roadmap

| Stage | Families | Status |
|---|---|---|
| Proof of Concept | 2 | ✅ Active |
| Friends & Family Alpha | 3–5 | 🔜 Next |
| Private Beta | 10–20 | Planned |
| Public Beta | 20–50 | Planned |
| GA / Paid | Open | Planned |

See [`docs/roadmap.md`](docs/roadmap.md) for the full stage breakdown.

---

## Contributing

This is currently a private founder project. Contribution guidelines will be published before Public Beta.

---

## License

TBD — proprietary until further notice.
