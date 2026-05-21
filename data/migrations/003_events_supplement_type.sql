-- Migration: 003_events_supplement_type
-- Sprint: 2
-- Added: 2026-05-20
-- Purpose: Vitamin D and Vitamin K logging (Sprint 2 §2d, §2e) need to live
--          somewhere. We extend events.event_type rather than creating a
--          parallel supplement_log table. See docs/decisions/0001-supplement-event-type.md
--          for the full rationale (unified timeline for the daily summary,
--          single RLS policy, fewer joins) and the named trade-off
--          (vitamin-specific reporting requires a parsed_data->>'kind' filter).
-- Pattern: events.parsed_data carries {kind: 'vitamin_d' | 'vitamin_k', dose?: ...}.
-- Notes:
--   - Original CHECK was: CHECK (event_type IN ('feed', 'sleep', 'diaper'))
--   - Postgres auto-names the constraint `events_event_type_check`; we drop
--     and recreate it with the expanded list.
--   - Existing rows are unaffected (none use 'supplement' yet).

ALTER TABLE events DROP CONSTRAINT events_event_type_check;
ALTER TABLE events ADD CONSTRAINT events_event_type_check
    CHECK (event_type IN ('feed', 'sleep', 'diaper', 'supplement'));
