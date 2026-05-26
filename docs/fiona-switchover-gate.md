# moon_baby — Fiona Switchover Gate

**Last updated:** 2026-05-26
**Status:** Active checkpoint — Phase B underway as of 2026-05-25

---

## What this is

The explicit, testable checkpoint where the new moon_baby stack is robust enough for **Fiona** to stop using OpenCLAW and start logging real, sustained usage on the new platform. Until this gate clears, Fiona stays on OpenCLAW and we're collecting feedback from one founder (Hale), not two. After it clears, we're collecting genuine co-parenting signal — which is the whole point of moon_baby.

This gate is the working definition of *"Alpha-ready at the founder-family level."* Independent of the broader Alpha definition (5–15 families); narrower scope, higher bar.

---

## Why it matters

- Fiona's switchover **doubles the signal** — every flaw that only matters in co-parenting (synced view, attribution, tone consistency between caregivers, whose chat fires the proactive message) becomes visible.
- It **converts founder testing into real user feedback.** Hale alone is testing the agent; Hale + Fiona are stress-testing the product.
- It **forces decisions** about data migration, parallel operation, and rollback strategy that we'd otherwise defer.
- It's a **portfolio-grade checkpoint.** A documented "we set criteria, we hit them, we cut over" sequence reads as engineering discipline. An undocumented cutover reads as "they just turned it on."

---

## The gate — six categories, all must clear

A criterion is **green** when it's verified once and documented. **Yellow** is "in progress." **Red** is "blocking the switchover."

Track current state in [`docs/sprint2-brief.html`](sprint2-brief.html) → Switchover Tracker, or maintain a CSV in `onboarding/switchover-tracker.csv` for portfolio review.

### Category 1 — Technical reliability

| # | Criterion | How to verify |
|---|---|---|
| 1.1 | Webhook responds with 200 + reply sent on ≥99% of inbound messages over 7 consecutive days | Inspect FastAPI logs + Telegram delivery receipts; calculate success rate |
| 1.2 | Zero silent failures — every parsed message produces a Telegram reply OR a graceful error message ("I had trouble processing that — try again?") | Manual sample audit of 50 messages |
| 1.3 | All 4 Sprint 2 migrations applied; cross-family RLS test passes in CI | `pytest tests/test_rls_isolation.py` green; CI badge in README |
| 1.4 | Daily Supabase backup verified restorable | Run a manual restore to a scratch project; confirm row counts match |
| 1.5 | All Sprint 1 + Sprint 2 detectors covered by unit tests + integration tests | `pytest tests/detectors/` and `tests/integration/` green |

### Category 2 — Functional parity with OpenCLAW

