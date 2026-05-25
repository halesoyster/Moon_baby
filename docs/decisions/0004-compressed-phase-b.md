# ADR-0004 — Compressed Phase B of the Fiona Switchover Gate

**Date:** 2026-05-25
**Sprint:** 2 → 3 transition
**Status:** Accepted
**Related:** [`docs/fiona-switchover-gate.md`](../fiona-switchover-gate.md), [`docs/decisions/0003-dual-stack-rollout.md`](0003-dual-stack-rollout.md)

---

## Context

The [Fiona Switchover Gate](../fiona-switchover-gate.md) defines 28 criteria across six categories that must clear before Fiona stops using OpenCLAW and joins moon_baby for sustained logging. The gate also defines a four-phase rollout (Phase A parallel founder testing → Phase B Fiona dual-stack → Phase C Fiona-only → Phase D full cutover).

**Eleven of the 28 criteria are time-based** — they require multi-day or multi-week observation windows that cannot be compressed:

| # | Criterion | Window |
|---|---|---|
| 1.1 | Webhook ≥99% success | 7 consecutive days |
| 1.2 | Zero silent failures (50-msg audit) | accumulates with use |
| 2.1 | Hale logs all 3 event types daily | 7 consecutive days |
| 2.4 | Tone consistency across ≥20 interactions | accumulates with use |
| 3.1 | ≥2 detectors fired + ≥1 memory saved | requires natural detector firings |
| 3.3 | Layer 2 observation proposed | weekly job — first run pending |
| 3.4 | Daily summary accurate 3 consecutive days | 3 days |
| 3.5 | Quiet hours respected 7 nights | 7 nights |
| 5.3 | `audit_log` covers every transition for 7-day window | 7 days |
| 6.1 | Hale uses new stack daily for 7+ days | 7 days |
| 6.2 | Hale prefers new stack for 2+ weeks | 14 days |

The strict reading of the gate is that Phase B (Fiona dual-stack) cannot begin until criteria 6.1 and 6.2 are green — which means **a minimum 14-day delay before Fiona can be provisioned**, plus another 7 days of dual-stack before Phase C.

This conflicts with the project's other commitments:

1. **Sprint 3 is gated on Phase B opening.** The [Sprint 3 brief](../sprint3-brief.md) names the prerequisite explicitly: *"Sprint 2 ships AND the Fiona Switchover Gate clears (at minimum through Phase B)."* If Phase B is delayed 14 days, Sprint 3 starts no sooner than ~2026-06-08.
2. **The signal we actually need is from co-parenting.** Hale-only feedback is not what moon_baby is being built to validate. The whole point of the gate is to *unlock* Fiona's signal, not to gold-plate Hale's solo experience.
3. **Sprint 2 has shipped a workable stack.** Integration tests (criterion 1.5) and the cross-family RLS test (5.1) are both green. Secrets hygiene (5.2) and the rollback procedure (6.3) are green. The structural reliability of the stack is verifiable today.

The time-based criteria are not unimportant — they're checks against drift, regression, and operator fatigue. But applying them as strict prerequisites at N=2 founder family conflates *coverage* with *confidence*.

---

## Decision

**Compress Phase B by waiving the eleven time-based criteria as strict prerequisites.** Move Fiona to dual-stack on 2026-05-25 (today) rather than waiting for the time windows to accumulate. Sprint 3 code work begins in parallel; Sprint 3's *exit criterion* (first non-founder family invited through the new flow) still gates on Phase B converting to Phase C as documented.

Each waived criterion is reclassified from a **prerequisite** to a **monitoring target**: it still must be observed and verified, but failing to meet it does not block Phase B opening. If any waived criterion is missed during dual-stack (e.g., quiet hours are violated, a silent failure occurs), the standing tripwire applies (below).

### What stays in force

- All **non-time-based criteria** remain hard gates: 1.3 (migrations + CI), 1.4 (backup restore), 2.2 (parsing accuracy), 2.3 (clarifying-question flow), 2.5 (memory injection demonstration), 3.2 (Edit flow used), 4.1 (zero embarrassing messages), 4.2 (no false-positive mutes), 4.3 (Fiona first-impression positive), 4.4 (Fiona provisioned), 4.5 (voice consistency), 5.4 (injection logging), 5.5 (no service-key leakage), 6.3 (rollback documented), 6.4 (both founders agree).
- The **rollback playbook** ([`docs/rollback.md`](../rollback.md)) is the safety net. Its 60-minute SLA is the actual risk bound, not the gate's time-based criteria.
- The **gate document itself** is not edited. This ADR explicitly modifies application — the gate doc remains the canonical spec. Future onboarding (Alpha families) should default to the strict gate; this compression is a one-time founder-family exception.

### Tripwire — when compression is revoked

If **any** of the following occur during compressed Phase B, the compression is voided and the strict gate resumes:

