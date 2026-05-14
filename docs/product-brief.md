# moon_baby — Product Brief

**Last updated:** 2026-05-14  
**Status:** Proof of Concept → Friends & Family Alpha

---

## Problem

New parents are exhausted and overwhelmed. Baby tracking apps exist, but they all share the same core UX failure: **they require manual, intentional data entry at the exact moment a parent has the least capacity to do it** — mid-feed, in the dark, at 3am, one-handed.

The result is missed logs, incomplete data, and frustrated parents who either abandon the app or never trust the data.

---

## Solution

moon_baby replaces the logging interface with a **voice memo**. Parents speak naturally — "she just finished a 20-minute feed on the left side, she seemed satisfied" — and a Claude AI agent parses the event, logs it, and responds with confirmation and any relevant guidance.

No app to open. No form to fill out. No interruption.

---

## Core Features

### 1. Voice Memo → Structured Log
The primary interaction. Wispr transcribes the voice memo in near-real-time and passes the transcript to the agent. The agent extracts:
- Event type (feed, sleep, diaper)
- Timestamp
- Feed details (side, type — breast/bottle/solid, duration, volume)
- Sleep details (start, end, quality notes)
- Diaper details (type, any observations)
- Free-form notes

### 2. Customizable Agent Persona
Parents can set the agent's name, tone, and personality. A nanny-friendly "professional and concise" mode vs. a "warm and encouraging" new parent mode. The agent voice stays consistent across interactions.

### 3. Source-Grounded Recommendations
Parents specify which sources the agent draws from for guidance:
- American Academy of Pediatrics (AAP)
- TakeCareofBabies
- Custom sources (pediatrician guidelines, etc.)

This gives parents agency over *whose* advice they're getting — not just AI-generated content.

### 4. Week-by-Week Developmental Milestones
A built-in milestone calendar that previews what's coming developmentally, week by week. Parents know what to expect before it happens rather than Googling in a panic.

### 5. Proactive Gap Detection
The system monitors logs and proactively flags:
- Feeds more than 2 hours apart (configurable)
- Long gaps in sleep logging
- End-of-day summary: "You logged 6 feeds today. The last was at 8pm — that's 4 hours ago."

This is the key differentiator from manual apps: **the product catches what parents miss**, rather than requiring parents to notice the gap themselves.

### 6. Shared Family Context — Co-Parenting Mode
**This is a named product differentiator.** Every member of the family unit (parents, nannies, grandparents) has their own conversation thread with the agent, but all threads share one unified event store. The agent sees everything every caregiver has logged.

What this enables:
- *"When was her last feed?"* — answered correctly whether Hale or Fiona asks, even if the other person logged it
- *"Fiona logged a 20-minute feed at 2pm while you were napping — here's what else happened today"*
- Nannies can log via voice memo; parents see the full picture when they get home
- No one person bears the entire cognitive load of tracking

**Why this matters:** Most baby tracking apps are single-user in practice. The share/sync feature exists but adding a second caregiver requires manual setup and the UX is clunky. moon_baby makes co-parenting the default, not an afterthought. Both caregivers are always empowered and always informed.

**Technical note:** Each member has their own `chat_id` and conversation history. The agent is parameterized to know who it's speaking with (by name and role). All events are written to the shared `family_id` event store. Read and write access is symmetric — no caregiver's entries overwrite another's; all are preserved with attribution. See `docs/architecture.md` for the data model.

### 7. Customizable Newsletter / Digest
A recurring report (daily, weekly, or monthly, user's choice) covering:
- Feed/sleep/diaper trends
- Week-over-week comparisons
- Upcoming milestones
- Highlights and notable moments
- Any flagged anomalies from the week

---

## Users

**Primary:** New parents in the first 12 months of a child's life  
**Secondary:** Co-parents, nannies, and caregivers sharing tracking responsibilities  
**Future:** Pediatricians reviewing historical data

---

## Business Model (Hypothesis)

Parents pay for peace of mind. Initial model:
- **Free tier:** Basic logging, 30-day history
- **Paid tier (~$12–20/month):** Full history, newsletter, milestone calendar, gap detection, source customization

Comparables: Huckleberry (~$9.99/mo), Glow Baby (freemium). moon_baby's hands-free UX is a meaningful premium.

---

## SWOT Analysis

### Strengths
- Genuinely differentiated UX — no competitor does voice-first logging
- Low friction means higher data completeness, which is the product's core value
- Source citation feature is a trust signal that no competitor offers
- Built on a real personal need (founder is a new parent using it daily)

### Weaknesses
- Currently requires Telegram + Wispr — onboarding friction for non-technical users
- Multi-user provisioning is fully manual today (one bot per family)
- No native app yet — limits perceived credibility and App Store discoverability
- Small founding team; engineering capacity is constrained

### Opportunities
- Massive addressable market (~3.6M births/year in the US alone)
- Parents are high-willingness-to-pay for anything that reduces anxiety
- Newsletter + analytics opens a B2B angle (pediatric practices, formula brands)
- Platform for AI-powered pediatric guidance is still wide open

### Threats
- **OpenCLAW dependency risk:** Open-source project could stall, pivot, or introduce breaking changes. No SLA, no support contract. *Mitigation: migrate to direct Claude API before Alpha (see `docs/architecture.md`).*
- **Data privacy exposure:** Baby health data is sensitive. Any breach or perceived misuse is brand-destroying. HIPAA-adjacent territory requires careful handling. *Mitigation: see `docs/security.md` — defense-in-depth design implemented before first external user.*
- **Agent persona hijacking / prompt injection:** Users with customization access could attempt to manipulate the agent into inappropriate behavior. *Mitigation: structured customization schema (no free text in system prompt), high-privilege safety anchor, separated settings/message endpoints. See `docs/security.md`.*
- **LLM provider risk:** Dependency on Anthropic API pricing and availability. *Mitigation: design agent layer to be model-agnostic; Claude's built-in safety is a feature, not a lock-in.*
- **Big Tech competition:** Google, Apple, or Amazon could embed this in existing baby/health products.
- **App Store distribution:** A Telegram-dependent app may face Apple review friction. *Mitigation: Telegram is scaffolding; iOS native app planned for Public Beta.*

---

## Open Questions

- [x] Multi-user: **one bot, tenant isolation by `family_id`.** Each family member has their own `chat_id` but maps to a shared family sub-agent with unified context. Privacy firewall at the `family_id` level.
- [ ] When to migrate off OpenCLAW to direct Claude API?
- [ ] Data storage: what's the schema for structured baby events? Where does unstructured audio/transcript live?
- [ ] Google OAuth: when does per-user auth become necessary (vs. founder Google account)?
- [ ] iOS app: build native or wrap Telegram? If wrap, when is the cutover?
- [ ] Pricing: validate willingness to pay before or after Alpha?
- [ ] Name/brand: is moon_baby the product name?

---

## Non-Goals (for now)

- Medical advice or diagnosis
- Pediatrician portal / data sharing
- Wearable integration
- Multi-language support