| # | Criterion | How to verify |
|---|---|---|
| 2.1 | Hale logs all 3 event types (feed, sleep, diaper) daily for 7 consecutive days on the new stack; all logs are correctly structured in `events` | Query DB; spot-check `parsed_data` against raw transcripts |
| 2.2 | Parsing accuracy ≥ OpenCLAW: <5% error rate on a 50-message sample, judged by Hale | Hale's manual review; log errors in `docs/product-feedback.md` |
| 2.3 | ~~Clarifying-question flow handles all 3 feeding modes correctly~~ **WAIVED** — deferred to Sprint 3. Phase B proceeds without it; vague messages may produce a second agent prompt rather than a structured follow-up. Acceptable for Phase B/C testing. Decision recorded: 2026-05-26. | N/A — verify Sprint 3 delivery instead |
| 2.4 | Agent replies maintain tone and persona consistency across at least 20 consecutive interactions | Hale's gut check + spot-check; no tone breaks reported in `product-feedback.md` |
| 2.5 | `family_memory.md` injection produces noticeably contextual replies (at least 3 examples where the agent's reply clearly references stored memory) | Hale documents the examples in `product-feedback.md` under "Shipped" |

### Category 3 — Adaptive memory quality

| # | Criterion | How to verify |
|---|---|---|
| 3.1 | At least 2 detectors have fired during the test window and at least 1 memory was saved via the confirm flow | Query `pending_memories` for `status='confirmed'` rows; query `audit_log` for `memory_confirmed` |
| 3.2 | Edit flow used end-to-end at least once (Edit → modify text → Save) | `audit_log` shows `memory_edit_started` → `memory_edited` → `memory_confirmed` chain |
| 3.3 | At least one Layer 2 observation was proposed and either confirmed or skipped — i.e., the weekly job actually ran and produced something coherent | Inspect `pending_memories` for rows with `detector_id = 'observe_patterns'`; review the proposed_text quality |
| 3.4 | Daily summary sent on schedule via the family's configured `newsletter_channel` (telegram, email, or both) for at least 3 consecutive days with accurate contents (numbers match a manual count) | Read 3 newsletters from `newsletters` table; cross-check feeds/sleep/diapers against `events`; confirm the parent received each one via the chosen channel — see [ADR-0006](decisions/0006-newsletter-delivery-channels.md) |
| 3.5 | Quiet hours respected for 7 consecutive nights — zero proactive messages between 00:00 and 06:00 local | `audit_log` filter on `detector_fired` between those hours = empty |

### Category 4 — UX trust signals

| # | Criterion | How to verify |
|---|---|---|
| 4.1 | Zero embarrassing messages over the test window — no inappropriate tone, no off-topic content, no broken formatting | Hale's review; any incident immediately voids the criterion until resolved |
| 4.2 | No false positives annoying enough that Hale muted the bot for an evening | Self-report — honesty matters more than passing |
| 4.3 | Hale demos the new stack to Fiona at least once; Fiona's first impression is "I'd actually use this" (not "this is missing X" or "this feels off") | Note the date and Fiona's reaction in `onboarding/user-tracker.csv` |
| 4.4 | Fiona's `chat_id` is provisioned on the new stack and she runs in parallel for at least 1 day (her old OpenCLAW chat stays open) | Verify `members` row exists; Fiona logs at least 3 events on the new stack |
| 4.5 | Agent voice feels consistent across Hale's and Fiona's separate chats — same persona, same tone, no surprises | Hale + Fiona compare a few interactions side by side |

### Category 5 — Security

| # | Criterion | How to verify |
|---|---|---|
| 5.1 | Cross-family RLS test exists and runs on every PR | Test file + CI config present; one PR with the test failing → blocked → fixed |
| 5.2 | All secrets in env vars; none in git history | `git log -p \| grep -i -E "(supabase_service_key\|telegram_bot_token\|anthropic)"` returns no real values |
| 5.3 | `audit_log` has entries for every memory state transition during the 7-day test window | Query distinct `action` values from `audit_log` for the period; spot-check |
| 5.4 | No injection patterns logged against the new stack during the 7-day parallel test | Query `audit_log` WHERE `action = 'injection_attempt_detected'` for the test window — expect zero rows or clearly benign false positives. (`check_for_injection` middleware shipped 2026-05-26 in `api/injection.py`.) |
| 5.5 | `SUPABASE_SERVICE_KEY` has never been logged or surfaced in any client-visible response | Grep all log output for the literal key; should return nothing |

### Category 6 — Founder decision criteria

| # | Criterion | How to verify |
|---|---|---|
| 6.1 | Hale has used the new stack daily for 7+ consecutive days | Calendar self-report |
| 6.2 | Hale prefers the new stack over OpenCLAW for at least 2 weeks running | Self-report — if Hale finds himself reaching for OpenCLAW out of habit, the gate isn't ready |
| 6.3 | The risk of switching is clearly bounded — OpenCLAW can be brought back online within 1 hour if a regression appears | Document the rollback procedure in `docs/rollback.md` |
| 6.4 | Both founders agree on the switchover date | Single Slack/iMessage confirmation, documented in `onboarding/user-tracker.csv` |

---

## Rollout plan — four phases

Once the gate clears, switchover doesn't happen instantly. We move through four phases. The same plan generalizes to every future user added to Alpha and Beta.

### Phase A — Parallel founder testing ✅ complete
**Who:** Hale on moon_baby new stack + OpenCLAW; Fiona only on OpenCLAW.
**Duration:** Sprint 1 → end of Sprint 2.
**Exit criterion:** Sprint 2 deliverables complete; Hale has 7+ days of daily use on the new stack.

### Phase B — Fiona dual-stack ← current state (started 2026-05-25)
**Who:** Fiona is provisioned on moon_baby; her OpenCLAW bot stays active. Both bots receive her messages; she logs in both as she likes for at least 7 days.
**Duration:** 7 days minimum.
**Exit criterion:** Fiona prefers moon_baby for at least 5 of those 7 days (self-report); criteria 4.3–4.5 above are green.

### Phase C — Fiona-only cutover
**Who:** OpenCLAW bot is paused for Fiona (not deleted — paused). Fiona is on moon_baby only. Hale stays dual-stack as the safety net.
**Duration:** 14 days.
**Exit criterion:** No regressions reported; Fiona has not asked to revert; audit log shows clean operation.

### Phase D — Full cutover + monitoring
**Who:** Both founders on moon_baby only; OpenCLAW is fully shut down and archived (code preserved in a separate `openclaw/` branch for reference).
**Duration:** Ongoing — this is the new normal.
**Watch list:** Run a weekly review for the first 4 weeks. Anything that surfaces gets logged in `docs/product-feedback.md` and triaged.

---

## Anti-criteria — what should NOT be on the gate

Things that *sound* like they belong here but explicitly don't, to keep the gate honest:

- **iOS app.** Telegram is the interface through Beta. Adding "iOS app shipped" to the gate would block forever.
- **Newsletter generation for weekly digests.** Sprint 3.
- **Self-serve onboarding flow.** Founders provision; Sprint 3+ automates.
- **Per-user Google OAuth.** Sprint 3+.
- **Multi-language support.** Not on the roadmap.
- **Pediatrician portal.** Non-goal.

If any of these creep onto the gate, push back — they're not what unblocks Fiona.

---

## What gets documented along the way

For portfolio defensibility:

1. **`onboarding/switchover-tracker.csv`** — one row per criterion with date verified, who verified, and a one-line note. Becomes the artifact a reviewer reads.
2. **`docs/rollback.md`** — the literal commands to bring OpenCLAW back online if needed. Existence of this doc is itself criterion 6.3.
3. **`docs/decisions/`** — an ADR (Architecture Decision Record) directory. At minimum, write an ADR for: "Why moon_baby chose Supabase + RLS over X" and "Why we run dual-stack instead of hard cutover" — these are exactly the kinds of decisions a hiring manager reads to assess engineering judgment.

---

## Open questions — resolved 2026-05-26

- **Data migration** — fresh-start confirmed. OpenCLAW history not imported; reconstruction would introduce noise without improving detector patterns. Rationale documented in [ADR-0005](decisions/0005-fiona-data-migration.md).
- **Fiona's preferences** — default to Hale's family row settings. Hale confirms with Fiona during Phase B week 1; any mismatches corrected then. No blocking onboarding step. Rationale in [ADR-0005](decisions/0005-fiona-data-migration.md).
- **Phase D trigger** — 14 consecutive days of Phase C with no regression reports and no request to revert. Both founders confirm via iMessage; date documented in `onboarding/switchover-tracker.csv` row 6.4.

---

*This document is the contract between Hale, Fiona, and the agent. Update it when criteria evolve. Treat date-stamped changes as version history.*
