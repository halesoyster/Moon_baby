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

<img width="1370" height="646" alt="image" src="https://github.com/user-attachments/assets/21949f96-6e77-4e41-9c51-1077babe6315" />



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

## Data Model

Everything in moon_baby hangs off one table: **`families`**. A family is one baby plus all their caregivers, and it's the **privacy boundary** — every row of user data carries a `family_id`, and Postgres Row Level Security enforces that boundary at the database layer (see [Security](#security) below).

The schema is built from zero base in a single source-of-truth file, [`data/schema.sql`](data/schema.sql), with every change captured as a numbered migration under [`data/migrations/`](data/migrations/).

```mermaid
erDiagram
    families ||--o{ members : "has caregivers"
    families ||--o{ events : "owns"
    families ||--o{ conversations : "owns"
    families ||--|| family_memory : "has one"
    families ||--o{ family_memory_archive : "archives to"
    families ||--o{ pending_memories : "proposes"
    families ||--o{ detectors : "configures"
    families ||--o{ scheduled_reminders : "schedules"
    families ||--o{ newsletters : "generates"
    members  ||--o{ events : "logs"
    members  ||--o{ conversations : "writes"
    members  |o--o{ pending_memories : "confirms"
    pending_memories |o--o| members : "edit-flow lock"

    families {
        uuid family_id PK
        text baby_name
        date baby_dob
        text agent_name
        text persona_tone
        text feeding_mode
        text timezone
    }
    members {
        uuid member_id PK
        uuid family_id FK
        text chat_id UK
        text role
        uuid pending_edit_id FK
    }
    events {
        uuid event_id PK
        uuid family_id FK
        uuid logged_by_member_id FK
        text event_type
        timestamptz event_timestamp
        jsonb parsed_data
    }
    conversations {
        uuid message_id PK
        uuid family_id FK
        uuid member_id FK
        text role
        text content
    }
    family_memory {
        uuid family_id PK
        text content
        int entry_count
    }
    family_memory_archive {
        uuid archive_id PK
        uuid family_id FK
        text archived_section
    }
    pending_memories {
        uuid pending_id PK
        uuid family_id FK
        text section
        text status
        uuid confirmed_by FK
    }
    detectors {
        text detector_id PK
        uuid family_id PK
        numeric threshold_value
        bool enabled
    }
    scheduled_reminders {
        uuid reminder_id PK
        uuid family_id FK
        text reminder_type
        text frequency
    }
    newsletters {
        uuid newsletter_id PK
        uuid family_id FK
        text frequency
        timestamptz sent_at
    }
    audit_log {
        uuid log_id PK
        uuid family_id "intentionally NOT a FK"
        uuid member_id
        text action
    }
```

> **Reading the diagram:** attributes are trimmed to the keys and a few load-bearing columns — [`data/schema.sql`](data/schema.sql) has the full definition, constraints, and indexes. `audit_log` is deliberately **not** foreign-keyed to `families`: it's append-only and must survive family deletion for compliance.

### Why it's shaped this way

The non-obvious decisions are written up as Architecture Decision Records:

| ADR | Decision | Touches |
|---|---|---|
| [ADR-0002](docs/decisions/0002-supabase-rls-architecture.md) | Supabase + Row Level Security over alternatives | The whole `family_id` isolation model |
| [ADR-0001](docs/decisions/0001-supplement-event-type.md) | Vitamin D/K logging extends `events.event_type` | `events` |
| [ADR-0006](docs/decisions/0006-newsletter-delivery-channels.md) | Email + Telegram newsletter delivery | `families.newsletter_channel`, `members.email`, `newsletters` |

The remaining ADRs ([0003](docs/decisions/0003-dual-stack-rollout.md), [0004](docs/decisions/0004-compressed-phase-b.md), [0005](docs/decisions/0005-fiona-data-migration.md)) cover rollout and data-migration strategy rather than schema shape — see [`docs/decisions/`](docs/decisions/) for the full set.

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
