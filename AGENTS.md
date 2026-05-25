# moon_baby — AGENTS.md

Context file for any AI coding assistant working in this repo (Codex CLI,
Cursor, Continue, etc.). Claude Code reads [`CLAUDE.md`](CLAUDE.md) — this
file mirrors the essential bits and points back to CLAUDE.md and the
sprint docs for everything else.

**Always read this file first, then [`CLAUDE.md`](CLAUDE.md) for the full
operating guide and active-sprint context.**

---

## What this project is

A voice-first baby tracking app for co-parents. Production runtime flow:

```
Voice memo (Wispr or Telegram audio) 
  → Telegram bot webhook 
  → OpenAI Whisper (model: whisper-1) — speech-to-text
  → moon_baby FastAPI agent loop
  → Anthropic Claude (model: claude-sonnet-4-6) — parse + respond
  → Parsed event written to Supabase (Postgres + RLS)
  → Telegram reply
```

Two external model providers are in production:

- **`whisper-1`** (OpenAI) — voice transcription only. Set via `OPENAI_API_KEY`.
  Falls back to local `whisper-cli` + `ffmpeg` if the key is unset.
- **`claude-sonnet-4-6`** (Anthropic) — all agent reasoning and memory
  observation. Do not change this model ID without explicit founder sign-off.

There is no other LLM in the runtime path. "Codex" is the name of the
OpenAI dev-tool CLI (the harness that may be reading this file); it is
not used at runtime.

---

## Architectural rules that always apply

Same as [`CLAUDE.md`](CLAUDE.md) §"Architectural Rules — Do Not Violate".
Summary for any agent working here:

1. **RLS context first.** `set_rls_context(conn, family_id)` before every
   DB query. No unscoped queries. No cross-family joins.
2. **`family_id` is the privacy boundary.** Not user_id, not member_id.
3. **No free text in system prompts.** Only structured, validated values
   from `families`/`family_memory` reach prompts.
4. **Safety anchor at the top of every system prompt.** Identity +
   non-override clause precedes any user customization.
5. **The agent never touches the DB directly.** Returns text. The API
   layer parses, validates, writes.
6. **`SUPABASE_SERVICE_KEY` stays server-side.** Never log, never expose
   to client responses.
7. **Memory writes always confirmed.** `family_memory` only mutates via
   `pending_memories` → Telegram confirm → `audit_log`. No bypasses.
8. **Unknown `chat_id` → polite rejection.** No data, no inference, no
   silent member creation.

---

## What to read for everything else

| If you're working on... | Open |
|---|---|
| **Active sprint context** | [`CLAUDE.md`](CLAUDE.md) §"Active Sprint" |
| **Repo conventions & oversight areas** | [`CLAUDE.md`](CLAUDE.md) |
| **Architecture deep-dive** | [`docs/architecture.md`](docs/architecture.md) |
| **Schema** | [`data/schema.sql`](data/schema.sql) — source of truth |
| **System prompt** | [`agent/system_prompt.py`](agent/system_prompt.py) |
| **Why a decision was made** | [`docs/decisions/`](docs/decisions/) (ADRs) |
| **The Fiona Switchover Gate** | [`docs/fiona-switchover-gate.md`](docs/fiona-switchover-gate.md) |

If anything in this file conflicts with [`CLAUDE.md`](CLAUDE.md), CLAUDE.md
wins — it is updated more frequently. File a small PR to bring this file
back in sync.
