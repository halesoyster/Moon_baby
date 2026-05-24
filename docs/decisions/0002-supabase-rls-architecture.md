# ADR-0002 — Why Supabase + Row Level Security over alternatives

**Date:** 2026-05-24
**Sprint:** 2 (gate prep)
**Status:** Accepted

---

## Context

moon_baby is a multi-tenant application where data isolation between families is the primary security requirement. When choosing a database and access-control layer, three options were seriously considered:

**Option A — Supabase (managed Postgres) + Row Level Security**
Single database, RLS policies enforce family-scoped access at the Postgres level, `asyncpg` for async queries, `SUPABASE_SERVICE_KEY` for admin operations with an explicit `set_rls_context()` call before every query.

**Option B — Supabase (or plain Postgres) with application-level isolation only**
No RLS; every query manually includes `WHERE family_id = $1`. Trust is in the application code, not enforced by the database.

**Option C — One database per family**
Each family gets its own Postgres schema or Supabase project. Isolation is structural — cross-family queries are physically impossible.

---

## Decision

**Option A: Supabase + RLS.**

---

## Rationale

### Why Supabase over self-managed Postgres

1. **Managed backups.** Supabase runs point-in-time recovery (PITR) by default on paid plans. For a PoC tracking infant health data, "I can restore to 5 minutes before the bug" matters more than saving $20/month on a VPS.
2. **Built-in auth infrastructure.** Even though Sprint 2 uses a service key + Telegram identity (not Supabase Auth), the foundation is in place for Sprint 3 Google OAuth without a schema rewrite.
3. **Dashboard + SQL editor.** When Hale needs to manually inspect an event row or trigger an ad hoc query during debugging, the Supabase dashboard is meaningfully faster than a psql terminal session.
4. **asyncpg compatibility.** Supabase exposes a standard Postgres connection string; `asyncpg` connects directly, so no ORM or SDK lock-in on the Python side.

### Why RLS over application-level isolation (Option B)

1. **Defense in depth.** Application bugs happen. A missing `WHERE family_id = $1` in one query path doesn't become a cross-family data leak if RLS is enforced at the database layer. With Option B, a single missed clause is a GDPR-level incident.
2. **Testable as a property, not a convention.** `tests/test_rls.py` seeds two families, runs queries as Family A's role, and asserts Family B's rows are invisible. This test would pass for Option B only if every query happened to include the filter — a false green. With RLS, the test is actually testing the enforcement layer, not developer discipline.
3. **Audit clarity.** The architecture decision is expressible in one sentence: "The database enforces isolation; the application sets context." That sentence is reviewable by a security auditor without reading all the query code.

### Why not one-database-per-family (Option C)

1. **Operational overhead scales badly.** 5 families = 5 Supabase projects, 5 connection pools, 5 backup schedules, 5 upgrade cycles. At Alpha (2–5 families) this is manageable; at Beta (10+) it becomes a full-time infrastructure job.
2. **Cross-family analytics become impossible.** Aggregate queries across families (e.g. "what is the median feed gap across all families at 8 weeks?") require federated queries or ETL. RLS makes these possible from a single connection with an elevated role.
3. **Migration complexity.** Every schema change requires N migrations run against N projects. With one database, a migration is a single operation.

---

## Trade-offs (named)

- **RLS adds query overhead.** Postgres evaluates the policy predicate on every row access. For a 2-family PoC, this is unmeasurable. At 10,000+ families with millions of events, we would add partial indexes and review query plans. The threshold to revisit: if `EXPLAIN ANALYZE` shows RLS policy evaluation consuming > 10% of query time.
- **`set_rls_context()` is a convention, not a compile-time guarantee.** A developer who forgets to call it before a query will get the default (empty) family_id, which means queries return zero rows (not other families' rows) — a data availability bug rather than a security bug. This is acceptable. The architectural rule in `CLAUDE.md` makes it explicit: `set_rls_context()` is called before every query.
- **Service key must stay server-side.** Supabase's service key bypasses RLS entirely. If it leaks, isolation is gone. Mitigation: it is only in env vars, never in code, never logged, checked in 5.2 of the Switchover Gate.

---

## Consequences

- Every new table requires a RLS policy (`ENABLE ROW LEVEL SECURITY` + `CREATE POLICY family_isolation`).
- Every new query path in the API must call `set_rls_context()` before the first DB operation.
- `tests/test_rls.py` must be updated whenever a new table is added; this is a named CI gate requirement (criterion 1.3 of the Switchover Gate).
- The admin job pattern (daily_summary, observe_patterns) runs as the Postgres admin role (BYPASSRLS) and filters explicitly by family_id — documented in each job file's module docstring.
