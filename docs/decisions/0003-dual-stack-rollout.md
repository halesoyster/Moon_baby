# ADR-0003 — Dual-stack rollout over hard cutover

**Date:** 2026-05-24
**Sprint:** 2 (gate prep)
**Status:** Accepted

---

## Context

When moving Fiona from OpenCLAW (the original PoC) to moon_baby (the new stack), two rollout strategies were considered:

**Option A — Hard cutover**
Pick a date. Delete the OpenCLAW webhook. Provision Fiona on moon_baby. Done. If something is wrong, diagnose under pressure with a user who can't log anything.

**Option B — Dual-stack parallel period**
Fiona is provisioned on moon_baby while her OpenCLAW bot stays active. Both bots receive messages; she logs in whichever she prefers for ≥7 days. OpenCLAW stays warm (minimum-cost tier) through Phase D of the switchover as a live rollback target.

---

## Decision

**Option B: dual-stack parallel period, four-phase rollout.**

Phases defined in [`docs/fiona-switchover-gate.md`](../fiona-switchover-gate.md):
- **Phase A** — Hale on moon_baby, Fiona on OpenCLAW only (current)
- **Phase B** — Fiona dual-stack (≥7 days)
- **Phase C** — Fiona on moon_baby only; OpenCLAW paused (not deleted)
- **Phase D** — Full cutover; OpenCLAW archived

---

## Rationale

### Why not hard cutover

1. **No rollback path.** A hard cutover means OpenCLAW is torn down the moment moon_baby goes live for Fiona. If the first session surfaces a critical bug — agent tone breaks, event parsing fails, proactive detector misfires at 2am — the options are: scramble to bring OpenCLAW back up from scratch, or leave Fiona without any tracking tool. Neither is acceptable for a product whose value is moment-to-moment infant care data.

2. **No signal isolation.** With a hard cutover, any problem is simultaneously a "was this always true?" question and a "did this change?" question. The dual-stack phase answers "did this change?" — Fiona can directly compare the two bots.

3. **Trust is earned, not assumed.** Fiona switching from a tool she knows to one she doesn't is a trust event. The dual-stack period lets that trust accumulate before we remove the fallback. Removing the fallback on day one before trust is established is a category error.

### Why dual-stack is worth the overhead

1. **Actual comparison data.** Fiona can send the same message to both bots and compare responses. This surfaces tone, parsing accuracy, and persona consistency issues that Hale-only testing can't reveal (Hale knows the system; Fiona encounters it fresh).

2. **Rollback in < 60 minutes.** OpenCLAW staying warm means rollback is two API calls (delete moon_baby webhook, re-register OpenCLAW webhook). The `docs/rollback.md` procedure assumes OpenCLAW is already running. This is the SLA in criterion 6.3 of the Switchover Gate.

3. **Co-parenting signal from day one.** The whole point of Phase B is that Fiona's messages — even while dual-stack — give us real co-parenting data. Two parents in different rooms, different message styles, different time-of-day patterns. That signal starts on Phase B day 1, not after a hard cutover.

---

## Trade-offs (named)

- **Event duplication risk.** During Phase B, Fiona may log the same event in both bots (e.g. voice memo to OpenCLAW and a typed message to moon_baby). The `events` table will have the duplicate; the family_memory may get a confusing signal. **Mitigation:** brief Fiona explicitly on dual-stack: "Log primarily in moon_baby; use OpenCLAW only as a backup if moon_baby feels off." Track this in Phase B notes.
- **Cost.** Keeping OpenCLAW warm through Phase D costs money. For a 2-person PoC on minimum-tier hosting, this is a rounding error. The cost of a failed hard cutover — Fiona's trust, Hale's time, the data gap — is not a rounding error.
- **OpenCLAW context migration is out of scope.** Fiona's historical OpenCLAW data is not migrated to the new events table. See ADR-0004 for that decision.

---

## Consequences

- OpenCLAW must stay deployed through Phase D (estimated: 3–6 weeks post-Sprint 2 completion).
- Phase B exit requires Fiona's explicit preference signal (≥5 of 7 days she chose moon_baby), not a date.
- Phase C should not begin if any Switchover Gate criterion is red. A red criterion at Phase C start means returning to Phase B.
- The switchover date (Phase D start) requires both founders' agreement documented in `onboarding/user-tracker.csv` — criterion 6.4.
