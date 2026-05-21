# moon_baby — Sprint 2 Brief
**For:** Claude Code
**Date:** 2026-05-20
**Repo:** https://github.com/halesoyster/Moon_baby (branch: `moon_baby`)
**Workspace:** `~/Documents/Claude/Projects/Baby app`
**Theme:** *Adaptive Memory v1 — full detector library, Edit flow, agent-observed patterns, daily summary*

---

## Context

Sprint 1 stood up the new stack: FastAPI + Supabase + RLS, single Telegram bot, agent loop with family memory injection, and the `feed_gap` detector. The agent now logs events, reads `family_memory.md` on every session, and gently checks in when a feed gap exceeds the threshold. OpenCLAW is still running in parallel for Hale + Fiona.

Sprint 2 turns the foundation into something that actually feels intelligent. By the end of this sprint, the agent watches the full picture (all 7 detectors), learns from observed patterns (Layer 2), lets parents edit proposed memory entries, sends a daily summary at the end of each day, and has a clean audit trail of every memory change.

**This sprint completes the spec in [`docs/adaptive-memory.md`](adaptive-memory.md) §"Sprint 2"** and delivers the first newsletter (daily summary only — weekly is Sprint 3).

---

## What Already Exists (Sprint 1 — don't recreate)

```
api/main.py               — FastAPI app, /webhook + /callback endpoints
api/agent.py              — agent loop: build prompt → Claude → parse → reply
api/db.py                 — Supabase client + asyncpg pool
api/middleware.py         — RLS session variable middleware
detectors/feed_gap.py     — feed gap detector (model for the others)
agent/system_prompt.py    — full prompt builder with safety anchor
data/schema.sql           — full schema; do not modify without a migration
data/models.py            — Pydantic v2 models for all entities
scripts/provision_user.py — onboards a new family + seeds detectors
```

Sprint 1's `feed_gap` detector is the **reference implementation**. Every detector in this sprint follows that pattern: schedule → query last event → check threshold → respect quiet hours → write to `pending_memories` → send Telegram → handle callback.

---

## Sprint 2 Goals

Seven deliverables, sequenced so each one unblocks the next.

---

### 1. Detector base class + quiet hours enforcement

Before adding more detectors, refactor `feed_gap.py` into a reusable base. Every detector has the same outer skeleton; only the trigger condition and message differ.

```
detectors/
├── __init__.py
├── base.py          ← NEW: Detector abstract base
├── feed_gap.py      ← refactored to subclass Detector
├── feed_count_eod.py
├── diaper_wet_low.py
├── awake_window.py
├── vitamin_d.py
├── vitamin_k.py
└── data_freshness.py
```

**`detectors/base.py`:**

```python
from abc import ABC, abstractmethod
from datetime import datetime, time
from zoneinfo import ZoneInfo

class Detector(ABC):
    detector_id: str  # must match the row in detectors table

    @abstractmethod
    async def should_fire(self, family_id, conn) -> tuple[bool, dict | None]:
        """Return (fire, context_dict_for_message) or (False, None)."""

    @abstractmethod
    def compose_message(self, family, context: dict) -> str:
        """Return the Telegram message text. Plain text, no JSON."""

    async def run(self, family_id, conn) -> None:
        # 1. Load detector config (enabled? threshold? quiet hours? last_fired_at?)
        # 2. Check quiet hours (in family's local TZ — see TZ note below)
        # 3. Skip if a pending row already exists for (family_id, detector_id, status='pending')
        # 4. Call should_fire — bail if False
        # 5. Insert pending_memories row
        # 6. Send Telegram message with Save / Edit / Skip inline keyboard
        # 7. Update detectors.last_fired_at
        # 8. Write audit_log entry: action='detector_fired'
```

**Quiet hours rule:** all detectors must check `quiet_start` / `quiet_end` against the family's local time. **Add a `families.timezone` column** in a migration (`data/migrations/0001_add_family_timezone.sql`) — default `'America/Denver'` for Hale + Fiona. Without this, "quiet hours" is meaningless. Store as IANA TZ string.

**Migration file template:**
```sql
-- data/migrations/0001_add_family_timezone.sql
ALTER TABLE families ADD COLUMN timezone TEXT NOT NULL DEFAULT 'America/Denver';
-- run against Supabase manually; document in commit message
```

---

### 2. The five new detectors

