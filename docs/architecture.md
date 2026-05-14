# moon_baby — Architecture

**Last updated:** 2026-05-14  
**Status:** Proof of Concept → Sprint 1 active

---

## Current Architecture (PoC)

```
Parent (voice)
     │
     ▼
  [Wispr]  ← transcribes voice memo in near-real-time
     │
     │  transcript (text)
     ▼
[Telegram Bot]  ← one bot per family (manually provisioned)
     │
     │  message + chat context
     ▼
 [OpenCLAW]  ← agent orchestration layer
     │
     ├──→ [Claude API]  ← LLM parsing + response generation
     │
     ├──→ [Google Account]  ← calendar, email (per-family OAuth)
     │
     └──→ [Logging / Storage]  ← TBD; currently unstructured
```

### How a feed log works today
1. Parent speaks into Wispr: *"She just finished nursing, left side, about 15 minutes."*
2. Wispr transcribes and sends text to Telegram
3. Telegram bot forwards to OpenCLAW
4. OpenCLAW passes to Claude with a system prompt that instructs it to parse the event
5. Claude extracts: `{type: "feed", side: "left", duration: 15, method: "breast", timestamp: now}`
6. Claude responds in the agent's voice to confirm the log
7. Event is stored (currently ad hoc)

---

## Known Limitations of Current Architecture

| Problem | Impact |
|---|---|
| One Telegram bot per family | Manual provisioning; doesn't scale past ~5 users |
| OpenCLAW is single-user by design | Multi-tenancy requires significant workarounds |
| No structured data store | Can't query history, build analytics, or send newsletters |
| Google OAuth tied to founder account | Can't support other families' calendar/email integrations |
| Telegram as primary UX | Non-technical users have onboarding friction; App Store not accessible |

---

## Target Architecture (Alpha / Beta)

```
Parent (voice)
     │
     ▼
  [Wispr]
     │
     ▼
[Single Telegram Bot]  ← one bot, all users; routes by chat_id
     │
     │  {chat_id, transcript}
     ▼
[moon_baby API]  ← lightweight backend (Python/FastAPI or Node)
     │
     ├──→ [User Store]  ← chat_id → user profile, preferences, Google token
     │
     ├──→ [Claude API]  ← agent logic lives here, not in OpenCLAW
     │         │
     │         └── System prompt includes: user's baby info, preferred sources,
     │                                      agent persona, recent context
     │
     ├──→ [Supabase / Postgres]  ← structured DB with Row Level Security
     │         ├── families, members, events, conversations
     │         ├── family_memory (adaptive memory per family)
     │         ├── pending_memories (unconfirmed proposals)
     │         └── detectors, scheduled_reminders, audit_log
     │
     └──→ [Google OAuth]  ← per-user tokens for calendar/email
```

### Key architectural decisions in this design

**Single bot, multi-tenant by `chat_id`**  
Telegram identifies each conversation by a unique `chat_id`. One bot handles all users; the backend uses `chat_id` as the tenant key to look up the correct user profile, event history, and Google token. Users are fully isolated from each other at the data layer.

**Agent logic moves out of OpenCLAW**  
The OpenCLAW dependency is removed. The moon_baby API handles the agent loop directly: build system prompt → call Claude API → parse response → write to event store → return reply. This gives full control over data handling, multi-tenancy, and future model swaps.

**Structured event store — Supabase / Postgres**  
Target database is Postgres hosted on Supabase (free tier through Alpha). All logged events go into a proper schema. Supabase chosen for: managed Postgres, built-in dashboard, and native Row Level Security — no external auth layer needed to enforce family isolation. SQLite was PoC only and is not used in any deployed environment.

**Row Level Security (RLS)**  
Every table in the database has RLS enabled. The FastAPI middleware sets a Postgres session variable at the start of each request after resolving `chat_id → family_id`. All RLS policies check against this variable. Even if application code has a bug and constructs an unscoped query, Postgres blocks it at the database layer before any data is returned.

```python
# FastAPI middleware — runs before every request handler
await db.execute(
    "SELECT set_config('app.current_family_id', $1, TRUE)",
    [str(family_id)]
)
```

```sql
-- Example RLS policy (applied to every user-data table)
CREATE POLICY family_isolation ON events
    USING (family_id = current_setting('app.current_family_id')::uuid);
```

