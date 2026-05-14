# moon_baby — Family Adaptive Memory

**Version:** 0.1.0 (Spec)  
**Last updated:** 2026-05-14  
**Status:** Approved for Sprint 1 (partial) — see scope section

---

## Overview

Family Adaptive Memory gives moon_baby a persistent, growing understanding of each family's unique patterns, preferences, and baby behaviors. The agent learns over time — but never writes anything to memory without explicit parent confirmation.

The design follows the same pattern as Cowork's CLAUDE.md: a plain markdown file (`family_memory.md`) that is injected into the agent's system prompt at the start of every session. The agent reads it as context, and proposes additions to it as it observes patterns. Parents confirm or reject proposals via Telegram inline buttons. Nothing is written without a tap.

---

## Two-Layer Model

### Layer 1 — Built-in Detectors
Pre-configured, threshold-based checks that ship with the agent. Grounded in AAP guidelines, tuned to baby age. These run on a schedule and fire Telegram messages proactively. Parents don't have to ask — the agent is watching.

### Layer 2 — Learned Patterns
Agent-discovered observations from the event log. The agent notices a pattern, drafts a memory proposal, and sends it for confirmation. Once confirmed, the insight is appended to `family_memory.md` and injected into every future session. The agent gets smarter about this specific family over time.

Both layers use the **same Telegram confirmation flow** and the **same audit trail**. The only difference is what triggers the proposal.

---

## The `family_memory.md` File

One file per family, stored in the database as a text field (not on disk). Injected verbatim into the agent system prompt on every session start, immediately after the static persona and safety sections.

### Structure

```markdown
# Family Memory — [Baby Name]
# Last updated: YYYY-MM-DD | Entries: N

## Baby Patterns
- Tends to feed every 2.5hr during the day, 3.5hr overnight
- Gets gassy after feeds over 3oz — benefits from extra burp time
- Settles faster with shushing than rocking during night wakes

## What Works
- Swaddle + white noise = reliable sleep trigger (consistent across both parents)
- Morning feeds go smoother when Fiona leads
- Gripe water effective for gas at 10–15 min post-feed

## What Doesn't Work
- Formula brand X caused fussiness — switched 2026-05-10
- Rocking alone insufficient for night settle; needs shush component

## Family Preferences
- Hale prefers end-of-day summaries over real-time alerts
- Fiona wants immediate notification if feed gap exceeds 2.5hr
- Both: suppress proposals between midnight and 6am
- Preferred units: oz (not ml)

## Open Patterns (Pending Confirmation)
<!-- Agent drafts appear here temporarily; cleared on confirm or reject -->
```

### Rules
- **No free text from user input ever reaches this file.** The agent drafts entries in its own words based on observed data.
- **Maximum 50 entries** across all sections before archival prompt (keeps injection lean).
- **Sanitized before injection** — entries are validated against a allowlist of safe characters before entering the system prompt.

---

## Confirmation Flow

### Step 1 — Detection
Either a built-in detector fires on schedule, or the agent observes a pattern across ≥3 data points in the event log.

### Step 2 — Draft & Queue
The agent writes a proposed memory entry to the `pending_memories` table in Postgres. Status: `pending`.

### Step 3 — Telegram Proposal
The agent sends a message to **all active members of the family** with three inline buttons:

```
moon_baby 🌙

I've noticed Oliver tends to get gassy about 20 min after
feeds over 3oz. Want me to remember this?

  ✅ Save    ✏️ Edit    ❌ Skip
```

### Step 4 — Response
- **Save** — entry appended to `family_memory.md`; `pending_memories` row marked `confirmed`; `audit_log` entry written.
- **Edit** — agent replies with the draft text; parent edits inline; resubmits for a fresh confirm.
- **Skip** — `pending_memories` row marked `rejected`; no write; no re-proposal for 14 days.
- **No response in 48hr** — auto-expires; marked `expired`; no write.

### Step 5 — Injection
On the next session start, the confirmed entry is injected into the system prompt via `family_memory.md`. The agent immediately knows it.

### Privacy rules
- Either parent can confirm or reject — first tap wins, no conflict resolution at PoC stage.
- No writes happen without a confirmation tap.
- All writes are logged to `audit_log` with member attribution.
- Quiet hours (configurable, default midnight–6am) suppress all proposals — queued for morning.
- The agent never references its memory file in responses unless the parent asks.

---

## Seed Detector Library (Built-in, Layer 1)

These ship pre-configured. Each maps to a row in the `detectors` table. Thresholds are age-aware where noted.

