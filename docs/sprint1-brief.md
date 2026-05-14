# moon_baby — Sprint 1 Brief
**For:** Claude Code  
**Date:** 2026-05-14  
**Repo:** https://github.com/halesoyster/Moon_baby (branch: moon_baby)  
**Workspace:** `~/Documents/Claude/Projects/Baby app`

---

## Context

moon_baby is a voice-first baby tracking app for co-parents. Parents speak into Wispr → Telegram → the moon_baby agent parses and logs the event, asks clarifying questions if needed, and builds a growing memory of the family's patterns.

A Cowork session has produced all the design docs, data models, and agent code scaffold. Sprint 1 stands everything up for real: working FastAPI backend, live Supabase database, Telegram webhook, and the first adaptive memory detector.

The PoC runs today on OpenCLAW. This sprint builds the replacement stack and runs it in parallel. OpenCLAW stays live until the new stack is proven.

---

## What Already Exists (don't recreate these)

```
agent/system_prompt.py      — parameterized prompt builder; update for Supabase + memory injection
data/schema.sql             — full Postgres schema, RLS enabled; already run against Supabase
data/models.py              — Pydantic v2 models for all entities
scripts/provision_user.py   — CLI onboarding script; needs update for Postgres (currently SQLite)
docs/architecture.md        — full architecture including RLS pattern
docs/adaptive-memory.md     — spec for family adaptive memory feature
docs/roadmap.md             — 5-stage roadmap
docs/security.md            — security model
.env.example                — all required env var names; copy to .env and fill in
.gitignore                  — already covers .env, __pycache__, .venv, *.db
```

---

## Sprint 1 Goals

Six deliverables. Complete them in order — each one unblocks the next.

---

### 1. Project scaffold + dependencies

Set up the Python project structure and install dependencies.

```
moon_baby/
├── api/
│   ├── __init__.py
│   ├── main.py          ← FastAPI app, Telegram webhook endpoint
│   ├── agent.py         ← agent loop: build prompt → call Claude → parse → respond
│   ├── db.py            ← Supabase client + asyncpg connection pool
│   └── middleware.py    ← RLS session variable middleware
├── detectors/
│   ├── __init__.py
│   └── feed_gap.py      ← Sprint 1's only detector
├── agent/
│   └── system_prompt.py ← already exists; update here
├── data/
│   ├── schema.sql        ← already exists; do not modify
│   └── models.py         ← already exists
├── scripts/
│   └── provision_user.py ← already exists; update for Postgres
├── .env.example          ← already exists
├── .env                  ← local only, never commit
├── requirements.txt
└── README.md
```

**requirements.txt — minimum:**
```
fastapi>=0.111.0
uvicorn[standard]>=0.29.0
httpx>=0.27.0
anthropic>=0.25.0
supabase>=2.4.0
asyncpg>=0.29.0
python-dotenv>=1.0.0
pydantic>=2.7.0
cryptography>=42.0.0
python-telegram-bot>=21.0
keyring>=25.0.0
```

**Secrets loading pattern** (load from `.env` in dev, env vars in prod):
```python
from dotenv import load_dotenv
import os
load_dotenv()
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
CLAUDE_API_KEY = os.environ["CLAUDE_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
```

---

### 2. Supabase connection + RLS middleware

**db.py** — initialise the Supabase client and an asyncpg pool.

```python
from supabase import create_client, Client
import asyncpg, os

supabase: Client = create_client(
    os.environ["SUPABASE_URL"],
    os.environ["SUPABASE_SERVICE_KEY"]
)

async def get_pg_pool():
    return await asyncpg.create_pool(os.environ["SUPABASE_DB_URL"])
```

**middleware.py** — CRITICAL: set the RLS session variable on every request BEFORE any DB query. This is what enforces family isolation at the Postgres layer.

```python
async def set_rls_context(conn, family_id: str):
    await conn.execute(
        "SELECT set_config('app.current_family_id', $1, TRUE)",
        family_id
    )
```

Every function that queries the DB must call `set_rls_context` first with the resolved `family_id`. Never query without it.

**chat_id → family resolution:**
```python
async def resolve_family(chat_id: str, conn) -> tuple[str, str]:
    """Returns (family_id, member_id) for a given Telegram chat_id."""
    row = await conn.fetchrow(
        "SELECT member_id, family_id FROM members WHERE chat_id = $1 AND active = TRUE",
        chat_id
    )
    if not row:
        raise ValueError(f"Unknown chat_id: {chat_id}")
    return str(row["family_id"]), str(row["member_id"])
```

---

### 3. FastAPI app + Telegram webhook

**main.py** — single endpoint. Telegram POSTs here on every message.

```python
from fastapi import FastAPI, Request
app = FastAPI()

@app.post("/webhook")
async def telegram_webhook(request: Request):
    body = await request.json()
    chat_id = str(body["message"]["chat"]["id"])
    text = body["message"].get("text", "")
    
    # 1. Resolve family from chat_id (sets RLS context)
    # 2. Load family profile + family_memory.md from Supabase
    # 3. Build system prompt (agent/system_prompt.py)
    # 4. Call Claude API with conversation history
    # 5. Parse response → write event to DB if applicable
    # 6. Send reply back via Telegram Bot API
    
    return {"ok": True}
```

