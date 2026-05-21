# ADR-0001 — Vitamin D / K logging extends `events.event_type`

**Date:** 2026-05-20
**Sprint:** 2
**Status:** Accepted
**Migration:** [`data/migrations/003_events_supplement_type.sql`](../../data/migrations/003_events_supplement_type.sql)

---

## Context

Sprint 2 (§2d, §2e) introduces two daily-reminder detectors — `vitamin_d` and `vitamin_k` — that need a way to record when a supplement was given. The Sprint 2 brief surfaced this as Open Question #2:

> Add `event_type='supplement'` to the existing `events` table, or create a separate `supplement_log` table?

Two reasonable shapes:

**Option A — Extend `events`.** Add `'supplement'` to the existing `event_type` CHECK constraint. `parsed_data` JSONB carries `{kind: 'vitamin_d' | 'vitamin_k', dose?: ...}`.

**Option B — Separate `supplement_log` table.** New table, new RLS policy, new index strategy. Joins with `events` for the daily summary.

---

## Decision

**Adopt Option A: extend `events.event_type` to include `'supplement'`.**

---

## Rationale

1. **Unified timeline.** The daily summary newsletter (§6) aggregates by local-day window across feeds, sleep, diapers, and now supplements. A single table means one query, one ORDER BY, one RLS policy in the query path. Two tables means a UNION or a join — more code, more places to forget `set_rls_context`.
2. **Same shape as existing event types.** Supplements have a timestamp, a logged-by member, and a small set of attributes (`kind`, optional `dose`). That's exactly what `events` already models. Inventing a new table would duplicate the row-level structure without adding distinct fields.
3. **One RLS policy to audit.** The cross-family RLS test fixture already covers `events`. Adding `'supplement'` to the CHECK doesn't add a new table to test isolation on. Option B would.
4. **Cheaper migration.** One `ALTER TABLE ... DROP CONSTRAINT / ADD CONSTRAINT` vs. a full `CREATE TABLE` + RLS + index + policy.

---

## Trade-off (named, not silent)

Vitamin-specific queries — *"how many days did Fiona log vitamin D this month?"* — require filtering on `event_type = 'supplement' AND parsed_data->>'kind' = 'vitamin_d'`. That JSONB filter is slightly slower and less self-documenting than a dedicated `supplement_log.kind` column with a btree index. If supplement reporting becomes a heavy use case (e.g. a parent dashboard view that pivots by supplement type across months), we may regret the JSONB filter.

**Mitigation:** if/when supplement-specific reporting becomes a hot path, add a GIN index on `events.parsed_data` or a partial btree like `CREATE INDEX ... ON events ((parsed_data->>'kind')) WHERE event_type='supplement'`. Both are cheap additions that don't change the data model.

**Tripwire for revisiting this decision:** if Sprint 3+ adds more supplement types (probiotic, iron, gripe water, gas drops) or if a "supplement adherence" dashboard becomes a Beta deliverable, re-evaluate splitting into its own table. Until then, the unified timeline wins.

---

## Consequences

- `data/models.py` will need a `SupplementData` Pydantic model (Sprint 2 detector work) alongside `FeedData`, `SleepData`, `DiaperData`.
- `agent/system_prompt.py` may eventually need a line about supplement logging in the parsing-instructions section. Not in scope for Sprint 2.
- The daily-summary aggregation (§6) should explicitly aggregate `event_type='supplement'` separately so a parent who logged "Vitamin D" doesn't have it counted as a feed.

---

## Alternatives considered (and rejected)

- **Option B — `supplement_log` table.** Rejected for the reasons above. Re-evaluate per the tripwire.
- **Option C — overload `events.parsed_data` with a `tags` array, no new `event_type`.** Rejected: hides supplement logs from the type-based CHECK constraint and from the existing `idx_events_type_time` index, making queries less efficient and less safe.
