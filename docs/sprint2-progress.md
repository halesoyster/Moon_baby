# moon_baby — Sprint 2 Progress Log

Running log of Sprint 2 work, organized by session. Append new entries at
the top so the latest work is always visible. Each entry is self-contained
enough to be useful context dropped into a fresh Cowork or Claude Code
session.

---

## 2026-05-20 — Schema migrations 002–005, branch hygiene, repo-sprawl diagnosis

**Branch:** `sprint-2-adaptive-memory` (off `main`)
**Sprint 2 items closed:** `families.timezone` column (full); schema halves
of edit-state, supplement type, and `family_memory_archive` (behavior halves
ship with §1, §2, §3, §5)

### What shipped

**1. Four migrations applied to live Supabase.**

Schema groundwork for Sprint 2's deliverables, ordered to match Sprint 1's
existing `001_app_role.sql` numbering convention:

- `002_add_family_timezone.sql` — IANA tz string on `families`; backfills
  the founder family with `'America/Denver'`. Quiet-hours evaluation and
  scheduled-detector firing both depend on this.
- `003_events_supplement_type.sql` — extends the `events.event_type` CHECK
  constraint to include `'supplement'` (vitamin D / vitamin K logging).
  See ADR-0001 for the "extend events vs. parallel table" rationale.
- `004_member_edit_state.sql` — `pending_edit_id` + `pending_edit_started_at`
  on `members` for the Sprint 2 §3 Edit-flow state machine. Threat-model
  note in the migration header; regression test lands with §3 code.
- `005_family_memory_archive.sql` — new table + RLS policy for the 50-entry
  archival flow (Sprint 2 §5b). Cross-family RLS test fixture must be
  extended to this table when §5 lands.

All four ran cleanly via the Supabase SQL editor and were verified with
`information_schema` queries.

**2. ADR-0001 — supplement event_type.**

`docs/decisions/0001-supplement-event-type.md` documents the choice to
extend `events.event_type` instead of creating a `supplement_log` table:
unified timeline for the daily summary, single RLS policy, fewer joins.
Named trade-off: vitamin-specific queries need a `parsed_data->>'kind'`
JSONB filter; tripwire is "split into its own table when supplement
reporting becomes a hot path."

**3. `data/schema.sql` updated to post-migration state.**

Header bumped to v0.3.0; inline edits reflect the four new migrations.
Main's appended RLS role + `resolve_family_by_chat_id` blocks merged
cleanly (no textual overlap with the new inline edits). Source of truth
for what the live DB looks like today; migrations are the canonical
how-it-got-there.

**4. `.gitignore` now excludes `.claude/`.**

Local agent state (worktrees, settings) was untracked but visible to
GHD. One bad commit-all would have ingested two worktree directories
into the main repo. Closed before it could happen.

**5. New `sprint-2-adaptive-memory` branch off `main`.**

`moon_baby` (the prior planning branch) was stale — main is where Sprint 1
shipped and where Render pulls from. Created a local `main` tracking
`origin/main`, then branched `sprint-2-adaptive-memory` from it. All
Sprint 2 work lands on this branch and PRs back to `main`.

**6. Migration framework adoption added to roadmap.**

`docs/roadmap.md` "Before Private Beta" picks up a follow-up: adopt
Alembic or sqitch. Cutover criteria: >1 environment to sync, >1 engineer
running migrations, or a migration needing a down path. Until then,
hand-run SQL is fine at N=1 family.

**7. CLAUDE.md baby_name convention noted.**

The live `families.baby_name` is "Rowan" (real); docs and examples use
"Goldie" as a stand-in for the public portfolio repo. The agent renders
`families.baby_name` at runtime, so production messages always show the
real name; only docs use the stand-in.

### Files touched

