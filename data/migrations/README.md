# moon_baby — Migrations

This directory holds the numbered, append-only change log for the moon_baby Postgres schema. `../schema.sql` is the source of truth for what the database **currently is**; this directory is the source of truth for how it **got there**.

---

## Conventions

- **One change per file.** Filename: `NNNN_short_description.sql` where `NNNN` is a zero-padded, monotonically increasing integer (`0001`, `0002`, …). No gaps. No renumbering.
- **Forward-only for now.** No down-migrations. If a migration is wrong, write a new one that fixes it. (Reasoning: pre-Alpha, with one production family, the rollback cost of forward-only is lower than the cognitive cost of maintaining reversible pairs.)
- **Idempotent where reasonable.** Use `IF NOT EXISTS` / `IF EXISTS` so re-running a migration against an environment that already has it is a no-op, not an error.
- **Document the why.** Every file opens with a comment block: purpose, sprint, security implications if any, named trade-offs. The SQL itself is the small part.
- **Keep `schema.sql` in sync.** When a migration lands, update `../schema.sql` in the same commit to reflect the post-migration state. Reviewers should be able to read `schema.sql` and know what the DB looks like today.

---

## Running migrations

There is **no migration framework** yet (deliberate Sprint 2 trade-off — see [roadmap](../../docs/roadmap.md) "Before Private Beta"). For now, migrations are run by hand against Supabase by the project owner:

```bash
# From the Supabase SQL editor, or:
psql "$SUPABASE_DB_URL" -f data/migrations/002_add_family_timezone.sql
```

The commit that introduces a migration **must** include in its message the exact `psql` command used, the environment it was run against (Supabase dev / Supabase prod), and the timestamp. This is the paper trail until a framework lands.

---

## When to upgrade to a framework

Adopt Alembic (Python-native, integrates with SQLAlchemy/asyncpg) or sqitch (DB-native, no ORM dependency) before the **Private Beta** stage. The cutover criteria:

1. More than one environment to keep in sync (currently just Supabase prod).
2. More than one engineer running migrations.
3. A migration that needs a down path (e.g. a destructive change behind a flag).

Until any of those is true, the cost of the framework exceeds the benefit. This is documented as a follow-up in [`../../docs/roadmap.md`](../../docs/roadmap.md).

---

## Migration index

| # | File | Sprint | Purpose |
|---|---|---|---|
| 001 | [`001_app_role.sql`](001_app_role.sql) | 1 | `moon_baby_app` Postgres role (no BYPASSRLS) + `resolve_family_by_chat_id` SECURITY DEFINER fn |
| 002 | [`002_add_family_timezone.sql`](002_add_family_timezone.sql) | 2 | `families.timezone` (IANA) for quiet-hours + scheduled detectors |
| 003 | [`003_events_supplement_type.sql`](003_events_supplement_type.sql) | 2 | Extend `events.event_type` CHECK to include `'supplement'` (vitamin D/K logging) |
| 004 | [`004_member_edit_state.sql`](004_member_edit_state.sql) | 2 | `members.pending_edit_id` + `pending_edit_started_at` for the Edit-flow state machine |
| 005 | [`005_family_memory_archive.sql`](005_family_memory_archive.sql) | 2 | New `family_memory_archive` table + RLS for the 50-entry threshold archival |
| 006 | [`006_audit_log_rls.sql`](006_audit_log_rls.sql) | 2 | Add RLS policy to `audit_log` so `moon_baby_app` can write/read its own family's rows |
| 007 | [`007_newsletter_email.sql`](007_newsletter_email.sql) | 2.5 | `members.email` + `families.newsletter_channel` for email-based newsletter delivery (ADR-0006) |
| 008 | [`008_family_daily_detail.sql`](008_family_daily_detail.sql) | 2.5 | `families.daily_detail` (brief \| detailed) — per-family toggle for the daily-summary depth |
