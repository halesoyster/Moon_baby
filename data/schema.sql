-- moon_baby — Database Schema
-- Version: 0.4.1
-- Dialect: PostgreSQL (Supabase)
-- Updated: 2026-05-24
--
-- This file is the source of truth for what the database currently is.
-- data/migrations/*.sql is the source of truth for how it got there.
-- When a migration lands, this file is updated in the same commit.
--
-- Privacy model: family_id is the isolation boundary.
-- Every table that holds user data is scoped by family_id.
-- Row Level Security (RLS) is enabled on all user-data tables.
-- The application sets app.current_family_id at the start of every request.
-- Postgres enforces the boundary at the DB layer — application bugs cannot
-- leak cross-family data.
--
-- No unscoped queries. No cross-family joins. Ever.

-- Enable pgcrypto for gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS pgcrypto;


-- ============================================================
-- FAMILIES
-- The unit of privacy isolation. One family = one baby + all
-- their caregivers. All event and conversation data is scoped
-- to a family_id.
-- ============================================================

CREATE TABLE families (
    family_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    baby_name           TEXT NOT NULL,
    baby_dob            DATE NOT NULL,

    -- Agent customization (structured schema — no free text reaches the prompt)
    agent_name          TEXT NOT NULL DEFAULT 'Luna',
    persona_tone        TEXT NOT NULL DEFAULT 'warm_encouraging'
                            CHECK (persona_tone IN ('warm_encouraging', 'clinical_precise', 'friendly_casual')),
    preferred_sources   JSONB NOT NULL DEFAULT '["AAP"]',
    newsletter_frequency TEXT DEFAULT 'weekly'
                            CHECK (newsletter_frequency IN ('daily', 'weekly', 'monthly', 'none')),

    -- Delivery channel for the daily-summary / weekly newsletter.
    -- Scope: newsletters only. Detector messages, gap alerts, and the
    -- Edit/Save/Skip memory-confirmation flow always use Telegram because
    -- they require inline keyboards. See ADR-0002 (Migration 007).
    newsletter_channel  TEXT NOT NULL DEFAULT 'telegram'
                            CHECK (newsletter_channel IN ('telegram', 'email', 'both')),

    -- Daily-summary depth (email only — Telegram is always brief).
    -- 'brief' = KPI cards + prose only. 'detailed' = appends chronological
    -- per-type event list with member attribution. Migration 008.
    daily_detail        TEXT NOT NULL DEFAULT 'brief'
                            CHECK (daily_detail IN ('brief', 'detailed')),

    alert_threshold_hours INTEGER NOT NULL DEFAULT 2,

    -- Feeding mode: drives parsing context + reminder auto-provisioning
    feeding_mode        TEXT NOT NULL DEFAULT 'breastfeeding_only'
                            CHECK (feeding_mode IN (
                                'breastfeeding_only',
                                'bottle_breastmilk',
                                'combo',
                                'formula_only'
                            )),

    -- IANA tz string; drives quiet-hours + scheduled-detector firing.
    -- Asked at onboarding via scripts/provision_user.py. Migration 002.
    timezone            TEXT NOT NULL DEFAULT 'America/Denver',

    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE families ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON families
    USING (family_id = current_setting('app.current_family_id')::uuid);


-- ============================================================
-- MEMBERS
-- Individual caregivers within a family. Each has their own
-- Telegram chat_id and conversation thread, but all share the
-- family's event store and adaptive memory.
-- ============================================================

CREATE TABLE members (
    member_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id           UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    chat_id             TEXT NOT NULL UNIQUE,   -- Telegram chat_id; primary routing key
    name                TEXT NOT NULL,
    -- Newsletter recipient email. Nullable — a family on 'telegram' channel
    -- needs no email; a member on a 'both'-channel family without an email
    -- falls back to Telegram. Lowercase + format-checked at the DB layer;
    -- real validation is Pydantic EmailStr. See ADR-0002 (Migration 007).
    email               TEXT
                            CHECK (
                                email IS NULL
                                OR (
                                    email = lower(email)
                                    AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'
                                )
                            ),
    role                TEXT NOT NULL DEFAULT 'parent'
                            CHECK (role IN ('parent', 'nanny', 'grandparent', 'other')),

    -- Google OAuth (encrypted at application layer; never SELECT * in app code)
    google_oauth_token  TEXT,
    google_token_expiry TIMESTAMPTZ,

    -- Edit-flow state machine (Sprint 2 §3, migration 004).
    -- When pending_edit_id is non-null and pending_edit_started_at is within
    -- the 5-min window, the next inbound message from this member is treated
    -- as the new proposed_text for the referenced pending_memories row.
    -- FK to pending_memories(pending_id) added via ALTER TABLE below
    -- (pending_memories is defined later in this file).
    pending_edit_id          UUID,
    pending_edit_started_at  TIMESTAMPTZ,

    active              BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE members ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON members
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_members_chat_id ON members(chat_id);
CREATE INDEX idx_members_family  ON members(family_id);
CREATE INDEX idx_members_pending_edit
    ON members(pending_edit_id) WHERE pending_edit_id IS NOT NULL;


-- ============================================================
-- EVENTS
-- All logged baby events (feeds, sleeps, diapers). Written to
-- the family's shared store regardless of which member logged it.
-- Attribution preserved via logged_by_member_id.
-- raw_transcript purged after 90 days (scheduled job).
-- ============================================================

CREATE TABLE events (
    event_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id           UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    logged_by_member_id UUID NOT NULL REFERENCES members(member_id),

    -- 'supplement' added in migration 003 for vitamin D/K logging.
    -- See docs/decisions/0001-supplement-event-type.md for rationale.
    event_type          TEXT NOT NULL CHECK (event_type IN ('feed', 'sleep', 'diaper', 'supplement')),
    event_timestamp     TIMESTAMPTZ NOT NULL,  -- when the event happened (not when logged)
    raw_transcript      TEXT,                  -- voice memo transcript; purged after 90 days
    parsed_data         JSONB NOT NULL,        -- FeedData | SleepData | DiaperData

    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE events ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON events
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_events_family_time ON events(family_id, event_timestamp DESC);
CREATE INDEX idx_events_type_time   ON events(family_id, event_type, event_timestamp DESC);


-- ============================================================
-- CONVERSATIONS
-- Per-member chat history with the agent. Each member has their
-- own thread. The agent reads from the shared events table for
-- context — not from other members' conversations.
-- ============================================================

CREATE TABLE conversations (
    message_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id           UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    member_id           UUID NOT NULL REFERENCES members(member_id) ON DELETE CASCADE,
    role                TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content             TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON conversations
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_conversations_member ON conversations(member_id, created_at DESC);
CREATE INDEX idx_conversations_family ON conversations(family_id, created_at DESC);


-- ============================================================
-- FAMILY MEMORY
-- One row per family. The agent reads content on every session
-- start and injects it into the system prompt. Updated only
-- after a parent confirms a pending memory proposal.
-- ============================================================

CREATE TABLE family_memory (
    family_id       UUID PRIMARY KEY REFERENCES families(family_id) ON DELETE CASCADE,
    content         TEXT NOT NULL DEFAULT '',   -- full family_memory.md markdown
    entry_count     INTEGER NOT NULL DEFAULT 0,
    schema_version  INTEGER NOT NULL DEFAULT 1,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE family_memory ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON family_memory
    USING (family_id = current_setting('app.current_family_id')::uuid);


-- ============================================================
-- FAMILY MEMORY ARCHIVE
-- Archived entries that have aged out of the live agent context
-- (50-entry threshold; oldest 10 archived on parent confirmation).
-- Retained for future search; NEVER injected into the system prompt.
-- Sprint 2 §5b, migration 005.
-- ============================================================

CREATE TABLE family_memory_archive (
    archive_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id           UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    archived_section    TEXT NOT NULL CHECK (archived_section IN (
                            'baby_patterns', 'what_works',
                            'what_doesnt_work', 'family_preferences'
                        )),
    archived_text       TEXT NOT NULL,
    original_created_at TIMESTAMPTZ,           -- best-effort; NULL if unknown
    archived_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE family_memory_archive ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON family_memory_archive
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_archive_family_time ON family_memory_archive(family_id, archived_at DESC);


-- ============================================================
-- PENDING MEMORIES
-- Draft memory proposals awaiting parent confirmation.
-- Written by the agent; confirmed or rejected via Telegram.
-- Auto-expires after 48 hours if no response.
-- ============================================================

CREATE TABLE pending_memories (
    pending_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id       UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,

    -- Who/what generated this proposal
    proposed_by     TEXT NOT NULL DEFAULT 'agent',  -- 'agent' or member_id string
    detector_id     TEXT,                           -- NULL for learned patterns

    -- The proposal
    section         TEXT NOT NULL CHECK (section IN (
                        'baby_patterns', 'what_works',
                        'what_doesnt_work', 'family_preferences'
                    )),
    proposed_text   TEXT NOT NULL,

    -- Lifecycle
    status          TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'confirmed', 'rejected', 'expired')),
    confirmed_by    UUID REFERENCES members(member_id),  -- NULL until acted on
    expires_at      TIMESTAMPTZ NOT NULL DEFAULT NOW() + INTERVAL '48 hours',

    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE pending_memories ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON pending_memories
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_pending_family_status ON pending_memories(family_id, status, expires_at);

-- Deferred FK from members.pending_edit_id → pending_memories(pending_id).
-- Declared here (not inline on the members table) because members is created
-- earlier in this file, before pending_memories exists. Migration 004 adds
-- this constraint inline against the live DB because both tables already
-- exist there. See data/migrations/004_member_edit_state.sql.
ALTER TABLE members
    ADD CONSTRAINT members_pending_edit_id_fkey
    FOREIGN KEY (pending_edit_id) REFERENCES pending_memories(pending_id)
    ON DELETE SET NULL;


-- ============================================================
-- DETECTORS
-- Per-family configuration for built-in pattern detectors.
-- Seeded at family provisioning; parents can tune thresholds
-- via confirmed memory proposals over time.
-- ============================================================

CREATE TABLE detectors (
    detector_id     TEXT NOT NULL,
    family_id       UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,

    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    threshold_value NUMERIC,             -- hours, count, or minutes depending on detector
    quiet_start     TIME DEFAULT '00:00',
    quiet_end       TIME DEFAULT '06:00',
    last_fired_at   TIMESTAMPTZ,

    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (detector_id, family_id)
);

ALTER TABLE detectors ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON detectors
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_detectors_family ON detectors(family_id, enabled);


-- ============================================================
-- SCHEDULED REMINDERS
-- User-configured recurring notifications. Provisioned at
-- onboarding based on feeding_mode; parents can add/remove.
-- Structured schema — no custom cron expressions exposed.
-- ============================================================

CREATE TABLE scheduled_reminders (
    reminder_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id       UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    reminder_type   TEXT NOT NULL CHECK (reminder_type IN (
                        'daily_summary', 'weekly_newsletter',
                        'medication', 'feed_check', 'custom'
                    )),
    name            TEXT NOT NULL,
    frequency       TEXT NOT NULL CHECK (frequency IN (
                        'once_daily', 'twice_daily', 'weekly', 'monthly'
                    )),
    time_of_day     TEXT,              -- HH:MM (24h)
    day_of_week     TEXT,              -- for weekly: 'monday', 'sunday', etc.
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    notes           TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE scheduled_reminders ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON scheduled_reminders
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_reminders_family ON scheduled_reminders(family_id, active);


-- ============================================================
-- NEWSLETTERS
-- Generated digests. Linked to family; not member-specific.
-- ============================================================

CREATE TABLE newsletters (
    newsletter_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id       UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    frequency       TEXT NOT NULL,
    period_start    DATE NOT NULL,
    period_end      DATE NOT NULL,
    content         TEXT NOT NULL,     -- generated markdown or HTML
    sent_at         TIMESTAMPTZ,       -- NULL = not yet sent
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE newsletters ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON newsletters
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX idx_newsletters_unsent ON newsletters(family_id, sent_at) WHERE sent_at IS NULL;


-- ============================================================
-- AUDIT LOG
-- Append-only. Logs all settings changes and memory writes.
-- family_id is not a FK — survives family deletion for compliance.
-- Never delete rows from this table.
-- ============================================================

CREATE TABLE audit_log (
    log_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id       UUID NOT NULL,     -- intentionally not a FK
    member_id       UUID,              -- who acted (NULL = system / scheduled job)
    action          TEXT NOT NULL,     -- e.g. 'memory_confirmed', 'detector_threshold_updated'
    field_changed   TEXT,
    old_value       TEXT,              -- masked for sensitive fields
    new_value       TEXT,              -- masked for sensitive fields
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- No RLS on audit_log — service role only; never exposed via app queries
CREATE INDEX idx_audit_family_time ON audit_log(family_id, created_at DESC);


-- ============================================================
-- SEED: DEFAULT DETECTORS
-- Inserted via application provisioning script, not here.
-- Reference: scripts/provision_user.py seeds these rows
-- for each new family based on feeding_mode.
--
-- Detector IDs: feed_gap | feed_count_eod | diaper_wet_low |
--               awake_window | vitamin_d | vitamin_k | data_freshness
-- ============================================================


-- ============================================================
-- APP ROLE — RLS enforcement
-- The webhook connects as `postgres` (superuser, BYPASSRLS) but
-- switches to `moon_baby_app` at the start of every request via
-- SET LOCAL ROLE. moon_baby_app has no BYPASSRLS, so the policies
-- above are actually enforced. The role is NOLOGIN — it can only
-- be assumed via SET ROLE from a connection authenticated as
-- another role.
--
-- See api/middleware.py and docs/issues/rls-enforcement.md.
-- ============================================================

CREATE ROLE moon_baby_app NOLOGIN;

GRANT USAGE ON SCHEMA public TO moon_baby_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO moon_baby_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO moon_baby_app;

-- The connecting role needs membership in moon_baby_app to SET ROLE
-- into it. On Supabase, `postgres` is not a true superuser, so this
-- explicit grant is required.
GRANT moon_baby_app TO postgres;


-- ============================================================
-- resolve_family_by_chat_id — pre-RLS lookup
-- The Telegram chat_id → family_id mapping has to happen BEFORE
-- the RLS context is set (we need family_id to set the context).
-- SECURITY DEFINER lets this one function execute as its owner
-- (postgres, BYPASSRLS) so the lookup works under moon_baby_app.
-- It only returns the row matching the supplied chat_id, which
-- by definition is the requesting user's own row.
--
-- This is the ONLY sanctioned bypass of RLS in the request path.
-- ============================================================

CREATE OR REPLACE FUNCTION resolve_family_by_chat_id(p_chat_id TEXT)
RETURNS TABLE(family_id UUID, member_id UUID)
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT family_id, member_id
    FROM members
    WHERE chat_id = p_chat_id AND active = TRUE
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION resolve_family_by_chat_id(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_family_by_chat_id(TEXT) TO moon_baby_app;