| File | Change |
|---|---|
| `data/migrations/002_add_family_timezone.sql` | New — adds `families.timezone` |
| `data/migrations/003_events_supplement_type.sql` | New — extends `events.event_type` CHECK |
| `data/migrations/004_member_edit_state.sql` | New — `members.pending_edit_*` columns |
| `data/migrations/005_family_memory_archive.sql` | New — archive table + RLS policy |
| `data/migrations/README.md` | New — numbering convention, run-once-against-Supabase, framework-adoption cutover criteria, full migration index |
| `data/schema.sql` | Updated inline (timezone, supplement, pending_edit_*, archive table) + deferred FK ALTER for the members→pending_memories edit-state link |
| `docs/decisions/0001-supplement-event-type.md` | New ADR — supplement event_type rationale + tripwire |
| `docs/roadmap.md` | Added migration-framework adoption to "Before Private Beta" |
| `.gitignore` | Added `.claude/` so agent state never accidentally commits |
| `CLAUDE.md` | Goldie / Rowan docs convention note |

### Decisions worth remembering

- **Schema migrations numbered to match Sprint 1's convention.** Sprint 1
  shipped `001_app_role.sql` with 3-digit numbering; Sprint 2 picks up at
  002. No 4-digit / 3-digit split.
- **`data/schema.sql` stays the source of truth for "what the DB is."**
  Migrations are the source of truth for "how it got there." Both update
  in the same commit.
- **No migration framework yet.** Named tech debt; on the roadmap with
  explicit cutover criteria. Forward-only for now (no down-migrations) —
  pre-Alpha, with one family, rollback cost is lower than the cognitive
  cost of maintaining reversible pairs.
- **Branch protocol: I commit, you push.** I (the agent) never run
  `git push` — that's Hale's action in GHD after reviewing the diff. The
  structural prevention of the previous "straight to main" incident.

### Loose ends

- **Worktree + stale clone cleanup.** `.claude/worktrees/admiring-jemison-8c21c9`
  and `.claude/worktrees/jolly-babbage-f3fda2` are nested in the active
  workspace; `~/Documents/GitHub/Moon_baby/` is a stale standalone clone
  GHD knew about. None blocking; address as a separate cleanup pass after
  §1 lands. The admiring-jemison worktree has 3 uncommitted files (one
  was an earlier version of this sprint2-progress.md — preserved here).
- **CLAUDE.md says `branch: moon_baby`.** Stale. Should be updated to
  `main` (or `sprint-2-adaptive-memory` during active sprint work) once
  this PR merges. Filing as a small CLAUDE.md follow-up at end of Sprint 2.
- **DoD partials in `docs/sprint2-brief.md`:** the edit-state and
  `family_memory_archive` boxes are *half* true (schema done; behavior
  pending). Only the `families.timezone` box is fully ticked. The other
  two flip to ticked when their respective sections (§3, §5) land.
- **ENCRYPTION_KEY still ungenerated.** Carry-over from Sprint 1; not
  needed until Google OAuth work begins.

### Lessons (for next time)

- **Diagnose repo state from the filesystem, not from GHD's UI alone.**
  GHD was pointed at a stale clone *and* at a worktree, neither of which
  was the active workspace my terminal was in. Three working trees + one
  standalone clone = four places that look like "the repo." `git worktree
  list` and `.git/HEAD` are the ground truth.
- **Always create a local `main` tracking `origin/main`.** Without one,
  GHD will label whatever local branch happens to match `origin/HEAD`'s
  commit as "the default branch in your repository" — even if it's a
  Claude harness-generated branch with a meaningless name. Confusing.
- **Verify GHD's repo selection before any branch-level operation.** The
  Repository dropdown and the path it points at are easy to skim past;
  worth a deliberate glance before clicking "Switch Branch" or "Create
  Branch."
- **Adding `.claude/` to `.gitignore` should be a Sprint 1 housekeeping
  default for any project that runs Claude Code with worktrees.** Filing
  to project setup notes.

### Sprint 2 candidates still open

(carried from Sprint 1 retro + 2026-05-15 entry, plus new from today)