The agent never has direct database access. It calls the FastAPI layer, which sets the session variable and then queries. The database enforces the boundary regardless of what query the application constructs.

**Family Adaptive Memory**  
Each family has a `family_memory.md` file stored in Postgres (`family_memory` table). On every session start, the content is fetched and injected into the agent system prompt immediately after the static persona section. The agent reads it as live context — it knows this family's patterns, preferences, and what has/hasn't worked. See `docs/adaptive-memory.md` for full spec.

---

## Data Model (Draft)

The privacy boundary is the **Family**, not the individual. Multiple members (parents, nannies, grandparents) belong to one Family and share a unified agent context. Each member has their own `chat_id` but the agent sees one coherent view of the baby's day regardless of who logged what.

### Family
The unit of isolation. All event data and agent context is scoped to `family_id`. Zero cross-family data sharing by design.
```json
{
  "family_id": "uuid",
  "baby_name": "Goldie",
  "baby_dob": "2026-01-15",
  "agent_persona": "warm_encouraging",
  "agent_name": "Luna",
  "preferred_sources": ["AAP", "TakeCareofBabies"],
  "newsletter_frequency": "weekly",
  "alert_threshold_hours": 2,
  "created_at": "2026-05-14T00:00:00Z"
}
```

### Member
An individual caregiver within a family. Each member has their own Telegram `chat_id` and optionally their own Google OAuth token. Many members per family.
```json
{
  "member_id": "uuid",
  "family_id": "uuid",
  "chat_id": "telegram_chat_id",
  "name": "Hale",
  "role": "parent | nanny | grandparent | other",
  "google_oauth_token": "[encrypted]",
  "created_at": "2026-05-14T00:00:00Z"
}
```

### Event
Logged against the `family_id` (shared context) with `logged_by_member_id` for attribution. This enables the agent to say: *"Fiona logged a feed at 2pm — Goldie nursed for 20 minutes on the left side."*
```json
{
  "event_id": "uuid",
  "family_id": "uuid",
  "logged_by_member_id": "uuid",
  "event_type": "feed | sleep | diaper",
  "timestamp": "2026-05-14T02:30:00Z",
  "raw_transcript": "she just finished nursing left side about 15 minutes",
  "parsed": {
    "feed": {
      "method": "breast",
      "side": "left",
      "duration_minutes": 15,
      "notes": null
    }
  },
  "created_at": "2026-05-14T02:30:05Z"
}
```

### Conversation
Each member has their own conversation thread with the agent, but the agent reads from the shared Family event store. Two caregivers, one informed assistant.
```json
{
  "message_id": "uuid",
  "family_id": "uuid",
  "member_id": "uuid",
  "role": "user | assistant",
  "content": "...",
  "timestamp": "2026-05-14T02:30:00Z"
}
```

---

## Migration Plan: PoC → Alpha

1. **Stand up moon_baby API** — FastAPI (Python). Single endpoint: `POST /message` receives `{chat_id, text}`.
2. **Provision Supabase** — run `schema.sql` against Supabase Postgres; enable RLS; set up service role key for API.
3. **Write provisioning script** — adds new family + member to Supabase, registers `chat_id`. (`scripts/provision_user.py` exists; update for Postgres.)
4. **Port agent prompt** — move system prompt from OpenCLAW into code, parameterized by family profile + `family_memory.md` injection.
5. **Migrate to single Telegram bot** — update webhook to point at moon_baby API instead of OpenCLAW.
6. **Stand up `feed_gap` detector** — first adaptive memory detector; runs on schedule, fires Telegram data-freshness message.
7. **Deprecate OpenCLAW** — once API + Supabase + detector are stable and Hale + Fiona are live on the new stack.

---

## Future Considerations

- **iOS app:** Native SwiftUI or React Native app with chat interface. Backend is channel-agnostic — Telegram is just one input method. App connects to same `moon_baby API`.
- **Unstructured data (S3):** Raw audio files and transcripts archived to S3 for future model fine-tuning or audit.
- **Webhooks:** Event-driven architecture for newsletter generation, gap detection alerts, milestone triggers.
- **Model portability:** Agent prompt layer designed to be model-agnostic. Claude today; swappable tomorrow.
