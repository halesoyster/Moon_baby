# moon_baby — Claude Code Handoff Prompt for Sprint 2

**Purpose:** A ready-to-paste opening prompt for Claude Code to begin Sprint 2 work. Copy the block in the *"Paste this"* section into Claude Code as your first message in a new session.

**Project root:** `~/Documents/Claude/Projects/Baby app`
**Last updated:** 2026-05-20

---

## How to use this

1. Open Claude Code in the project root (`cd ~/Documents/Claude/Projects/Baby\ app && claude`).
2. Paste the block below as your first message.
3. Claude Code will read `CLAUDE.md`, then `docs/sprint2-brief.md`, then start working in the sequenced order.
4. You stay in the loop by reviewing PRs, watching for the explicit oversight prompts (see below), and pulling up the relevant micro-UIs (`docs/tone-studio.html`, threshold tuner in `docs/sprint2-brief.html`) at decision points.

---

## Paste this

```
You are working on moon_baby, a voice-first baby tracking app for co-parents.

Before you do anything else:
1. Read CLAUDE.md in the project root. It's the working context. Follow its rules exactly.
2. Read docs/sprint2-brief.md. That's the spec you're implementing.
3. Skim docs/architecture.md and docs/security.md for the patterns. Don't violate them.

Sprint 2 builds Adaptive Memory v1 — full detector library, Edit flow, agent-observed
patterns, daily summary newsletter, /memory command, archival, and threshold evolution.
The Definition of Done is in docs/sprint2-brief.md and tracked interactively in
docs/sprint2-brief.html.

Build in the sequence specified in the brief (sections 1 → 9). Each step unblocks the
next. Do not skip ahead.

Three things I (Hale) want explicit oversight on. Pause and surface a summary before
landing code in any of these areas:

  1. SECURITY. New attack surfaces this sprint: the Layer 2 observation prompt, the
     Edit-flow state machine on members.pending_edit_id, and the /memory command.
     Before each of these ships, write a short threat-model note and add a regression
     test that proves the boundary holds. The cross-family RLS test must be extended
     to every new table (family_memory_archive included). Surface a summary to me
     before merging anything that touches these areas.

  2. UX / TONE. Three places where tone is load-bearing: (a) the Layer 2 observation
     proposals — DO NOT hardcode the tone until I've signed off using
     docs/tone-studio.html and pasted the resulting TONE_INSTRUCTION block back to
     you; (b) the Edit-flow timeout UX — propose options before locking 5 min;
     (c) the daily summary timing — confirm 8pm fixed for Sprint 2 with a
     disable_notification flag on the Telegram send so we don't buzz parents at
     bedtime.

  3. DATA ARCHITECTURE. Multi-tenant Postgres with RLS, migration strategy,
     connection pooling. Specifically: every DB query path must call
     set_rls_context BEFORE the query. Wrap query helpers in an async context
     manager that makes it impossible to forget. Add an integration test that
     proves a query without the context manager raises. Document the choice of
     scheduler (APScheduler vs asyncio task) in detectors/README.md.

Working style — match Hale's working pattern:

  - When a decision is fuzzy (tone, thresholds, sequencing, prompt wording), STOP
    and propose building a micro-UI in HTML first, instead of guessing. The model
    for this is docs/tone-studio.html and the threshold tuner in
    docs/sprint2-brief.html. Generate scaffolding generously.
  - Every shortcut taken for speed gets named in docs/ and added to docs/roadmap.md
    as a follow-up. No silent tech debt. Portfolio defensibility depends on this.
  - When you complete a deliverable, update docs/sprint2-brief.md's DoD section
    AND surface a one-paragraph summary of what changed, what's tested, and what
    you flagged for human oversight.
  - Tests are not optional. Every detector needs a unit test. Every memory state
    transition needs an audit_log assertion. Cross-family RLS needs a real
    two-family fixture.

Decision-point behavior — when you hit one of these, STOP and ask:

  - The 5 open questions at the bottom of docs/sprint2-brief.md (timezone source,
    supplement table shape, daily summary timing, observation pass frequency,
    edit-flow timeout). My answers may already be in docs/sprint2-brief.html
    (Open questions section) — check there first via localStorage notes I've left.
  - Any choice that affects the schema beyond the planned migrations 0001–0004.
  - Any choice that changes the safety anchor or the structured-customization rule.
  - Any choice that affects who can read what (RLS policies, /memory command scope).

Model: claude-sonnet-4-6 for all agent calls. Do not change without explicit sign-off.

After Sprint 2 lands, the next checkpoint is the Fiona Switchover Gate
(docs/fiona-switchover-gate.md) — 28 criteria across six categories that determine
when Fiona switches off OpenCLAW onto moon_baby. Sprint 2's goal is to make that
gate clearable.

Begin by reading CLAUDE.md and docs/sprint2-brief.md. Then propose the first
concrete step (migrations 0001–0004) and wait for my go-ahead before writing code.
```

---

## What to expect from Claude Code

After you paste, Claude Code should:

1. Read the two files (you'll see the Read tool calls).
2. Acknowledge the sprint scope and the oversight areas.
3. Propose **the first concrete step** — running migrations 0001–0004 against Supabase — and wait for your go-ahead.

If Claude Code skips ahead, writes code without proposing the first step, or doesn't acknowledge the oversight areas, that's a signal to push back and re-feed it the relevant section.

---

## When to interrupt Claude Code

Pull it back and check in if any of these happen:

| Trigger | Why it matters | What to do |
|---|---|---|
| It starts editing `data/schema.sql` directly | Schema lives in migrations, not direct edits | Tell it: "Use a numbered migration file under data/migrations/" |
| It adds free text to the system prompt | Violates Architectural Rule #3 | Stop, point at `agent/system_prompt.py` and the structured-customization rule |
| It implements Layer 2 before observation tone is signed off | Tone risk is the biggest unknown | Open `docs/tone-studio.html`, pick a preset, paste the TONE_INSTRUCTION block back |
| It writes a query without `set_rls_context` | Violates Architectural Rule #1 | Insist on the async context manager wrapper |
| It hardcodes a threshold | We've explicitly designed for self-tuning | Point at the threshold tuner in `docs/sprint2-brief.html` and the threshold evolution deliverable |
| It quietly removes a DoD item | Portfolio defensibility depends on the paper trail | "If you're dropping a DoD item, write an ADR in `docs/decisions/` explaining why" |

---

## Tracking progress as Claude Code works

Two artifacts to keep open in your browser as you go:

1. **`docs/sprint2-brief.html`** — DoD checklist with localStorage persistence. Tick items as Claude Code lands them. The Switchover Gate tracker at the bottom shows broader progress.
2. **`docs/tone-studio.html`** — for the Layer 2 tone decision. Sign off on this BEFORE Layer 2 code lands.

Optional: have Claude Code update `docs/sprint2-brief.md`'s DoD section directly as it completes work, so the markdown stays in sync with what's actually built.

---

## After Sprint 2 — what to do with this prompt

Save this file. The same skeleton works for Sprint 3 — just swap the brief reference and update the oversight areas. Over time, the handoff prompt becomes part of the portfolio: it shows that you (Hale) had a structured way of handing engineering work to an AI collaborator while preserving human oversight on the things that matter.

---

*The goal isn't to maximize what Claude Code does autonomously. It's to maximize what you ship, with a paper trail you'd be proud to put in front of a hiring manager.*
