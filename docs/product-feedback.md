# moon_baby — Product Feedback Log

A running log for Hale and Fiona to capture observations, bugs, and ideas from real daily use. This is the fastest path from "something felt off" to a filed improvement. No technical knowledge needed to add an entry — just copy the template and fill it in.

**Last updated:** 2026-05-14

---

## How to Add a Note

Copy the template below, paste it at the top of the relevant section, and fill it in. Keep it short — a sentence or two is fine. The goal is to capture the observation while it's fresh, not to write a spec.

```
---
**Date:** YYYY-MM-DD  
**Who:** Hale / Fiona  
**Category:** Data Quality / Agent Behavior / Feature / Bug / UX  
**Priority:** High / Medium / Low  
**Status:** Open  

**What happened:**  
[Describe what the agent did or didn't do]

**What should have happened:**  
[Expected behavior]

**Notes:**  
[Any extra context — feeding mode, time of day, exact phrasing used, etc.]

---
```

---

## Data Quality

> This section covers issues where incomplete or ambiguous voice input results in missing or inaccurate logged data. These are high-priority — data quality is the core trust signal for the product. If parents can't trust the reports, the newsletter and analytics have no value.

---
**Date:** 2026-05-14  
**Who:** Hale  
**Category:** Data Quality / Agent Behavior  
**Priority:** High  
**Status:** Open  

**What happened:**  
Said "feeding started at 8pm" — the agent confirmed a feed was logged but didn't ask for the missing fields (oz for bottle, duration/side for breast). The resulting log is incomplete.

**What should have happened:**  
The agent should detect that a key field is missing and ask exactly one clarifying follow-up question before confirming the log:
- Breastfeeding: *"Which side did she nurse on, and for how long?"*
- Bottle: *"How many oz did she take?"*
- Combo: *"Was this a breast or bottle feed?"*

Only one question at a time — don't overwhelm a parent who's holding a baby. If there are multiple missing fields, ask for the most important one first, then confirm the log, and optionally ask for the second field in the same reply.

**Notes:**  
This is the highest-priority data quality issue. Incomplete feed logs break the gap detection logic and make the weekly report untrustworthy. The fix belongs in the system prompt's logging instructions.

---

## Agent Behavior

> Issues with how the agent parses, responds, or interprets input — not data quality specifically, but how the agent conducts itself.

*(No entries yet — add yours here)*

---

## Feature Requests

> Ideas for new capabilities, not yet on the roadmap.

---
**Date:** 2026-05-14  
**Who:** Hale  
**Category:** Feature / Agent Behavior  
**Priority:** High  
**Status:** Open  

**What happened:**  
OpenCLAW uses a core identity markdown file that the agent reads on every session, allowing it to accumulate knowledge about the user over time and adapt its behavior accordingly.

**What should happen:**  
Each family unit should have a living `family_memory.md` file that the agent reads as part of its system prompt context and updates over time. This gives the agent adaptive intelligence on top of raw event logging.

Examples of what it should learn and retain:
- *Baby patterns:* "Goldie typically feeds every 2–2.5 hours during the day, sleeps in 3-hour stretches at night"
- *Family preferences:* "Fiona prefers brief responses; Hale likes more detail"
- *Common phrasing:* "When Hale says 'she went down', he means sleep, not diaper"
- *Anomalies worth remembering:* "Goldie had a growth spurt week 6 — feeds increased to every 90 min for 3 days"
- *Pediatrician notes:* "Dr. Smith said to watch weight gain at 2-month visit"

**Implementation note:**  
This maps to the same auto-memory pattern used in Cowork (MEMORY.md + per-topic files). Each family gets a `family_memory/` directory with structured memory files. The agent reads relevant files on each session and can propose updates to the founder for review before writing. Writing directly to memory should be gated — agent proposes, founder or parent confirms.

**Why it matters:**  
This is the feature that makes moon_baby feel like it *knows* your baby, not just logs events. It's the compounding value that makes the product harder to leave over time.

---

---

## Bugs

> Something broke, produced an error, or behaved unexpectedly.

*(No entries yet — add yours here)*

---

## UX / Onboarding

> Friction points in the setup flow, the conversation interface, or day-to-day use.

*(No entries yet — add yours here)*

---

## Shipped / Closed

> Resolved entries, kept for reference.

*(Nothing shipped yet — entries will move here as they're addressed)*
