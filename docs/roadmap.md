# moon_baby — Product Roadmap

**Last updated:** 2026-05-24

---

## Stage Overview

| Stage | Users | Goal | Status |
|---|---|---|---|
| Proof of Concept | 2 | Does the core loop work? | ✅ Active |
| Friends & Family Alpha | 5–15 | Does it work for non-founders? | 🔜 Next |
| Private Beta | 25–75 | Is there product-market fit signal? | Planned |
| Public Beta | 100–500 | Can we scale it and unit-price it? | Planned |
| GA / Paid | Open | Revenue | Planned |

---

## Stage Detail

### Stage 0 — Proof of Concept
**Users:** 2 (Hale + Fiona)  
**Duration:** Ongoing since May 2026  
**Stack:** Wispr → Telegram bot (per-family) → OpenCLAW → Claude  
**Goal:** Validate that voice memo → parsed log → agent response works in real daily use  
**Exit criteria:** Both founders using it consistently; parsing accuracy is acceptable  

**What we're NOT solving yet:**
- Multi-tenancy
- Structured data storage
- Newsletter or gap detection
- Any user onboarding beyond founders

---

### Stage 1 — Friends & Family Alpha
**Users:** 5–15  
**Duration target:** 4–8 weeks  
**Invite model:** Direct, by founders only. Everyone knows Hale or Fiona personally.  
**Goal:** Does the product work for people who aren't us? What breaks when someone less technical uses it?

**Prerequisites before inviting anyone:**
- [ ] Provisioning script written (adds user, provisions bot or `chat_id` slot, handles Google OAuth)
- [ ] Onboarding checklist created and tested on at least 1 new user
- [ ] Basic event storage in place (even SQLite is fine)
- [ ] Shared family context working: both caregivers can log and read from the same event store (already validated with Hale + Fiona in PoC — must be reproduced in new architecture before Alpha)
- [ ] Per-member conversation history: each `chat_id` has its own thread, but agent reads from shared family event store
- [ ] End-of-day summary working for founders

**What we'll learn:**
- Where voice memo parsing fails (accents, background noise, unusual phrasing)
- Whether non-technical parents can complete onboarding independently
- Whether the agent's default persona resonates
- First signal on retention (do they use it after day 3?)

**Cost estimate:**
- Claude API: ~$0.02–0.10 per interaction; 10 families × 10 interactions/day = ~$1–10/day
- Infrastructure: Minimal (can run on a $5/mo VPS or free tier)
- Time: ~2–4 hrs/week founder time to support users

---

### Stage 2 — Private Beta
**Users:** 25–75  
**Duration target:** 8–12 weeks  
**Invite model:** Waitlist. Source from parenting communities (Reddit r/NewParents, local new parent groups, pediatric practice referrals).  
**Goal:** Product-market fit signal. Are people telling other people about it? Are they upset when it breaks?

**Prerequisites:**
- [ ] Single Telegram bot with `chat_id`-based multi-tenancy
- [ ] OpenCLAW deprecated; agent runs on moon_baby API
- [ ] Structured Postgres event store
- [ ] Gap detection and end-of-day summaries live
- [ ] Newsletter (weekly) live for at least 10 users
- [ ] Self-serve onboarding (user can onboard without founder involvement)
- [ ] Basic privacy policy and ToS

**What we'll learn:**
- Retention curves (day 7, day 30)
- Which features drive retention vs. nice-to-have
- Willingness to pay (run a survey or soft paywall test)
- Infrastructure cost per user at scale

**Cost estimate (per user/month):**
- Claude API: ~$3–8/user/month (10 interactions/day, newsletter generation, gap checks)
- Infrastructure: ~$0.50–1/user/month at this scale
- **Target COGS:** <$10/user/month to support $12–20/month pricing

---

### Stage 3 — Public Beta
**Users:** 100–500  
**Duration target:** 3–6 months  
**Goal:** Stress test infrastructure; validate unit economics; begin monetization

**Prerequisites:**
- [ ] iOS app (or polished Telegram UX with clear product identity)
- [ ] Paid tier live ($12–20/month)
- [ ] Support system (not just founder DMs)
- [ ] Monitoring and alerting on agent failures and data gaps

---

### Stage 4 — GA / Paid
**Users:** 500+  
**Goal:** Growth. Potentially explore B2B (pediatric practices, family apps).

---

## Resourcing Framework

### What each stage needs

| Stage | Engineering | Design | Support | Marketing |
|---|---|---|---|---|
| PoC | Founder (part-time) | None | None | None |
| Alpha | Founder (part-time) | Minimal (onboarding UX) | Founder | None |
| Private Beta | 1 FTE or contractor | Part-time | Part-time | Soft (waitlist, community) |
| Public Beta | 2 FTE | Part-time | 1 FTE | Active |
| GA | 3–5 FTE | 1 FTE | Scaled | Paid channels |

### Key cost drivers
1. **Claude API usage** — scales directly with interactions per user per day. Monitor this closely in Alpha. If users are sending 50+ messages/day, model cost becomes meaningful.
2. **Infrastructure** — negligible at Alpha/Beta scale. Becomes material at 1,000+ users.
3. **Founder time** — the hidden cost. Manual onboarding, support, and debugging all come from founders in early stages. Track hours honestly.

---

## Open Engineering Work by Stage

### Before Alpha
- [ ] `scripts/provision_user.py` — adds new user to system
- [ ] Basic event store (SQLite or Postgres)
- [ ] End-of-day summary generation

### Sprint 2.5 — Newsletter delivery channels (mid-sprint addition, 2026-05-24)
Surfaced during founder dogfooding: the daily summary is hard to re-find in a Telegram chat full of voice-memo replies. Adding email as a parallel channel before Fiona Switchover Gate so the gate verifies the channel parents will actually use long-term. See [ADR-0002](decisions/0002-newsletter-delivery-channels.md).

- [ ] Migration 007: `members.email`, `families.newsletter_channel`
- [ ] Resend integration (`jobs/email_delivery.py`)
- [ ] `jobs/daily_summary.py` honors `newsletter_channel` (`telegram` | `email` | `both`)
- [ ] Provisioning script collects email + channel
- [ ] Tests for channel dispatch + email delivery + provisioning
- [ ] Resend sending-domain verification (SPF + DKIM) — one-time DNS setup
- [ ] Fiona Switchover Gate Criterion 3.4 updated to verify *configured* channel

### Before Private Beta
- [ ] Multi-tenant Telegram bot (single bot, `chat_id` routing)
- [ ] Port agent from OpenCLAW to moon_baby API
- [ ] Per-user Google OAuth
- [ ] Weekly newsletter generation
- [ ] Gap detection + proactive alerts
- [ ] Self-serve onboarding flow
- [ ] Adopt a migration framework (Alembic or sqitch) — currently migrations are hand-run against Supabase per `data/migrations/README.md`. Cutover criteria: >1 environment to sync, >1 engineer running migrations, or a migration needing a down path.

### Before Public Beta
- [ ] iOS app (React Native or native Swift)
- [ ] Stripe integration (payments)
- [ ] Monitoring / alerting
- [ ] Privacy policy + ToS
