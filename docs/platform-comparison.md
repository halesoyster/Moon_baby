# moon_baby — Platform Comparison

**Last updated:** 2026-05-14  
**Question answered:** Should we build in Cowork, Claude Code, Replit, or Lovable?

---

## TL;DR — Recommended Stack by Stage

| Stage | Stack |
|---|---|
| **Now → Alpha** | Cowork (planning + docs) + Claude Code (backend) + Render or Railway (hosting) |
| **Alpha → Beta** | Same stack + Replit optionally as a staging / demo environment |
| **Beta → iOS** | Add Lovable for the frontend UI layer only — keep it off the backend and data layer |

---

## Platform Breakdown

### Cowork (Claude desktop — where we are now)

**Best for:** Documentation, planning, architecture decisions, code file generation, artifacts, connected services (Google Drive, email, calendar), non-technical collaboration.

**moon_baby fit:**

| Dimension | Assessment |
|---|---|
| Write production code | ⚠️ Generates files, but cannot run or test them |
| Respects security model | ✅ We designed the security model here |
| Family/member isolation | ✅ Designed and documented here |
| Telegram bot wiring | ⚠️ Can write the code, cannot run webhooks |
| Build the iOS-like UI | ⚠️ HTML artifacts only |
| Data residency control | ✅ Files live on your machine |
| Fiona can contribute | ✅ No technical knowledge required |
| Cost | ✅ Included |

**Verdict:** The right home for everything up to the moment you need to actually run code. Planning, docs, code file generation, sprint tracking — all stay here. The handoff to Claude Code happens when Sprint 1 engineering begins.

---

### Claude Code (terminal / IDE)

**Best for:** Running and shipping actual backend code. Writing, testing, and iterating on Python/FastAPI. Git operations. The engineering sprint.

**moon_baby fit:**

| Dimension | Assessment |
|---|---|
| Write production code | ✅ Full terminal — write, run, test, debug |
| Respects security model | ✅ You control everything |
| Family/member isolation | ✅ Implement directly from the schema and models we wrote |
| Telegram bot wiring | ✅ Run locally with ngrok for webhook testing |
| Build the iOS-like UI | 🟡 Possible but manual |
| Data residency control | ✅ Your machine |
| Fiona can contribute | 🔴 Terminal only — not accessible to non-technical co-founders |
| Cost | ✅ Included |

**Verdict:** The right tool for Sprint 1 and beyond. When you're ready to go from code files to a running API, open Claude Code. The `schema.sql`, `models.py`, `system_prompt.py`, and `provision_user.py` files we've already written are ready to run here.

**Trigger for switching:** You sit down to actually build the moon_baby FastAPI server — that's the moment.

---

### Replit (cloud IDE + hosting)

**Best for:** Getting a Telegram webhook endpoint running fast with always-on hosting. Quick demos and staging environments.

**moon_baby fit:**

| Dimension | Assessment |
|---|---|
| Write production code | ✅ Yes, in the browser |
| Respects security model | ⚠️ Data lives on Replit's shared cloud infrastructure |
| Family/member isolation | 🟡 You build it, but data residency is out of your control |
| Telegram bot wiring | ✅ Easy — always-on endpoint, no ngrok needed |
| Build the iOS-like UI | 🟡 Basic web UI possible |
| Data residency control | 🔴 Replit's cloud, shared infra — not suitable for production baby health data |
| Fiona can contribute | 🟡 Some access with shared project |
| Cost | ⚠️ Free tier limited; $20+/mo at meaningful scale |

**Verdict:** Genuinely useful for one specific moon_baby problem — always-on Telegram webhook hosting without deployment complexity. The data residency concern is real for a privacy-sensitive product. Use it as a **staging and demo environment**, not production. Don't let it touch the real user database.

**Right moment:** Alpha, as a secondary environment to demo the product to prospective users without exposing real family data.

---

### Lovable (AI app builder)

**Best for:** Generating polished React frontends from natural language prompts. Fastest path to a beautiful iOS-like web UI.

**moon_baby fit:**

| Dimension | Assessment |
|---|---|
| Write production code | ⚠️ Auto-generates — hard to customize deeply |
| Respects security model | 🔴 Generates its own auth and DB patterns that won't match ours |
| Family/member isolation | 🔴 Not present in generated code by default |
| Telegram bot wiring | 🔴 Not designed for this use case |
| Build the iOS-like UI | ✅ This is Lovable's sweet spot |
| Data residency control | ⚠️ Defaults to Supabase — configurable but requires extra work |
| Fiona can contribute | 🟡 Can edit UI elements |
| Cost | ⚠️ Free tier limited; $25+/mo |

**Verdict:** Don't use Lovable to build the backend or touch the data layer — it will generate patterns that conflict with the security model. Do use it when you're ready to build the iOS-like web UI in Beta. Give it your design requirements, let it generate the frontend shell, and wire it to your own API. Keep Lovable purely in the presentation layer.

**Right moment:** Beta, when you need a polished web UI and the backend is stable.

---

## Decision Framework

When evaluating a new tool for moon_baby, ask three questions:

1. **Does it touch user data?** If yes, you need full control over where that data lives. Shared cloud infrastructure is a red flag for a product handling infant health information.

2. **Does it generate its own auth or data model?** If yes, it will almost certainly conflict with the `family_id` isolation model and the security patterns in `docs/security.md`. Evaluate carefully before using.

3. **Is it in the presentation layer only?** Frontend tools that talk to your API via well-defined endpoints are safe. Tools that reach into the database or generate backend logic need scrutiny.

---

## Key References

- `docs/security.md` — the security model any new tool must respect
- `docs/architecture.md` — the data model (Family, Member, Event) that defines the privacy boundary
- `data/schema.sql` — the source of truth for the database schema
- `data/models.py` — Pydantic models that all layers should conform to