**Carried:**
- Fiona provisioning (when ready — gated on the Fiona Switchover Gate)
- OpenAI Whisper vs whisper-cli accuracy benchmarking
- UX improvements flagged during testing
- Clarifying questions flow (agent asks for missing fields)
- Additional detectors beyond `feed_gap` ← Sprint 2 §2 covers this
- Smoke test post-deploy (verified 2026-05-15)
- Local clone consolidation (still owed)

**New from today:**
- Worktree cleanup (the two `.claude/worktrees/*` directories)
- `CLAUDE.md` working-branch update once Sprint 2 lands on main
- `tests/test_rls.py` extension to cover `family_memory_archive` (deferred to §5 per the cross-family RLS test commitment)

### Next session — §1

Detector base class + `feed_gap` refactor + `rls_session` async context
manager + APScheduler choice documented in `detectors/README.md`. The
`rls_session` wrapper needs to include all three of: transaction open,
`set_config('app.current_family_id', ...)`, and `SET LOCAL ROLE
moon_baby_app` — per the load-bearing transaction pattern in
`docs/issues/rls-enforcement.md`.

---

## 2026-05-15 — RLS enforcement, Keychain workflow, repo cleanup

**Commit:** [b6d7c131](https://github.com/halesoyster/Moon_baby/commit/b6d7c131daf0aea59d651dc127c5d78e19de1ada) (direct to `main` — see "Lessons" below)
**Sprint 2 items closed:** RLS cross-family isolation test

### What shipped

**1. RLS enforced at the Postgres layer.**

Sprint 1 left an open security gap: RLS policies existed on every
user-data table, but the app connected as `postgres` (BYPASSRLS), so the
policies were silently bypassed. Family isolation was being enforced at
the application layer only — a single missing `WHERE family_id = …` in
any query could have leaked cross-family data.

Fix shape:
- New `moon_baby_app` Postgres role with no BYPASSRLS.
- `api/middleware.set_rls_context()` does `SET LOCAL ROLE moon_baby_app`
  after `set_config('app.current_family_id', ...)`.
- Both webhook DB blocks (`api/main.py`) wrapped in
  `async with conn.transaction()` — `SET LOCAL` and `set_config(..., TRUE)`
  only persist inside a tx, so this is load-bearing.
- `resolve_family()` goes through a new `SECURITY DEFINER` Postgres
  function `resolve_family_by_chat_id`. This is the only sanctioned RLS
  bypass — required because the chat_id → family_id lookup must happen
  *before* the RLS context is set.
- On Supabase, `postgres` is not a true superuser, so an explicit
  `GRANT moon_baby_app TO postgres` is needed for `SET ROLE` to work.

All 4 tests in `tests/test_rls.py` pass against live Supabase. Migration
captured in `data/migrations/001_app_role.sql` (idempotent).

**2. Keychain-based local secrets workflow.**

`.env` files are no longer kept on disk for local dev. Pattern:
- `scripts/setup_keychain.sh` — one-time migration of `.env` values into
  macOS Keychain under account `moon_baby`.
- `scripts/load_env.sh` — sourceable script that reads each var listed
  in `.env.example` from Keychain and exports it. Run once per shell.

Production (Render) is unaffected — env vars are injected by the platform.

**3. Repo cleanup — branch case-collision resolved.**

The remote had both `Moon_baby` (capital M, stale, from PR #1) and
`moon_baby` (lowercase, active dev branch). macOS's case-insensitive
filesystem can't store both as separate refs — GitHub Desktop refused to
pull, and terminal git was silently overwriting one with the other on
fetch. Resolved by deleting the stale `Moon_baby` branch on the remote
(the commit it pointed to is still reachable through `main`'s merge
history). Fixes the "unrelated histories" issue flagged in the Sprint 1
retro's Technical Debt section.

**4. README setup section rewritten.**

Documents the venv workflow + Keychain workflow. Replaces the
"Full setup guide coming during Alpha" placeholder.

### Files touched

| File | Change |
|---|---|
| `data/schema.sql` | Appended `moon_baby_app` role + `resolve_family_by_chat_id` function |
| `data/migrations/001_app_role.sql` | New — idempotent migration for existing Supabase DBs |
| `api/middleware.py` | Adds `SET LOCAL ROLE moon_baby_app` after `set_config` |
| `api/db.py` | `resolve_family()` calls the SECURITY DEFINER function |
| `api/main.py` | Both DB blocks wrapped in `conn.transaction()` |
| `tests/test_rls.py` | Tests now run inside transactions, use the app role |
| `docs/issues/rls-enforcement.md` | Decision documented, DoD checkboxes updated |
| `scripts/setup_keychain.sh` | New — `.env` → Keychain migration |
| `scripts/load_env.sh` | New — Keychain → env sourceable loader |
| `requirements-dev.txt` | New — pytest + pytest-asyncio |
| `README.md` | New "Getting Started" content (venv + Keychain + tests) |

### Decisions worth remembering

- **Option A (dedicated `moon_baby_app` role) over Option B (Supabase's
  built-in `authenticated`).** Decouples us from Supabase's auth model;
  travels if we ever leave Supabase.
- **`SECURITY DEFINER` function for the pre-RLS lookup** over a clever
  policy. One auditable, narrowly-scoped bypass beats policy logic
  that's easy to misread.
- **Transactions are now load-bearing.** Any new DB block in the request
  path *must* run inside `async with conn.transaction()`, then call
  `set_rls_context()`. The previous `set_config(..., TRUE)` was also
  silently broken (transaction-local in autocommit mode) — RLS only
  appeared to "work" because superuser bypassed it.
- **Admin paths intentionally still run as `postgres`:**
  `detectors/feed_gap.py` (cross-family scan) and
  `scripts/provision_user.py` (onboarding). Documented in code.

### Loose ends

- ~~**Smoke test live webhook end-to-end.**~~ ✅ **Verified 2026-05-15** —
  Luna replied to a voice note over Telegram, confirming the full request
  path (transcribe → `resolve_family` via SECURITY DEFINER → `SET LOCAL
  ROLE moon_baby_app` → Claude → reply) works under the new role. RLS
  issue is now fully closed.
- **`ENCRYPTION_KEY` not yet generated.** Skipped during Keychain
  migration because the `.env` had an empty value. Generate when Google
  OAuth work begins:
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
  then `security add-generic-password -a moon_baby -s ENCRYPTION_KEY -w "<key>" -U`.
- **Delete local `.env` files** in both worktrees now that Keychain is
  the source of truth.
- **Consolidate to one local clone.** There are currently two:
  `~/Documents/Claude/Projects/Baby app/` (active) and
  `~/Documents/GitHub/Moon_baby/` (stale, no `.gitignore`, missing
  `api/` and `tests/`). Repoint GitHub Desktop at the Claude clone and
  delete the stale one.

### Lessons (for next time)

- **The "PR via GitHub Desktop" rep didn't quite happen.** Commit landed
  directly on `main` instead of through a feature branch + PR. Most
  likely Desktop attached to one location while the worktree's branch
  lived in another, and the commit hit whatever was "current" in
  Desktop's view. For next change, the protocol is:
  1. In GitHub Desktop (pointed at the Claude clone), **Current Branch
     → New Branch** based on `main` — name it `feat/something`.
  2. Do the work in that branch's checkout (tell Claude Code to work
     directly there, no worktree).
  3. Commit in Desktop, push, click "Create Pull Request" → submit on
     github.com.
  4. Self-review the diff, merge, delete branch.
- **Worktrees and GitHub Desktop together are confusing.** Until the
  workflow is well-established, prefer plain branches in the main
  checkout for tasks that will go through GitHub Desktop.

### Sprint 2 candidates still open

(from Sprint 1 retro)
- Fiona provisioning (when ready)
- OpenAI Whisper vs whisper-cli accuracy benchmarking
- UX improvements flagged during testing
- Clarifying questions flow (agent asks for missing fields)
- Additional detectors beyond `feed_gap`

(new from today)
- Smoke test post-deploy (above)
- Local clone consolidation (above)