Implement each as a subclass of `Detector`. All run on the same scheduler (every 15 min for time-sensitive ones, daily for reminders). Use [APScheduler](https://apscheduler.readthedocs.io/) (`pip install apscheduler`) or a `asyncio` background task — pick one and document the choice in `detectors/README.md`.

#### 2a. `feed_count_eod` — End-of-day feed count
- **Schedule:** once daily at 8pm local time per family
- **Trigger:** always fires (reports current count, regardless of value)
- **Logic:** count `events` where `family_id=$1 AND event_type='feed' AND event_timestamp >= today_local_midnight`
- **AAP baseline by age** (extract to `detectors/baselines.py`):
  - 0–4 weeks: 8–12 feeds/day
  - 4–12 weeks: 7–10
  - 3–6 months: 6–8
  - 6+ months: 4–6
- **Message:** *"{baby_name} had {N} feeds today. AAP recommends {min}–{max} at her age. {one-line contextual note}"*

#### 2b. `diaper_wet_low` — Low wet diaper count
- **Schedule:** daily at 6pm local time
- **Trigger:** count of `event_type='diaper' AND parsed_data->>'type' IN ('wet','both')` for today < threshold (default 6)
- **Message:** *"Only {N} wet diapers logged today. AAP suggests 6+ as a healthy hydration sign. Any chance there were more you didn't log?"*

#### 2c. `awake_window` — Long awake window
- **Schedule:** every 15 min
- **Trigger:** time since last sleep_end > age-appropriate limit
- **Age limits** (in `baselines.py`):
  - 0–4 weeks: 60 min
  - 4–12 weeks: 60–90 min
  - 3–6 months: 90–120 min
  - 6+ months: 120–180 min
- **Message:** *"{baby_name}'s been awake since {time} ({duration}) — fussiness window may be opening."*

#### 2d. `vitamin_d` — Daily reminder
- **Schedule:** daily at the family's preferred time (default 9am local)
- **Trigger:** only if `families.feeding_mode IN ('breastfeeding_only', 'combo')`. Fires every day unless skipped today.
- **Message:** *"Vitamin D drops time 🌙"*
- **Skip-aware:** if parent responds with "done" or taps Save within 2 hours, mark as logged for the day in a new `vitamin_log` table (or as a special `event_type='supplement'`). Decide and document — recommend: add `event_type='supplement'` to the `events` table CHECK constraint (migration `0002`) and log it as a regular event.

#### 2e. `vitamin_k` — Daily reminder, first 3 months only
- **Same shape as vitamin_d** but auto-disables after `baby_dob + 90 days`. Check `should_fire` accordingly — don't rely on the scheduler.

#### 2f. `data_freshness` — Catch-all gap check
- **Schedule:** every hour
- **Trigger:** any `event_type` with no log in last N hours (default 3) for the active waking window
- **Message:** *"Here's the last thing I have: {summary of most recent event}. Anything since then I should know about?"*
- **Voice:** this is the heart of the data-freshness framing. Curious, not naggy. Do not phrase as an alarm.

**All detectors register in `provision_user.py`'s `DEFAULT_DETECTORS` seed list — already there. Verify thresholds match the table above and adjust defaults if needed.**

---

### 3. Edit flow for memory proposals

Sprint 1 shipped Save / Skip. Sprint 2 adds the Edit button.

**UX flow:**
1. Parent taps `✏️ Edit` on a memory proposal
2. Agent replies in the same Telegram chat: *"Here's my draft — reply with your edits:*\n\n*[draft text]"*
3. Parent's next message becomes the new proposed_text
4. Agent re-sends the proposal with Save / Edit / Skip buttons using the edited text
5. Loop until Save or Skip

**State tracking:** add a column to `members`:

```sql
-- data/migrations/0003_member_edit_state.sql
ALTER TABLE members ADD COLUMN pending_edit_id UUID REFERENCES pending_memories(pending_id);
ALTER TABLE members ADD COLUMN pending_edit_started_at TIMESTAMPTZ;
```

When the agent loop receives a regular message:
- If `member.pending_edit_id IS NOT NULL` and `pending_edit_started_at` is < 5 min ago → treat the message as the edit and update `pending_memories.proposed_text`; resend the proposal; clear the edit state.
- If expired (> 5 min) → clear state and treat as a normal message.

**Edge cases:**
- Parent abandons edit, sends an unrelated voice memo 4 minutes later → it gets treated as the edit. Log this once in `audit_log` (`action='memory_edit_collision'`) and tune the timeout. 5 min is the recommended starting point.
- Two parents try to edit simultaneously → first edit wins; second sees a "this proposal was just updated" message and gets the fresh draft to act on.

**Audit log writes** for the entire pending_memories lifecycle:
| Action | Trigger |
|---|---|
| `detector_fired` | Detector inserts pending_memories row |
| `memory_proposed` | Layer 2 (agent observation) inserts pending row |
| `memory_edit_started` | Parent taps Edit |
| `memory_edited` | Parent sends new draft text |
| `memory_confirmed` | Parent taps Save |
| `memory_rejected` | Parent taps Skip |
| `memory_expired` | 48hr passed, no response |

---

### 4. Layer 2 — Agent-observed pattern detection

The "adaptive" half of adaptive memory. A weekly scheduled job (`jobs/observe_patterns.py`) scans each family's events and asks Claude to draft pattern observations.

**Job shape:**

```python
# jobs/observe_patterns.py
async def run_observation_pass(family_id, conn):
    # 1. set RLS context
    # 2. fetch last 14 days of events for this family
    # 3. fetch current family_memory content (so Claude doesn't re-propose existing patterns)
    # 4. fetch existing pending_memories.proposed_text (don't dupe in-flight proposals)
    # 5. call Claude with a constrained system prompt (below)
    # 6. for each returned proposal: validate, insert into pending_memories, send via Telegram
```

**Observation system prompt** (`agent/observation_prompt.py`):
- Same safety anchor as the main prompt (non-overridable identity)
- Instruction: *"You are looking for patterns of ≥3 supporting data points. Output up to 3 proposals as a JSON list. Each proposal: `{section, proposed_text, supporting_events: [event_ids]}`. Section is one of: baby_patterns | what_works | what_doesnt_work | family_preferences. Do not propose anything already in family_memory or any pending proposal."*
- Constrain output to JSON; parse with Pydantic; reject malformed responses.

**Pattern categories to look for:**
- **baby_patterns**: feed interval averages, sleep stretch averages, consistent fussiness times
- **what_works**: notes that recur across raw_transcripts with positive sentiment (white noise, swaddle, gripe water)
- **what_doesnt_work**: recurring complaints (formula brand, rocking alone)
- **family_preferences**: which member logs which categories most often, time-of-day preferences

**Hard rules:**
- Maximum 3 proposals per family per week — keeps the parent's confirmation load reasonable.
- Each proposal must cite ≥3 supporting `event_ids` in the audit log.
- Proposals go through the **same Telegram confirmation flow** as detectors. No special path.
- If `family_memory.entry_count >= 50`, observation pass is disabled until archival completes (see §5).

**Schedule:** Sundays at 9am local time per family.

---

### 5. `/memory` command + memory archival

#### 5a. `/memory` command
Parents can read what the agent remembers about their family.

In `api/main.py` webhook handler, before passing the message to the agent, check for slash commands:

```python
if text.strip().lower() == "/memory":
    content = await fetch_family_memory_content(family_id, conn)
    # Telegram max message is 4096 chars; reserve 100 for trailing note
    if len(content) <= 4000:
        return await send_telegram(chat_id, content or "_(no memory entries yet)_")
    else:
        return await send_telegram(chat_id, content[:4000] + "\n\n_(continued — type `/memory full` to receive the rest)_")
```

Support `/memory full` to send the rest in chunks. Optionally `/memory section <name>` to filter to one section.

The agent itself **must not** read the memory file on demand from chat — that's already done via injection on session start. The `/memory` command is a direct read by the API layer, not by the agent.

#### 5b. Archival at 50 entries

**New table:**

```sql
-- data/migrations/0004_family_memory_archive.sql
CREATE TABLE family_memory_archive (
    archive_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id       UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    archived_section TEXT NOT NULL,
    archived_text   TEXT NOT NULL,
    original_created_at TIMESTAMPTZ,
    archived_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE family_memory_archive ENABLE ROW LEVEL SECURITY;
CREATE POLICY family_isolation ON family_memory_archive
    USING (family_id = current_setting('app.current_family_id')::uuid);
```

**Trigger:** when `family_memory.entry_count` reaches 50, send a Telegram proposal: *"My memory is getting full. Want me to archive the oldest 10 entries? They'll stay searchable but won't be in my live context."* Save / Skip buttons.

On Save:
- Parse the memory markdown, identify the oldest 10 entries by appearance order (preserve section structure)
- Insert each into `family_memory_archive`
- Rewrite `family_memory.content` with the remaining entries
- Update `entry_count`
- Write `audit_log` entry `action='memory_archived'`

---

### 6. Daily summary newsletter

The first newsletter. Generated at 8pm local time per family. Stored in the existing `newsletters` table; delivered via Telegram to all active members.

**Job:** `jobs/daily_summary.py`

**Content to aggregate** (over the local day, 00:00 → 20:00):
- Feeds: count, total duration, total volume (if bottle), longest gap, shortest gap
- Sleep: total sleep time, longest stretch, number of naps
- Diapers: wet count, dirty count
- Notable: any detector fires today (just the fact, not the full proposal); any memory entries confirmed today
- One-line comparison to yesterday's totals
- One-line context vs. AAP baseline for baby's age (uses `baselines.py` from §2)

**Output format:** Telegram-friendly markdown (Telegram supports a limited subset — bold, italics, links — not full markdown). Keep it under 1500 chars.

**Example output:**

```
🌙 Goldie's Day — Wed May 20

Feeds: 8 (total 2h 15m nursing)
Sleep: 4h 30m across 3 naps; longest stretch 1h 45m
Diapers: 7 wet, 2 dirty

vs. yesterday: 1 more feed, 30 min less sleep
AAP guidance at 18 weeks: 6–8 feeds/day — you're on track

Memory updated today: 1 new pattern saved.
Sleep through the night soon. 💛
```

**Storage:** insert into `newsletters` table with `frequency='daily'`, `period_start=period_end=today`, full text in `content`. Set `sent_at` after successful Telegram delivery.

**Generation:** assemble the structured data first (pure SQL aggregations), then call Claude with a tight prompt to render the natural-language sentences. Do NOT let Claude make up numbers — pass only the computed totals, and instruct it to use only those.

**Settings:** respect `families.newsletter_frequency`. If `'none'`, skip. If `'weekly'`, this job still runs daily but only sends on Sunday. (Weekly aggregation logic comes in Sprint 3 — for now, weekly users get the Sunday version of the daily summary as a stand-in. Document this.)

---

### 7. Threshold evolution (detector self-tuning)

When a confirmed memory contradicts a detector threshold, the agent should propose adjusting the threshold via the **same confirmation flow** (no special UI).

**Trigger:** after a memory is confirmed, run a `threshold_advisor` pass:
- Look at the confirmed memory text
- Identify any numeric pattern that conflicts with an active detector (e.g. "Goldie naturally goes 4hr between feeds" conflicts with `feed_gap` at 3.5hr)
- If found, insert a new `pending_memories` row with `section='family_preferences'`, `proposed_text="Update {detector_name} threshold to {new_value} based on this pattern?"`, and `detector_id=<the detector>`
- On Save: update `detectors.threshold_value`; write `audit_log` `action='detector_threshold_updated'` with old and new values.

**Implementation note:** for Sprint 2, scope this to `feed_gap` and `awake_window` only — the two detectors most likely to need tuning. The pattern generalizes; future sprints expand it.

---

## Architectural Rules (unchanged — do not violate)

1. **RLS always first.** `set_rls_context(conn, family_id)` before every query. No exceptions.
2. **No free text in system prompts.** All new prompts (observation, summary, threshold advisor) follow the same structured-input rule. Pass values, not strings.
3. **Safety anchor at the top of every system prompt** — including the observation prompt and the summary-rendering prompt.
4. **Agent never touches the DB.** Even the observation job: Claude returns JSON; the job parses and writes.
5. **Service key stays server-side.**
6. **Model:** `claude-sonnet-4-6` for all agent calls.
7. **All proactive messages respect quiet hours** in the family's local timezone.
8. **Memory writes always confirmed.** No bypass paths — even for threshold updates.

---

## Definition of Done (Sprint 2)

- [ ] `Detector` base class implemented; `feed_gap` refactored to subclass
- [x] `families.timezone` column added; default `America/Denver` for existing family
- [ ] All 6 new detectors (`feed_count_eod`, `diaper_wet_low`, `awake_window`, `vitamin_d`, `vitamin_k`, `data_freshness`) implemented with tests
- [ ] Quiet hours enforced across all detectors in the family's local timezone
- [ ] Telegram Edit flow works end-to-end: tap Edit → reply with new text → see updated draft → tap Save → confirmed in DB
- [ ] `members.pending_edit_id` / `pending_edit_started_at` columns added; 5-min timeout enforced
- [ ] Layer 2 observation job runs weekly, produces ≤3 proposals, respects family_memory dedup
- [ ] Observation proposals confirm through the same Telegram flow with no special-cased UI
- [ ] `/memory` command returns family_memory content; `/memory full` paginates
- [ ] `family_memory_archive` table created with RLS; 50-entry threshold triggers archival proposal
- [ ] Daily summary newsletter sent at 8pm local for all active families; stored in `newsletters` table
- [ ] `audit_log` writes on every detector fire, every memory state transition, every threshold update, every newsletter send
- [ ] Threshold evolution working for `feed_gap` and `awake_window`
- [ ] Cross-family RLS test passes with two real families and tries every new table (`family_memory_archive` included)
- [ ] Per-detector unit tests (mock event store, assert fire/no-fire across edge cases)
- [ ] Integration test: full memory confirmation flow (detector fires → proposal sent → Edit → Save → audit_log row exists → family_memory.content updated)

---

## First Test

With Hale + Fiona's family already provisioned:

1. Run the migration files; verify `families.timezone='America/Denver'` and new tables exist.
2. Manually set `last_fired_at` on `feed_count_eod` to NULL, set local time to 8pm (or wait), and confirm the daily summary lands in Telegram with real numbers.
3. From Telegram, tap `✏️ Edit` on the most recent memory proposal. Reply with edited text. Verify the proposal is re-sent with new text, then tap Save and verify the entry lands in `family_memory.content` and an `audit_log` row exists.
4. Type `/memory` and verify the response is the current memory content.
5. Run the observation job manually (`python -m jobs.observe_patterns --family <id>`). Verify ≤3 proposals are queued and sent.

---

## After Sprint 2 — the Fiona Switchover Gate

Sprint 2 doesn't ship into production until it earns Fiona's trust. The full gate lives in [`docs/fiona-switchover-gate.md`](fiona-switchover-gate.md) — 28 criteria across six categories (technical reliability, functional parity, memory quality, UX trust, security, founder decision), plus a four-phase rollout plan (parallel → dual → cutover → monitor). Track progress in the interactive Switchover Tracker in [`docs/sprint2-brief.html`](sprint2-brief.html).

The gate is the working definition of *"Alpha-ready at the founder-family level"* — independent of the broader Alpha definition (5–15 families); narrower scope, higher bar.

**Sprint 2's job is to make the gate clearable.** Every deliverable in this brief is sequenced so that, at the end, we have something Fiona can actually trust her daily logging to.

---

## What's NOT in Sprint 2

- Weekly newsletter aggregation (Sprint 3)
- Google OAuth per user (Sprint 3+)
- Self-serve onboarding (Sprint 3+)
- Parent-initiated memory writes (*"remember that X"*) — Sprint 3
- Conflict resolution between members on memory confirmations (Sprint 3)
- Memory decay / TTL for stale patterns (Sprint 4+)
- pgvector semantic search (post-Beta)
- Any frontend — Telegram remains the only interface
- iOS or web app (post-Beta; see [`docs/platform-comparison.md`](platform-comparison.md))

---

## Open Questions for Hale

1. **Timezone source of truth:** OK to hardcode `America/Denver` for the founder family and ask new families during onboarding? Or pull from Telegram's reported user timezone (less reliable)?
2. **Vitamin D / K logging:** add `event_type='supplement'` to the existing `events` table, or create a separate `supplement_log` table? Recommendation: extend `events` — keeps the timeline unified.
3. **Daily summary timing:** 8pm fixed, or per-family preference? Recommendation: fixed for Sprint 2, configurable in Sprint 3.
4. **Observation pass frequency:** weekly (Sunday 9am) feels right but could be biweekly if 3 proposals/week is too noisy. Validate after first run.
5. **Edit-flow timeout:** 5 min default — too short? too long? Tune after first use.

---

## Sequencing Recommendation

Build in this order — each unblocks the next:

1. Migration files (`0001_add_family_timezone.sql` through `0004_family_memory_archive.sql`) — run them all up front so the codebase can assume the new schema.
2. `Detector` base class + refactor `feed_gap` — proves the abstraction works on the existing detector before adding more.
3. The five new detectors in this order: `data_freshness` → `feed_count_eod` → `diaper_wet_low` → `awake_window` → `vitamin_d` → `vitamin_k`. Easiest patterns first, conditional logic last.
4. Audit log writes — wire into every existing detector callback path before adding new behavior on top.
5. Edit flow — touches the agent loop; safest to land after detectors are stable.
6. `/memory` command + archival.
7. Daily summary newsletter — depends on `baselines.py` from detectors and `audit_log` for "memory updated today" line.
8. Layer 2 observation job — last, because it depends on the full pending_memories lifecycle working.
9. Threshold evolution — final polish.
