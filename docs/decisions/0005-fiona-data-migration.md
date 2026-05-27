# ADR-0005 — Fiona Onboarding: Fresh-Start vs. Data Migration

**Date:** 2026-05-26
**Sprint:** 2 → 3 transition (Phase B)
**Status:** Accepted
**Related:** [`docs/fiona-switchover-gate.md`](../fiona-switchover-gate.md), [`docs/decisions/0004-compressed-phase-b.md`](0004-compressed-phase-b.md)

---

## Context

Fiona has been tracking feeds, sleep, and diapers in OpenCLAW for several months. When she transitions to moon_baby (Phase B, beginning 2026-05-25), two questions arise:

1. **Data migration** — do we import her OpenCLAW event history into the new `events` table, or does she start fresh?
2. **Preferences** — does Fiona configure her own `persona_tone`, `preferred_sources`, and `alert_threshold_hours`, or do we default her to Hale's settings?

These are one-time setup decisions; revisiting them after Phase B starts is expensive.

---

## Decision

### 1. Fresh-start on event history

**Do not migrate Fiona's OpenCLAW event history.** Fiona begins moon_baby with an empty `events` table.

### 2. Default to Hale's preferences; update during Phase B

Fiona's family row is seeded with Hale's current settings. During Phase B onboarding, Hale (or Fiona directly) updates any preferences that differ. No blocking onboarding step required.

---

## Rationale

### On data migration

OpenCLAW stored events as unstructured free text without a consistent schema. Reconstructing typed `event_type`, `parsed_data`, and `event_timestamp` fields from that history would require:

- A one-off extraction script that handles OpenCLAW's format
- Manual review of each reconstructed event for accuracy
- Handling of ambiguous or malformed entries (common in voice-logged data)

The signal value of historical data is low at this stage — moon_baby's detectors and weekly newsletter operate on rolling windows (typically 7–30 days). Historical data from before the Phase B start date adds noise to those windows without improving the patterns the agent is learning.

The cleaner alternative — starting fresh and letting patterns accumulate organically — produces a higher-quality `family_memory` baseline within 2–4 weeks. The tradeoff is an initial "blank slate" period where the agent has less context, but this is explicitly acceptable at the PoC → Alpha stage.

### On preferences

Fiona and Hale are co-parenting the same baby. Their preference divergences (if any) are minor at this stage. Defaulting to Hale's settings avoids an onboarding friction point (a second round of provisioning questions) while keeping all preferences editable. Any mismatches surface naturally during Phase B and can be corrected before Phase C.

---

## Consequences

**Positive:**
- No migration script to write, test, or maintain.
- No risk of malformed historical data corrupting the `events` table or biasing detectors.
- Clean audit trail — every `events` row Fiona generates on moon_baby is real, structured, and agent-parsed.
- `family_memory` builds from verified patterns, not reconstructed history.

**Negative / accepted:**
- The agent has no context on Fiona's pre-Phase B patterns. It will re-learn her feeding rhythm from scratch. Expected learning window: 1–2 weeks of normal usage before the agent's observations become noticeably contextual.
- If Fiona's preferences differ significantly from Hale's (tone, alert threshold), Phase B interactions may feel slightly miscalibrated until corrected. The friction is low — any preference update flows through `provision_user.py` or a future settings command.

---

## Implementation

- Fiona provisioned via `scripts/add_member.py` on 2026-05-25, joining Hale's existing family row.
- No migration script created. OpenCLAW history archived locally (not imported).
- Fiona's preferences default to the family row values set during Hale's initial provisioning.
- Phase B onboarding check: Hale confirms with Fiona that the persona tone and alert threshold feel right within the first week.