| ID | Name | Trigger | Message sent |
|---|---|---|---|
| `feed_gap` | Feed gap check | Last logged feed > threshold hours ago | "Last feed I have on record was at [time]. Any update since then?" |
| `feed_count_eod` | End-of-day feed count | 8pm local time | "Oliver had [N] feeds today. AAP recommends [X] at his age." |
| `diaper_wet_low` | Low wet diaper count | Fewer than 6 wet diapers logged by 6pm | "Only [N] wet diapers logged today. AAP suggests 6+ as a healthy sign." |
| `awake_window` | Long awake window | Awake > age-appropriate limit (e.g. 60–90min for newborn) | "Oliver's been awake since [time] — fussiness window may be opening." |
| `vitamin_d` | Vitamin D reminder | Daily, triggered by `breastfeeding_only` or `combo` feeding mode | "Vitamin D drops time 🌙" |
| `vitamin_k` | Vitamin K reminder | Daily for first 3 months | "Vitamin K drops today?" |
| `data_freshness` | Data freshness check | Any category with no log in N hours | "Here's the last thing I have: [summary]. Anything since then I should know about?" |

The `data_freshness` detector is the most important one — it's not an alarm, it's a gentle invite to log. It shows the family what the agent last knows and asks if reality has moved on. This is the primary mechanism for catching missed logs without being intrusive.

### Threshold evolution
When the agent confirms a learned pattern that conflicts with a detector threshold (e.g. family confirms "Oliver naturally goes 4.5hr between feeds"), it can propose adjusting the detector threshold as a memory update. Same confirmation flow. The system tunes itself to the family over time.

---

## Database Tables

### `family_memory` (new)
```sql
family_id       UUID  -- FK to families; one row per family
content         TEXT  -- the full markdown file content
entry_count     INT   -- maintained by application layer
schema_version  INT   -- for future migrations
updated_at      TIMESTAMPTZ
```

### `pending_memories` (new)
```sql
pending_id      UUID
family_id       UUID
proposed_by     TEXT   -- 'agent' | member_id (if parent-initiated)
section         TEXT   -- 'baby_patterns' | 'what_works' | 'what_doesnt' | 'preferences'
proposed_text   TEXT   -- the draft entry
status          TEXT   -- 'pending' | 'confirmed' | 'rejected' | 'expired'
confirmed_by    UUID   -- member_id; NULL until confirmed
detector_id     TEXT   -- which detector triggered this; NULL for learned patterns
expires_at      TIMESTAMPTZ  -- 48hr from created_at
created_at      TIMESTAMPTZ
updated_at      TIMESTAMPTZ
```

### `detectors` (new)
```sql
detector_id     TEXT   -- e.g. 'feed_gap', 'vitamin_d'
family_id       UUID
enabled         BOOLEAN
threshold_value NUMERIC   -- hours, count, minutes depending on detector type
quiet_start     TIME      -- e.g. '00:00'
quiet_end       TIME      -- e.g. '06:00'
last_fired_at   TIMESTAMPTZ
created_at      TIMESTAMPTZ
```

---

## Sprint 1 Scope

Sprint 1 builds the foundation. Pattern detection logic comes in Sprint 2.

**In Sprint 1:**
- `family_memory`, `pending_memories`, `detectors` tables in Supabase
- RLS policies on all three tables
- Agent reads `family_memory.md` content on session start and injects into system prompt
- `feed_gap` detector only — runs on schedule, fires Telegram message with data freshness framing
- Telegram inline button handler: Save / Skip (Edit deferred to Sprint 2)
- `audit_log` entries on every confirm/reject

**Sprint 2:**
- Full detector library (all 7 above)
- Edit flow for memory proposals
- Threshold evolution (detector self-tuning)
- Quiet hours enforcement
- Memory archival at 50 entries

**Sprint 3+:**
- Parent-initiated memory writes ("remember that Oliver hates the swaddle now")
- Conflict surfacing (Hale confirms, Fiona contradicts)
- Memory decay / TTL for stale patterns
- pgvector semantic search over event history

---

## Open Questions

1. **Parent-initiated writes** — if Fiona types "remember Oliver hates the swaddle now", does that bypass confirmation (since she's already confirmed it by stating it), or go through the same flow? Leaning toward bypass with an immediate audit log entry.
2. **Conflict resolution** — deferred to Sprint 3. For now: first tap wins.
3. **Memory visibility** — can parents read their full `family_memory.md`? Probably yes via a `/memory` command. Not in Sprint 1.
