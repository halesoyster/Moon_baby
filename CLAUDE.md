# moon_baby — Working Context

**You are working on moon_baby**, a voice-first baby tracking app for co-parents.
Voice memo (Wispr) → Telegram → moon_baby agent → Claude → parsed event → Supabase.

**Always read this file first.** It tells you where to find the rest of the truth.

---

## Project Identity

- **Repo:** `https://github.com/halesoyster/Moon_baby` (branch: `moon_baby`)
- **Workspace:** `~/Projects/moon_baby` (moved from `~/Documents/Claude/Projects/Baby app` on 2026-05-24 to escape macOS TCC restrictions on launchd jobs reading `~/Documents/`)
- **Stage:** Proof of Concept → Friends & Family Alpha
- **Founders:** Hale + Fiona (also the first family on the system)
- **Baby:** Goldie (DOB 2026-01-15) — *docs convention: "Goldie" is a stand-in name used throughout the public repo for privacy. The live Supabase row uses the real `baby_name`. The agent renders `families.baby_name` at runtime, so production messages always show the real name; docs, examples, and tests use "Goldie".*
- **Model for agent calls:** `claude-sonnet-4-6` (do not change without explicit sign-off)

---

## Active Sprint

**Sprint 3** — see [`docs/sprint3-brief.md`](docs/sprint3-brief.md) (rich version: [`docs/sprint3-brief.html`](docs/sprint3-brief.html)).

**Previous sprints.** Sprint 1 (FastAPI backend, Supabase + RLS, Telegram bot, agent loop, `feed_gap` detector) and Sprint 2 (Adaptive Memory v1, daily summary newsletter, `/memory` command, threshold evolution) are complete. Their briefs and retros are archived locally outside the repo (`~/Projects/moon_baby_local/docs-archive/`) — pull them in if you need historical context.

**Post–Sprint 2 milestone — Fiona Switchover Gate.** Sprint 2 ships into a parallel stack alongside OpenCLAW. The gate is the explicit checkpoint where the new stack is robust enough for Fiona to stop using OpenCLAW and start logging real, sustained usage on moon_baby. **Criteria + rollout plan: [`docs/fiona-switchover-gate.md`](docs/fiona-switchover-gate.md).** This gate is the working definition of "Alpha-ready at the founder-family level" — and it's how we know we're collecting trustworthy product feedback rather than testing in a vacuum.

---

## Strategic Frame — hold this on every decision

This project has two primary goals, and they sometimes pull in opposite directions. When a trade-off appears, name it.

**Goal 1 — Defensible portfolio product.** moon_baby ships on GitHub as a coherent, secure, well-architected codebase that a hiring manager can review in 90 seconds and a security reviewer can audit. Clean README, real test coverage, security model documented and tested, architecture decisions captured with their *why*.

**Goal 2 — Scale arc PoC → Alpha → Beta.**
- *PoC (now):* 2 users (Hale + Fiona — Fiona still on OpenCLAW until the gate clears)
- *Alpha:* 2–5 family units, invited by founders
- *Beta:* 10+ family units

These two goals don't conflict, but they want different things at different moments. Goal 1 wants thoroughness; Goal 2 wants shipping speed. **The reconciliation rule: every shortcut taken for speed gets named in a doc and put on the roadmap.** A documented trade-off reads as "informed decision" in a portfolio review. An undocumented one reads as "tech debt the candidate didn't notice."

---

## Where to Apply Extra Oversight

Hale has explicitly asked for vigilance in three areas. Flag these as you encounter them — don't wait to be asked.

1. **Security.** Anything that expands the attack surface (new prompts, new state machines, new data paths) gets a threat-model note in the relevant PR or sprint brief. See [`docs/security.md`](docs/security.md) for the existing model and pre-Alpha / pre-Beta checklists.
2. **UX design and interface.** Tone is load-bearing for this product. Layer 2 observation prompts, detector message phrasing, edit-flow ergonomics, and quiet-hours adherence all need active review before they hard-land in code. When the tone is uncertain, propose a micro-UI to tune it before shipping.
3. **Enterprise-level data architecture (the RDS layer).** Multi-tenant Postgres with RLS, migration strategy, connection-pooling pattern, backup/restore proof, audit-log retention, cross-family isolation testing. Hale is learning enterprise patterns through this project — when a decision affects long-term architecture, surface it explicitly with the trade-offs rather than just making it.

---

## Working Style — Staying in the Loop with Claude Code

Inspired by Thariq's HTML effectiveness post (see commits on `docs/sprint2-brief.html`). The working pattern:

- **HTML for richness, markdown for hand-off.** Specs, briefs, and reports increasingly produced as a pair: a markdown file Claude Code can ingest, and a richer HTML file Hale (and eventually Fiona, then teammates) can actually read and share. The Sprint 2 brief is the model.
- **Micro-UIs at decision points.** When a choice is fuzzy — detector thresholds, prompt tone, message phrasing, sequencing — build a throwaway HTML editor before writing the production code. Generate scaffolding generously; ship the 1% that matters.
- **Compute allocator framing.** Most of Claude's output is scaffolding to help Hale stay engaged, not production code. That's correct.

---

## Read These Before Acting

In rough priority order — read what's relevant to your task, not all of them.

