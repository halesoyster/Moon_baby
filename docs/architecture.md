# moon_baby — Architecture

**Last updated:** 2026-05-14  
**Status:** Proof of Concept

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
     ├──→ [Event Store]  ← structured DB (Postgres or DynamoDB)
     │         └── feeds, sleeps, diapers keyed by user_id + timestamp
     │
     └──→ [Google OAuth]  ← per-user tokens for calendar/email
```

### Key architectural decisions in this design

**Single bot, multi-tenant by `chat_id`**  
Telegram identifies each conversation by a unique `chat_id`. One bot handles all users; the backend uses `chat_id` as the tenant key to look up the correct user profile, event history, and Google token. Users are fully isolated from each other at the data layer.

**Agent logic moves out of OpenCLAW**  
The OpenCLAW dependency is removed. The moon_baby API handles the agent loop directly: build system prompt → call Claude API → parse response → write to event store → return reply. This gives full control over data handling, multi-tenancy, and future model swaps.

**Structured event store**  
All logged events go into a proper database with a defined schema. This unlocks: historical queries, gap detection, trend analytics, and newsletter generation.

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

1. **Stand up moon_baby API** — FastAPI (Python) or Express (Node). Single endpoint: `POST /message` receives `{chat_id, text}`.
2. **Write provisioning script** — adds new user to User Store, triggers Google OAuth flow, registers `chat_id`.
3. **Port agent prompt** — move system prompt from OpenCLAW into code, parameterized by user profile.
4. **Migrate to single Telegram bot** — update webhook to point at moon_baby API instead of OpenCLAW.
5. **Stand up event store** — SQLite for Alpha, Postgres or DynamoDB for Beta.
6. **Deprecate OpenCLAW** — once event store and API are stable.

---

## Future Considerations

- **iOS app:** Native SwiftUI or React Native app with chat interface. Backend is channel-agnostic — Telegram is just one input method. App connects to same `moon_baby API`.
- **Unstructured data (S3):** Raw audio files and transcripts archived to S3 for future model fine-tuning or audit.
- **Webhooks:** Event-driven architecture for newsletter generation, gap detection alerts, milestone triggers.
- **Model portability:** Agent prompt layer designed to be model-agnostic. Claude today; swappable tomorrow.
