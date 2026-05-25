-- Migration: 008_family_daily_detail
-- Sprint: 2.5 (email v1.x follow-on, 2026-05-24)
-- Added: 2026-05-24
-- Purpose: Per-family preference for daily-summary depth. 'brief' (default)
--          keeps the calm magazine layout — KPI cards + prose + highlights.
--          'detailed' appends a chronological event list (per type, with
--          member attribution) modeled on OpenCLAW's "Daily Detail" section.
--
-- Why per-family: founder feedback (2026-05-24) — "I like the brevity, but
--   some may want the added detail to check if anything was missed for
--   tracking." Two real use cases, one product: skim-and-trust vs. audit-
--   the-log. A column is cheaper than two products.
--
-- Scope: this affects ONLY the daily-summary email's HTML rendering. The
--   text/plain part stays brief (Telegram already serves the same content).
--   Weekly newsletter (Sprint 3) will get its own depth treatment.
--
-- Pattern: enum-style TEXT column with CHECK constraint, non-null with a
--   default that preserves current behavior for existing families.

ALTER TABLE families
    ADD COLUMN IF NOT EXISTS daily_detail TEXT NOT NULL DEFAULT 'brief';

ALTER TABLE families
    DROP CONSTRAINT IF EXISTS families_daily_detail_chk;

ALTER TABLE families
    ADD CONSTRAINT families_daily_detail_chk
    CHECK (daily_detail IN ('brief', 'detailed'));

COMMENT ON COLUMN families.daily_detail IS
    'Daily-summary depth. ''brief'' = KPI cards + prose only (default). ''detailed'' = appends a chronological per-type event list with member attribution. Mirrors OpenCLAW Daily Detail pattern. Email-only — Telegram delivery is always brief.';
