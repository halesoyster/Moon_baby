# moon_baby — Rollback Playbook

**Purpose:** restore OpenCLAW as the primary tracking interface if the moon_baby stack regresses.
**Target SLA:** invoke → fully recovered in ≤ 60 minutes. This satisfies criterion 6.3 of the [Fiona Switchover Gate](fiona-switchover-gate.md).
**Last updated:** 2026-05-20

> **Calm-mode reading:** This doc assumes you (Hale) are reading it while something is broken. Skip the framing if you need to — jump to [§ Procedure](#procedure).

---

## When to invoke

Don't roll back for everything. Roll back when one of the following is true:

1. **Critical data integrity issue.** Events are being lost, duplicated, or written to the wrong family. Cross-family bleed observed.
2. **Cross-family RLS regression.** Any indication a member can read another family's data.
3. **Persistent agent failure.** ≥ 50% of messages over a 30-minute window return errors or no reply.
4. **Inappropriate output.** The agent produces a message that breaks the safety anchor (off-topic, unsafe, tone-broken in a way that erodes trust).
5. **Security incident.** Suspected credential exposure, injection success, or any unauthorized access.

**Do NOT roll back for:**
- A single bad reply (log it in `product-feedback.md` and move on)
- A detector that fires at the wrong time (disable that detector individually)
- Slowness (investigate; rollback won't help)
- Aesthetic / tone tweaks you'd like

When in doubt, **disable proactive jobs first** ([§ Soft-degradation](#soft-degradation)) before doing a full rollback.

---

## Pre-rollback (5 minutes)

Before flipping anything, do this — it preserves the evidence you'll need to fix the underlying issue.

- [ ] **Snapshot Supabase.** In the Supabase dashboard, take a manual snapshot of the project. Name it `pre-rollback-YYYY-MM-DD-HHMM`. This protects whatever state existed when the issue was hit.
- [ ] **Capture logs.** Save the last 30 minutes of FastAPI logs to a file under `incidents/YYYY-MM-DD-rollback/`. Same for Telegram bot delivery logs if accessible.
- [ ] **Note the symptom.** Open `incidents/YYYY-MM-DD-rollback/symptom.md` and write 2–3 sentences: what was observed, when, by whom, what message triggered it.
- [ ] **Note the suspect detector / endpoint / commit.** If you have a guess at what's responsible, write it down. Don't investigate yet — that comes after recovery.

---

## Soft-degradation (try this BEFORE full rollback)

Most issues can be resolved by disabling a subsystem rather than reverting the whole stack. Try these first if the issue is contained:

| Symptom | Soft-degrade action |
|---|---|
| A single detector firing wrongly | `UPDATE detectors SET enabled = FALSE WHERE detector_id = '<id>' AND family_id = '<uuid>'` |
| All detectors firing too noisily | Disable APScheduler job runner (kill the scheduler process; webhook keeps working) |
| Layer 2 observation pass producing bad output | Disable the weekly `observe_patterns` job; keep detectors running |
| Daily summary newsletter has wrong numbers | Disable `daily_summary` job; investigate; agent webhook unaffected |
| Edit flow misbehaving | `UPDATE members SET pending_edit_id = NULL, pending_edit_started_at = NULL` — clears all in-flight edits |
| `/memory` command failing | Add a temporary `if text == "/memory": return await send_telegram(chat_id, "Memory read temporarily unavailable")` in the webhook handler |

**Document every soft-degrade in `incidents/YYYY-MM-DD-rollback/actions.md` as you go.** This becomes the post-mortem.

If soft-degradation doesn't resolve the issue within 15 minutes, escalate to full rollback below.

---

## Procedure — full rollback to OpenCLAW

### Step 1 · Disable the moon_baby Telegram webhook (1 min)

This stops moon_baby from receiving any new messages.

```bash
# TODO Hale: replace ${TELEGRAM_BOT_TOKEN} with the actual env var lookup
curl -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/deleteWebhook"
```

Expected response: `{"ok":true,"result":true,"description":"Webhook was deleted"}`

> **What this does:** removes the URL Telegram is POSTing to. Messages still hit Telegram's servers but moon_baby never sees them. No data is lost on Telegram's side; if you re-register a webhook later, recent messages will be delivered.

### Step 2 · Stop background jobs (2 min)

Whichever scheduler you chose in Sprint 2 (APScheduler in-process or a separate asyncio task runner), stop it.

```bash
# If running as a systemd service
sudo systemctl stop moon_baby-jobs

# If running via Render / Railway / Fly
# TODO Hale: fill in the command for your host. Examples:
# render: render services suspend moon-baby-jobs
# railway: railway service suspend
# fly: fly scale count 0 -a moon-baby-jobs

# If running as a local process
pkill -f "moon_baby.scheduler"
```

### Step 3 · Re-enable OpenCLAW for Hale and Fiona (5 min)

The OpenCLAW PoC stack was per-family bots. Each founder family had its own bot token.

```bash
# TODO Hale: fill in the OpenCLAW bot tokens (they're in your password manager, not in repo)
# Hale's OpenCLAW bot:
HALE_OPENCLAW_TOKEN="<from password manager>"
FIONA_OPENCLAW_TOKEN="<from password manager>"

# Re-register the OpenCLAW webhooks
curl -X POST "https://api.telegram.org/bot${HALE_OPENCLAW_TOKEN}/setWebhook" \
     -d "url=${OPENCLAW_WEBHOOK_URL}/hale"

curl -X POST "https://api.telegram.org/bot${FIONA_OPENCLAW_TOKEN}/setWebhook" \
     -d "url=${OPENCLAW_WEBHOOK_URL}/fiona"
```

Verify both bots respond by sending a test message to each.

> **What this assumes:** the OpenCLAW deployment is still online and reachable. If it isn't (e.g. you scaled it to zero to save cost), you'll need to bring it back up first. **Recommendation: keep OpenCLAW running at minimum-cost tier through Phase D of the switchover, even if it's idle.** Cost of keeping it warm < cost of an extended outage.

### Step 4 · Notify Fiona (2 min)

A direct message — not a Slack channel, not an email.

> "Hey — moon_baby hit an issue, I've moved us back to OpenCLAW for now. You'll see your old bot start working again. Log there as normal. I'll let you know when we're back. No data was lost."

Be specific that no data was lost (because you snapshotted in pre-rollback).

### Step 5 · Verify recovery (5 min)

- [ ] Send a test voice memo through OpenCLAW (Hale's bot). Agent responds.
- [ ] Confirm Fiona can reach her OpenCLAW bot. If she's awake, ask her to send one test message.
- [ ] Check that moon_baby's webhook is genuinely disabled — send a message to the moon_baby bot and confirm no DB writes happen (query `events` for last 5 minutes, expect zero).
- [ ] Stop any moon_baby background processes that didn't get stopped in Step 2.

### Step 6 · Tag the moon_baby commit (2 min)

Mark the commit that was deployed when the issue occurred. This is the artifact you'll diff against later.

```bash
cd ~/Documents/Claude/Projects/Baby\ app
git fetch
git tag rollback-YYYY-MM-DD-HHMM
git push origin rollback-YYYY-MM-DD-HHMM
```

---

## Post-rollback — within 24 hours

The rollback itself isn't the end. The portfolio value (and the engineering value) is in what you do next.

### Diagnose

- [ ] In `incidents/YYYY-MM-DD-rollback/`, write a short post-mortem: what happened, what was the immediate cause, what was the contributing cause, what would have caught it.
- [ ] Identify which Sprint 2 deliverable or test failed to catch the issue. Was the test missing? Did the test exist but pass when it shouldn't have?
- [ ] Add a regression test that, had it existed, would have caught this. Run it; confirm it fails on the rollback-tagged commit and passes on a fixed branch.

### Decide

You have three paths forward:

| Path | When to take it |
|---|---|
| **Fix forward** — patch the bug, re-deploy, resume Phase A | The bug is small, the fix is clear, and you can ship within a day |
| **Pause moon_baby for the sprint** — finish Sprint 2 work without the broken piece live | The bug touches a deliverable that needs rethinking; better to land it correctly later |
| **Defer to Sprint 3** — accept that Sprint 2's scope was too ambitious for one cycle | The bug exposes a structural issue (e.g. scheduler reliability) that deserves a real engineering investment |

Document the choice in an ADR under `docs/decisions/` — title it `0002-rollback-YYYY-MM-DD-decision.md` or similar. This is exactly the kind of artifact that demonstrates engineering judgment to a portfolio reviewer.

### Re-engage Fiona

When moon_baby is fixed and verified:

- [ ] Send Fiona a brief: *"Fixed the issue. Going to run on Hale-only for [N] days before re-inviting you. Will update."*
- [ ] Re-run the relevant criteria from the [Switchover Gate](fiona-switchover-gate.md) before bringing Fiona back. **Do not skip the gate just because you were already in Phase B/C when the rollback happened.** Re-clear the criteria.

---

## Anti-patterns to avoid

**Don't roll back without snapshotting.** If you lose the broken state, you can't reproduce or diagnose. The 5 minutes of pre-rollback are not optional.

**Don't roll back silently.** Fiona needs to know within minutes. Trust is the substrate of this project.

**Don't conclude "OpenCLAW is more reliable" from a single rollback.** OpenCLAW also has failure modes; you've just stopped exercising them. The new stack needs more flight hours, not less.

**Don't merge "rollback patches" into main without an ADR.** Every rollback is a signal about the architecture. If you don't capture the signal, the next rollback will repeat the lesson.

**Don't delete the moon_baby data.** Even if it's wrong, it's evidence. Snapshot, preserve, then proceed. The schema makes deletion cascade-safe; that doesn't mean you should use it.

---

## Once-per-quarter exercise

Practice this rollback once a quarter, **on a scheduled basis when nothing is broken.** Time yourself. Update this doc with whatever you learned. A practiced rollback at 6pm on a Tuesday is the difference between a 60-minute recovery and a 4-hour scramble at 2am.

---

*Rollback is not failure. Rollback without a paper trail is.*
