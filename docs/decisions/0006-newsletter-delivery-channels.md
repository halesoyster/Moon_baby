# ADR-0006 — Newsletter delivery channels (email + Telegram)

**Date:** 2026-05-24
**Sprint:** 2 (mid-sprint addition; see Roadmap §"Sprint 2.5")
**Status:** Accepted
**Migration:** [`data/migrations/007_newsletter_email.sql`](../../data/migrations/007_newsletter_email.sql)

---

## Context

The daily-summary newsletter (Sprint 2 §6) currently delivers to Telegram only — see [`jobs/daily_summary.py:391`](../../jobs/daily_summary.py). Telegram is the right surface for conversational logging and inline-button flows (Edit / Save / Skip on memory proposals, gap alerts), but it is the wrong surface for a digest:

- A Telegram message buries the digest in the same chat as 20 voice-memo replies that day. Re-finding yesterday's summary means scrolling.
- A digest belongs in a context the parent reads when they have a quiet moment — typically email, opened on a couch or in the kitchen, not the same place they log a 3am feed.
- Email gives us a delivery channel that survives Telegram outages and provides a paper trail that doesn't depend on the parent keeping a chat un-cleared.

Hale surfaced this as a real UX issue in daily use during the post–Sprint 2 founder dogfooding window. Adding it now (before [Fiona Switchover Gate](../fiona-switchover-gate.md)) is cheaper than after — Criterion 3.4 explicitly validates newsletter delivery, and verifying the wrong channel just to swap it later is wasted gate work.

---

## Decision

Add **per-family newsletter delivery channel selection** with three values: `telegram` (default, current behavior), `email`, or `both`. Recipient email is **per-member**, mirroring how `chat_id` works today.

Scope is **newsletters only.** Detector messages, gap alerts, the Edit/Save/Skip memory confirmation flow, and the `/memory` command all stay on Telegram — they require inline keyboards and conversational turn-taking that email cannot provide. This is not a generic "communication channel" abstraction.

