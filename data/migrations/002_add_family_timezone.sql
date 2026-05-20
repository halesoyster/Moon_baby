-- Migration: 002_add_family_timezone
-- Sprint: 2
-- Added: 2026-05-20
-- Purpose: Quiet-hours enforcement and detector firing must operate in each
--          family's local time. Without an IANA timezone on the families row,
--          "quiet hours 00:00–06:00" is ambiguous (server time vs. local) and
--          scheduled detectors (e.g. feed_count_eod at 8pm local) cannot fire
--          correctly across families.
-- Pattern: IANA tz string (e.g. 'America/Denver', 'America/New_York').
-- Default: 'America/Denver' — backfills the founder family (Hale + Fiona).
--          New families set this via scripts/provision_user.py at onboarding.
-- Run as: service role, once, against Supabase. Idempotent guard included.

ALTER TABLE families
    ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT 'America/Denver';

COMMENT ON COLUMN families.timezone IS
    'IANA tz string. Drives quiet-hours evaluation and scheduled-detector firing. Asked at onboarding; defaults to America/Denver for the founder family.';