**Register webhook with Telegram** (run once after deploy):
```bash
curl -X POST "https://api.telegram.org/bot{TOKEN}/setWebhook" \
     -d "url=https://your-ngrok-or-render-url/webhook"
```

For local dev, use ngrok: `ngrok http 8000`

---

### 4. Agent loop

**agent.py** — builds the system prompt and calls Claude.

Update `agent/system_prompt.py` to accept `family_memory_content: str` and inject it:

```python
def build_system_prompt(family: dict, member: dict, family_memory: str) -> str:
    return f"""
You are {family['agent_name']}, a warm and knowledgeable baby tracking assistant...

[FAMILY MEMORY]
{family_memory}
[END FAMILY MEMORY]

...rest of prompt...
"""
```

**agent.py** — the loop:
```python
import anthropic

client = anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"])

async def run_agent(system_prompt: str, conversation_history: list, user_message: str) -> str:
    messages = conversation_history + [{"role": "user", "content": user_message}]
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        system=system_prompt,
        messages=messages
    )
    return response.content[0].text
```

**Conversation history:** load last 20 messages from `conversations` table for the member, scoped by RLS.

---

### 5. Update provision_user.py for Postgres

`scripts/provision_user.py` currently targets SQLite. Update it to:
- Write new family + member rows to Supabase via the Python client
- Seed the `detectors` table with all 7 default detectors for the family
- Seed `family_memory` with an empty content row for the family
- Print the `family_id` and `member_id` after creation

Seed detectors (insert for each new family):
```python
DEFAULT_DETECTORS = [
    {"detector_id": "feed_gap",        "threshold_value": 4.0},
    {"detector_id": "feed_count_eod",  "threshold_value": 8.0},
    {"detector_id": "diaper_wet_low",  "threshold_value": 6.0},
    {"detector_id": "awake_window",    "threshold_value": 1.5},
    {"detector_id": "vitamin_d",       "threshold_value": None},
    {"detector_id": "vitamin_k",       "threshold_value": None},
    {"detector_id": "data_freshness",  "threshold_value": 3.0},
]
```
vitamin_d and vitamin_k enabled only if `feeding_mode` in ('breastfeeding_only', 'combo').

---

### 6. feed_gap detector (first adaptive memory detector)

**detectors/feed_gap.py** — runs on a schedule (every 30 min via a background task or cron). For each family with `feed_gap` detector enabled:

1. Query the most recent `feed` event for the family
2. If gap from now > `threshold_value` hours AND within quiet hours: skip
3. If gap exceeded: check `pending_memories` — don't fire if one is already pending for this family + detector
4. Compose message: *"Last feed I have on record was at [time] ([N] hours ago). Any update since then?"*
5. Send via Telegram to all active members of the family
6. Write a row to `pending_memories` with `detector_id = 'feed_gap'`, `status = 'pending'`

**Telegram inline buttons** (Save / Skip — Edit deferred to Sprint 2):
```python
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

keyboard = [[
    InlineKeyboardButton("✅ Got it, all good", callback_data=f"skip:{pending_id}"),
    InlineKeyboardButton("📝 Log a feed now", callback_data="log_feed"),
]]
```

Note: the feed_gap detector uses a "data freshness" framing — it's not an alarm, it's a check-in. The copy should feel like a curious assistant, not a naggy app.

Handle the callback in a `/callback` endpoint and update `pending_memories.status` accordingly.

---

## Architectural Rules (do not violate)

1. **RLS always first.** Every DB query must be preceded by `set_rls_context(conn, family_id)`. No exceptions.
2. **No free text in system prompt.** Only structured fields from `families` table + sanitized `family_memory` content reach the prompt.
3. **Agent never touches DB directly.** Agent returns text. The API layer parses it and writes to DB.
4. **Service key stays server-side.** Never expose `SUPABASE_SERVICE_KEY` to any client.
5. **Model:** `claude-sonnet-4-6` for all agent calls in Sprint 1.

---

## Definition of Done (Sprint 1)

- [ ] `POST /webhook` receives a Telegram message and returns a Claude-generated reply
- [ ] Reply is sent back to the correct Telegram chat
- [ ] Family + member resolved from `chat_id` on every request
- [ ] RLS middleware applied — cross-family query returns 0 rows (write a test for this)
- [ ] `family_memory` content injected into every system prompt
- [ ] `feed_gap` detector fires correctly after threshold hours with no logged feed
- [ ] `provision_user.py` successfully onboards a new family into Supabase
- [ ] Hale + Fiona (family_id from provision script) can both send messages and get correct responses
- [ ] No secrets in git history

---

## First Test

Once the webhook is live (ngrok locally), run `scripts/provision_user.py` to provision Hale + Fiona's family into Supabase. Then send a Telegram message to the bot: *"She just finished nursing, left side, 15 minutes."* The agent should confirm the log and ask any clarifying questions.

---

## What's NOT in Sprint 1

- Google OAuth / calendar integration
- Newsletter generation
- Clarifying questions flow (agent asks for missing fields)
- Edit flow for memory proposals
- All detectors except feed_gap
- Lovable / any frontend
