# Issue: RLS Not Enforced at DB Layer
**Priority:** Must fix before external alpha  
**Discovered:** 2026-05-15 during Sprint 1 RLS test  
**Repo:** https://github.com/halesoyster/Moon_baby  
**Branch:** main

---

## What the Problem Is

The schema has Row Level Security enabled on all user-data tables with policies like:

```sql
CREATE POLICY family_isolation ON families
    USING (family_id = current_setting('app.current_family_id')::uuid);
```

The app sets this session variable before every query via `set_rls_context()` in `api/middleware.py`:

```python
await conn.execute(
    "SELECT set_config('app.current_family_id', $1, TRUE)",
    family_id,
)
```

**This is not working.** The RLS policies are being silently bypassed.

---

## Root Cause

`asyncpg` connects via `SUPABASE_DB_URL` as the `postgres` user, which is a PostgreSQL superuser. Superusers have the `BYPASSRLS` attribute by default:

> "Superusers and roles with the BYPASSRLS attribute always bypass the row security system when accessing a table." — PostgreSQL docs

`set_config('app.current_family_id', ...)` only affects RLS enforcement for roles that are *subject* to RLS. For superusers, the variable is set but never evaluated — all rows are returned regardless.

**Confirmed by test:** `tests/test_rls.py` — Family A can query and see Family B's data when using the `postgres` connection.

---

## Current Risk

Family isolation is currently enforced **at the application layer only** — every query in `api/db.py` filters by `family_id` in the SQL `WHERE` clause. This works as long as:

- Every query in the app is written correctly
- No future developer accidentally omits the filter
- No bug introduces an unscoped query path

A single missing `WHERE family_id = $1` clause could leak one family's data to another. This is not acceptable before external alpha users are onboarded.

---

## What Needs to Be Built

### Option A — Dedicated app role (recommended)

Create a `moon_baby_app` role in Supabase without `BYPASSRLS`. The app connects as `postgres` (to authenticate), then immediately runs `SET ROLE moon_baby_app` before any queries. RLS will then be enforced.

**Steps:**

1. Run in Supabase SQL editor:
```sql
-- Create the app role
CREATE ROLE moon_baby_app NOLOGIN;

-- Grant table permissions
GRANT USAGE ON SCHEMA public TO moon_baby_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO moon_baby_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO moon_baby_app;

-- Confirm no BYPASSRLS (should already be the case for non-superuser roles)
-- SELECT rolbypassrls FROM pg_roles WHERE rolname = 'moon_baby_app';
-- Should return: f
```

2. Update `api/middleware.py` to set the role after the RLS context:
```python
async def set_rls_context(conn: asyncpg.Connection, family_id: str) -> None:
    await conn.execute(
        "SELECT set_config('app.current_family_id', $1, TRUE)", family_id
    )
    await conn.execute("SET LOCAL ROLE moon_baby_app")
```

3. Reset role at end of request (or rely on connection pool releasing the connection):
```python
await conn.execute("RESET ROLE")
```

4. Update `tests/test_rls.py` to use the role and confirm isolation passes.

### Option B — Supabase `authenticated` role

Supabase ships with a built-in `authenticated` role that does not have `BYPASSRLS`. Same pattern — `SET LOCAL ROLE authenticated` after connecting. Lower setup effort but couples the app to Supabase's auth model.

---

## Files to Touch

| File | Change |
|---|---|
| `api/middleware.py` | Add `SET LOCAL ROLE moon_baby_app` (or `authenticated`) after `set_config` |
| `api/db.py` | Add `RESET ROLE` after queries if needed; review `resolve_family()` which runs before RLS is set |
| `tests/test_rls.py` | Already written — should pass once role is set correctly |
| Supabase SQL editor | One-time role creation (Option A only) |

---

## Important: `resolve_family()` Runs Before RLS

In `api/db.py`, `resolve_family(chat_id, conn)` queries the `members` table to look up `family_id` from `chat_id` — and it runs **before** `set_rls_context()` is called (because we need the family_id to set the RLS context).

This is a chicken-and-egg problem. Solutions:

1. **Exempt `resolve_family` from RLS** — add a separate policy or use a service-role query just for this lookup. Since `chat_id` is unique and the query returns only the requesting user's own family, this is safe.
2. **Use Supabase SDK** for the initial lookup (which uses PostgREST and can handle this differently).
3. **Create a separate `SECURITY DEFINER` function** in Postgres that does the chat_id → family_id lookup and is callable by the app role.

Option 1 is simplest: add a permissive policy on `members` for the `chat_id` lookup only, scoped to the exact query used.

---

## Definition of Done

- [ ] `tests/test_rls.py` passes all 4 tests with no assertions failing
- [ ] `test_family_a_cannot_see_family_b` — 0 rows returned
- [ ] `test_family_b_cannot_see_family_a` — 0 rows returned  
- [ ] `test_unknown_family_id_returns_no_rows` — 0 rows returned
- [ ] `resolve_family()` still works (pre-RLS lookup not broken)
- [ ] No secrets or role credentials added to git
- [ ] Decision between Option A and Option B documented in this file
