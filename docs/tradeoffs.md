# moon_baby — Documented Trade-offs

Per CLAUDE.md reconciliation rule: every shortcut taken for speed is named here with a roadmap line.
A documented trade-off reads as "informed decision"; an undocumented one reads as "tech debt missed."

---

## T1 — Sonnet tool-loop cost vs. v1 Sonnet+Haiku split

**Sprints:** 1–3 (introduced Sprint 1, accepted through Sprint 3)

**What:** The v1 pipeline ran one Sonnet call (agent reply) + one cheap Haiku call (event extraction).
The v2 tool-loop runs Sonnet for the full turn including tool calls, eliminating Haiku from the
live path. At 1–3 tool calls per turn, this costs roughly 2–4× more per message than v1.

**Why accepted:** At Alpha scale (2–5 families, low message volume), the absolute dollar cost is
negligible. The capability gain — act + retrieve in one turn, timezone-correct logging, correction
primitive — is substantial. The split-brain architecture was the primary source of logging bugs (K0).

**Roadmap:** Sprint 4 — profile real usage and schedule a Haiku fast-path for pure-logging voice
memos (short message, no advice question, no correction signal). Pre-classify with a regex heuristic
and route to the cheaper Haiku extractor for obvious cases.

---

## T2 — Recent-events context still pre-injected into system prompt

**Sprints:** 1–2 (inherited from v1; not yet changed)

**What:** `load_recent_events_summary` still injects the last 24h of events into every system prompt,
even though the agent can now call `query_events` for retrieval. This means every turn pays the token
cost of the events context regardless of whether the turn needs it.

**Why accepted:** Removing the pre-injection risks regressions in advice quality (the agent currently
uses that context for "just so you know, the last feed was X hours ago" proactive notes). Safer to
leave it until the agent's `query_events` usage is well-characterized in prod.

**Roadmap:** Sprint 4 — once tool usage data is available, evaluate dropping the pre-injected summary
and letting the agent fetch on demand. Could also make the injection conditional on message type.

---

## T3 — Haiku extractor/corrector backstops still active

**Sprints:** 1–3 (intentional transition guardrail)

**What:** `_extract_and_confirm` and `_maybe_apply_correction` still run on every turn where the
agent took no data action (i.e., gave advice or chit-chat without logging). The agent loop is
authoritative when it acts; the backstops are a reliability net for turns it doesn't.

**Why accepted:** Logging reliability is the #1 product guarantee. The two-path approach (tool loop
primary, Haiku backstop) is belt-and-suspenders during the transition and prevents any regression
while the tool path accumulates track record.

**Roadmap:** Sprint 4 — after a sustained run with observability metrics showing tool-path coverage
≥ v1 reliability, retire the Haiku corrector from the live path. Keep `event_extractor` available
to `eod_recap` reconciliation job as a permanent reconciliation safety net (different use case).

---

## T4 — propose_memory sends keyboard as a separate Telegram message

**Sprints:** 2+ (Sprint 2 introduce)

**What:** When the agent calls `propose_memory`, the Save/Edit/Skip keyboard is sent as a second
Telegram message after the agent's conversational reply, not inline with the reply. This means
the caregiver sees two messages: the reply + a separate proposal prompt.

**Why accepted:** The existing memory confirmation flow (from detectors and the observer job) already
uses this two-message pattern; staying consistent reduces code divergence. The inline alternative
would require the agent to be the last thing sent (no room for reply text) or a complex message-edit
flow.

**Roadmap:** Sprint 3 — evaluate whether the two-message UX feels natural with real users. If Hale
or Fiona find it jarring, explore merging reply + keyboard into one message using a fixed footer
structure.
