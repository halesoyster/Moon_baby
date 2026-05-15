# moon_baby — Sprint 1 Retrospective
**Date completed:** 2026-05-15  
**Branch:** `claude/jolly-babbage-f3fda2` → merged to `main`

---

## What Was Built

### Infrastructure
- **FastAPI backend** deployed to Render (free tier) at `https://moon-baby.onrender.com`
- **Supabase** connected via asyncpg session pooler (IPv4, SSL)
- **Telegram webhook** registered and live
- **Python venv** set up locally with all dependencies

### Core Files
| File | Description |
|---|---|
| `api/main.py` | FastAPI app — webhook handler, voice pipeline, inline button callbacks |
| `api/db.py` | asyncpg connection pool, family/member resolution, conversation history |
| `api/middleware.py` | `set_rls_context()` — RLS enforcement before every DB query |
| `api/agent.py` | Claude API call via `asyncio.to_thread` |
| `agent/system_prompt.py` | Updated to inject `family_memory_content` |
| `scripts/provision_user.py` | Rewritten for Postgres — seeds family, detectors, family_memory, reminders |
| `detectors/feed_gap.py` | 30-min scheduler — checks feed gap, sends Telegram check-in with inline buttons |
| `requirements.txt` | All dependencies pinned |
| `render.yaml` | Render deployment config |

### Voice Transcription Pipeline
- **Prod (Render):** OpenAI Whisper API (`OPENAI_API_KEY`)
- **Local dev:** whisper-cli (base.en model) + ffmpeg for OGA→WAV conversion
- Telegram sends `.oga` (Opus) — ffmpeg converts to WAV locally; OpenAI handles natively in prod

---

## Definition of Done — Status

| Item | Status | Notes |
|---|---|---|
| `POST /webhook` receives message and returns Claude reply | ✅ | Verified live |
| Reply sent to correct Telegram chat | ✅ | Verified live |
| Family + member resolved from `chat_id` | ✅ | |
| `family_memory` injected into every system prompt | ✅ | |
| `provision_user.py` onboards family into Supabase | ✅ | Hale provisioned |
| `feed_gap` detector fires after threshold hours | ✅ | Running on 30-min schedule |
| Voice notes transcribed and parsed | ✅ | Added beyond original scope |
| Hale can send messages and get correct responses | ✅ | Verified live |
| No secrets in git history | ✅ | |
| RLS cross-family isolation test | ⏳ | Deferred to Sprint 2 |
| Fiona provisioned | ⏳ | Deferred — OpenCLAW still her primary |

---

## Key Decisions Made

- **Supabase session pooler** instead of direct connection — free tier only resolves to IPv6; pooler is IPv4 and free
- **OpenAI Whisper API** for prod transcription; whisper-cli locally — Claude API doesn't support audio input yet; OpenAI Whisper API is ~$0.001/note
- **Render free tier** for hosting — spins down after 15 min idle; upgrade to Starter ($7/mo) when testing with Fiona
- **Fiona stays on OpenCLAW** until moon_baby is further along — don't disrupt a working setup
- **GitHub Desktop** for commits/staging; terminal for push/pull on this repo (case-sensitivity conflict with old main history)

---

## Technical Debt / Known Issues

- Free Render tier spins down after inactivity — first message after idle is slow (~30s)
- Whisper transcription noise: picks up filler words ("Luna we...") — agent handles gracefully but worth noting for accuracy benchmarking before alpha
- GitHub Desktop shows "unrelated histories" error on pull — use terminal for sync operations
- RLS test not yet written

---

## Sprint 2 Candidates

- RLS cross-family isolation test
- Fiona provisioning (when ready)
- OpenAI Whisper vs whisper-cli accuracy benchmarking on baby-tracking voice notes
- UX improvements flagged during testing (voice note handling, flexible user input)
- Clarifying questions flow (agent asks for missing fields)
- Additional detectors beyond feed_gap