1. **Any embarrassing message** reaches Fiona (criterion 4.1). Full Phase B restart from day zero. Rollback per [`docs/rollback.md`](../rollback.md) if the issue is structural.
2. **A silent failure** observed in webhook delivery (criterion 1.2). Same rule.
3. **A quiet-hours violation** (criterion 3.5). Same rule.
4. **A daily summary with wrong numbers** delivered (criterion 3.4). Same rule.
5. **Fiona explicitly asks to revert to OpenCLAW** at any point. Compression voided regardless of underlying cause.

The tripwire is intentionally tight — the compression's logic is "we trust the structural tests; if the structure isn't actually trustworthy, that surfaces fast and we revert fast."

---

## Rationale

1. **Goal 2 (PoC → Alpha arc) is currently bottlenecked on signal, not on safety.** The gate's strict reading optimizes for safety at the cost of signal. At N=2 family with a documented rollback procedure, the cost of a regression is bounded (1 hour to recover); the cost of waiting two weeks for signal is a sprint cycle of unvalidated assumptions.
2. **The portfolio frame benefits more from a documented exception than from a slipped sprint.** Goal 1 (defensible portfolio product) is served by *naming* the trade-off, not by holding the line dogmatically. A documented compression with a tripwire reads as "engineer made a judgment call and documented it"; a 14-day delay with no record reads as "schedule slipped."
3. **The structural checks already passed.** RLS isolation, integration test suite, audit-log integrity, rollback playbook — these are the load-bearing safety properties. Time-based criteria validate operational *stability*, which is a real concern, but a less acute one at N=2.
4. **Fiona's signal is the actual product validation.** Every day she stays on OpenCLAW is a day moon_baby is collecting feedback from a single user. The compression doesn't shortcut quality; it shortcuts the *waiting period* before quality can be measured against two parents instead of one.
5. **The tripwire is the real safety mechanism.** If the compression is wrong, we find out within hours, not weeks. Phase B dual-stack means OpenCLAW is still warm for Fiona — falling back is one Telegram message away.

---

## Consequences

**Positive:**
- Sprint 3 execution can begin today (2026-05-25) instead of ~2026-06-08.
- Co-parenting signal starts flowing immediately. Tone inconsistencies between Hale's and Fiona's chats, attribution problems, and multi-caregiver memory interactions become visible during Sprint 3 development, not after.
- The waived criteria continue to be tracked in [`onboarding/switchover-tracker.csv`](../../onboarding/switchover-tracker.csv) (status `yellow` with `notes="waived per ADR-0004; monitoring target"`), so the portfolio paper trail is preserved.

**Negative / accepted risks:**
- A regression that would have surfaced during the strict 7-day Hale-only window may now surface with Fiona in the chat. The rollback playbook bounds the blast radius; the tripwire converts any such regression into immediate Phase B restart.
- The "we set criteria, hit them, cut over" portfolio story becomes "we set criteria, observed which were structural vs. observational, compressed the observational ones with a documented tripwire." Arguably a *better* engineering story, but only if this ADR exists and the tripwire is honored.
- Future families onboarding to Alpha should not inherit this compression as a default. The strict gate remains the canonical spec; only the founder family operates under compressed Phase B. A note to that effect lives in [`docs/fiona-switchover-gate.md`](../fiona-switchover-gate.md) (added in the same PR as this ADR).

---

## Implementation

This ADR is accompanied by:

1. **`scripts/add_member.py`** — provisioning script that inserts Fiona into the existing founder family. Bridge tool until Sprint 3's `invite_member.py` ships.
2. **`onboarding/switchover-tracker.csv`** — eleven waived criteria flipped from `red` to `yellow` with `notes="waived per ADR-0004; monitoring target"`. Criterion 4.4 (Fiona provisioned + ≥3 events in parallel) flips to `green` once Fiona logs her first three events.
3. **`onboarding/user-tracker.csv`** — Fiona's row added with `notes="Phase B compressed per ADR-0004"`.

Sprint 3 code work (`invitations` table, `/start <code>` handler, weekly newsletter) proceeds on a separate branch in parallel.

---

## When to revisit

- **At the close of Phase B** (2026-06-01, if no tripwire fires). Update the switchover-tracker — waived criteria that have accumulated evidence during dual-stack can flip to `green`; any still-unverified ones get either a verification plan or an explicit acceptance.
- **At the start of any future Alpha onboarding.** Confirm explicitly that the strict gate applies; do not inherit this compression. Update [`docs/fiona-switchover-gate.md`](../fiona-switchover-gate.md) if the lesson generalizes (e.g., "for founder families, structural criteria + tripwire are sufficient; for Alpha families, full time-based criteria apply").
- **If the tripwire fires.** Write an incident note under `incidents/`, treat the compression as voided, and re-run strict Phase A before any second attempt at Phase B.