**Provider:** [Resend](https://resend.com) via direct HTTPS API (no SDK dependency). Free tier covers PoC + Alpha (3k emails/month, 100/day) at $0 marginal cost.

---

## Rationale

1. **Keep the existing flow working.** `'telegram'` remains the default, so existing families and all detector code paths are unchanged. The new code is purely additive at the dispatch layer in [`jobs/daily_summary.py`](../../jobs/daily_summary.py).
2. **Per-member email matches per-member `chat_id`.** Two caregivers each get their own digest. No "primary parent forwards to secondary parent" anti-pattern. The schema shape is already established by `members.chat_id` — `members.email` is a clean parallel.
3. **Resend over Gmail-SMTP / SendGrid.** Gmail SMTP via founder account does not have a multi-tenancy story (single sender identity, founder rate limits, no clean Alpha handoff). SendGrid is mature but heavier. Resend's API is one POST per send, the free tier comfortably covers ≤15 families × daily digest, and the upgrade path is just a billing flip.
4. **Newsletters only, not "any message."** Scoping the column to newsletter delivery prevents an architectural mistake where someone later tries to send a memory-confirmation prompt via email (which would silently drop the Edit/Save buttons). The column name `newsletter_channel` is deliberately narrow.

---

## Trade-offs (named, not silent)

**1. Email deliverability is now a thing we own.** Resend requires verifying a sending domain (SPF + DKIM DNS records). Until that is set up, email sends from the default `onboarding@resend.dev` test address, which lands in spam for most recipients. **Mitigation:** the ADR includes domain-verification as a documented step in the rollout checklist. Until verified, families using `email` channel will know they need to whitelist the sender.

**2. PII in the email body.** Inbox previews on iOS/Android leak the first ~100 chars of the body to anyone glancing at a lock screen. **Mitigation:** subject line says `"Your moon_baby daily summary — Wed May 24"` with no baby name. Body leads with the date and totals, baby name appears only after the first 100 chars. Documented in [`jobs/email_delivery.py`](../../jobs/email_delivery.py) and tested.

**3. `members.email` is PII stored in cleartext.** Same treatment as `members.name` — it's identifying but not a credential. Google OAuth tokens stay encrypted (those *are* credentials). **Mitigation:** the same RLS policy that scopes `members` rows by `family_id` also protects email. Audit-log entries that reference email mask the local-part (`h***@example.com`).

**4. Resend API is a third-party dependency.** A Resend outage means no email digest until they recover. **Mitigation:** the dispatch logic is fail-soft — if email send fails for a member, we fall back to Telegram for that member when the family channel is `both`; for `email`-only families, we log the failure and retry on the next scheduler tick (newsletter idempotency is already keyed on `(family_id, date)`, so a retry doesn't duplicate). The `newsletters.sent_at` field only updates on at-least-one-channel success.

**5. No HTML email yet.** Plain-text first, with a minimal HTML wrapper for line breaks and a footer. No images, no logos, no CTA buttons. **Mitigation:** if/when the newsletter wants charts or a "this week's milestones" gallery, that becomes a Sprint 3+ feature with its own ADR. Today's content is dense numbers — rich HTML would be over-engineering.

---

## Quiet hours

Email is **not** subject to the 00:00–06:00 quiet-hours rule. The rule exists to prevent push notifications waking a sleeping parent. The daily summary fires at 8pm local — already inside waking hours. Email sits in the inbox until the parent opens it, so the asynchrony already handles "don't surprise me at 3am."

If a future detector message ever ships via email, **it must respect quiet hours at the send layer** — not at the inbox layer — because Apple Mail / Gmail still push notifications by default. That is out of scope here; the column is `newsletter_channel`, not `notification_channel`.

---

## Consequences

- New migration: [`data/migrations/007_newsletter_email.sql`](../../data/migrations/007_newsletter_email.sql).
- New column: `members.email TEXT NULL` (lowercase + format CHECK).
- New column: `families.newsletter_channel TEXT NOT NULL DEFAULT 'telegram'` (CHECK in `telegram` | `email` | `both`).
- New module: [`jobs/email_delivery.py`](../../jobs/email_delivery.py).
- Updated dispatch logic in [`jobs/daily_summary.py`](../../jobs/daily_summary.py).
- Updated [`scripts/provision_user.py`](../../scripts/provision_user.py) to collect email + channel.
- Updated `.env.example`: `RESEND_API_KEY`, `NEWSLETTER_FROM_EMAIL`.
- Updated [Fiona Switchover Gate](../fiona-switchover-gate.md) Criterion 3.4 — verifies the *configured* channel, not specifically Telegram.

---

## Alternatives considered (and rejected)

- **Replace Telegram entirely.** Rejected. The Edit/Save/Skip flow on memory proposals cannot live in email — it needs inline buttons. Losing Telegram would force a re-architecture of memory confirmation. Goal-1 portfolio risk: a half-working email-only build looks worse than a working dual-channel build.
- **Gmail SMTP via founder account.** Rejected. Zero cost, but the sending identity is `hale@gmail.com`, which doesn't scale past PoC, has no DKIM story, and creates an awkward "is this Hale or the app?" UX for non-founder families.
- **Generic `member_communication_channel` column.** Rejected. Tempting abstraction, but it would let future code accidentally send a memory-confirmation prompt via email — dropping the inline buttons silently. Scoping the column to newsletters specifically is the safer design.
- **Encrypt `members.email` at rest.** Rejected as over-engineering. Email addresses are PII but not credentials. Same risk profile as `members.name`. If we ever store more sensitive identifiers (SSNs, payment details), we encrypt those — not retrofit encryption everywhere.

---

## Tripwire for revisiting

- If the daily-summary delivery success rate (telegram + email combined) drops below 95% across any 7-day window with >5 families.
- If a second message *type* (gap alert, milestone reminder, weekly newsletter) requests email delivery — at that point, generalize the column rather than adding a second narrow one.
- If Resend's free-tier ceiling becomes a real constraint (≥80 emails/day average sustained).