| When you're working on... | Read |
|---|---|
| **Any new work** | [`docs/architecture.md`](docs/architecture.md) + this file |
| **Active sprint execution** | [`docs/sprint3-brief.md`](docs/sprint3-brief.md) |
| **Anything user-facing** | [`docs/product-brief.md`](docs/product-brief.md), [`docs/product-feedback.md`](docs/product-feedback.md) |
| **Memory / detectors** | [`docs/adaptive-memory.md`](docs/adaptive-memory.md) |
| **Security / auth / data** | [`docs/security.md`](docs/security.md) |
| **Tool/platform choices** | [`docs/platform-comparison.md`](docs/platform-comparison.md) |
| **Long-term direction** | [`docs/roadmap.md`](docs/roadmap.md) |
| **Schema questions** | [`data/schema.sql`](data/schema.sql) — source of truth |
| **Pydantic models** | [`data/models.py`](data/models.py) |
| **System prompt** | [`agent/system_prompt.py`](agent/system_prompt.py) |
| **Onboarding a user** | [`onboarding/checklist.md`](onboarding/checklist.md), [`scripts/provision_user.py`](scripts/provision_user.py). Member-level tracking lives in `~/Projects/moon_baby/docs-local/user-tracker.csv` (gitignored) — never in this repo. |

---

## Architectural Rules — Do Not Violate

1. **RLS always first.** Every DB query must be preceded by `set_rls_context(conn, family_id)` (sets `app.current_family_id`). No unscoped queries. No cross-family joins. Ever.
2. **`family_id` is the privacy boundary.** Not user_id, not member_id. Members belong to families; data lives at the family level.
3. **No free text in the system prompt.** Only structured, validated values from the `families` table reach the prompt. `family_memory` content is sanitized before injection. `agent_name` is the one exception (sanitized, rendered only in greetings).
4. **Safety anchor at the top of every system prompt.** Core identity + non-override clause comes before any user customization. See [`agent/system_prompt.py`](agent/system_prompt.py).
5. **Agent never touches the DB directly.** Agent returns text. The API layer parses, validates, and writes.
6. **Service key stays server-side.** Never expose `SUPABASE_SERVICE_KEY` to any client or log it.
7. **No writes to memory without parent confirmation.** Every `family_memory` mutation flows through `pending_memories` + Telegram confirmation + `audit_log`.
8. **Member → Family lookup is the only path to data.** Unknown `chat_id` → polite "you don't appear to be registered" reply, no data, no inference.
9. **No PII in the public repo.** Caregiver emails, Telegram `chat_id` values, `member_id` UUIDs, and the baby's real name **never** appear in tracked files, commit messages, PR descriptions, or any GitHub-visible artifact. The "Goldie" placeholder convention for the baby name generalises: operational tracking with real identifiers lives in `~/Projects/moon_baby/docs-local/` (gitignored). Hale's own founder email in legacy files is the one accepted exception — but no new disclosures of any caregiver beyond him. If you're about to write a commit message containing an email, a chat_id, or a UUID identifying a real person, stop and route the data to the local tracker instead.

---

## Codebase Conventions

- **Language:** Python 3.11+, async-first (FastAPI + asyncpg).
- **Tests:** Every detector + RLS policy needs a test. Cross-family isolation must be verified with a real two-family fixture.
- **Secrets:** `.env` locally (in `.gitignore`), env vars in prod. Never commit. See [`.env.example`](.env.example) for required names.
- **Migrations:** Schema lives in [`data/schema.sql`](data/schema.sql). Do not edit it without writing a migration. Sprint 2 may add `family_memory_archive`; that goes in a numbered migration file under `data/migrations/`.
- **Telegram replies:** Plain text or inline keyboards. No JSON. No technical formatting.
- **Quiet hours:** Configurable per detector (default 00:00–06:00). All proactive messages must respect them.

---

## Common Tasks & Where Things Live

| Task | Files |
|---|---|
| Add a new detector | `detectors/<name>.py` + register in `provision_user.py` seed list + add test in `tests/detectors/` |
| Change the agent's voice | [`agent/system_prompt.py`](agent/system_prompt.py) (`TONE_DESCRIPTIONS` or section copy) |
| Add a settings field | `data/schema.sql` (migration) → `data/models.py` (Pydantic) → `scripts/provision_user.py` (seed) → `agent/system_prompt.py` (render if relevant) |
| New scheduled job | `detectors/` if pattern detection, `jobs/` if newsletter/summary, `scheduled_reminders` table if user-configurable |
| Onboard a new family | `scripts/provision_user.py` |

---

## What's NOT Here Yet

- Newsletter generation (daily comes in Sprint 2; weekly in Sprint 3)
- Google OAuth per user (Sprint 3+)
- Self-serve onboarding (Sprint 3+)
- iOS / web UI — see [`docs/platform-comparison.md`](docs/platform-comparison.md). Lovable is on the table for Beta, frontend layer only.
- Parent-initiated memory writes (Sprint 3+)
- pgvector / semantic search (post-Beta)

---

## Founder Notes

- Hale prefers end-of-day summaries over real-time alerts; Fiona wants immediate notification on feed gaps > 2.5hr.
- Both: suppress all proactive messages 00:00–06:00.
- The `data_freshness` framing is the project's voice — the agent is a curious assistant, not a naggy app.

---

*Last updated: 2026-05-20 — when in doubt, reread `docs/architecture.md` and the active sprint brief.*
