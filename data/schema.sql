-- moon_baby — Database Schema
-- Version: 0.1.0 (Alpha)
-- Dialect: SQLite (upgrade to Postgres before Beta)
--
-- Privacy model: family_id is the isolation boundary.
-- Every table that holds user data is scoped by family_id.
-- No unscoped queries. No cross-family joins. Ever.


-- ============================================================
-- FAMILIES
-- The unit of privacy isolation. One family = one baby + all
-- their caregivers. All event and conversation data is scoped
-- to a family_id.
-- ============================================================

CREATE TABLE families (
    family_id           TEXT PRIMARY KEY,
    baby_name           TEXT NOT NULL,
    baby_dob            DATE NOT NULL,

    -- Agent customization (structured schema — no free text reaches the prompt)
    agent_name          TEXT NOT NULL DEFAULT 'Luna',
    persona_tone        TEXT NOT NULL DEFAULT 'warm_encouraging'
                            CHECK (persona_tone IN ('warm_encouraging', 'clinical_precise', 'friendly_casual')),
    preferred_sources   TEXT NOT NULL DEFAULT '["AAP"]',  -- JSON array of source keys
    newsletter_frequency TEXT DEFAULT 'weekly'
                            CHECK (newsletter_frequency IN ('daily', 'weekly', 'monthly', 'none')),
    alert_threshold_hours INTEGER NOT NULL DEFAULT 2,

    -- Feeding mode: drives parsing context + reminder suggestions
    feeding_mode        TEXT NOT NULL DEFAULT 'breastfeeding_only'
                            CHECK (feeding_mode IN (
                                'breastfeeding_only',
                                'bottle_breastmilk',
                                'combo',
                                'formula_only'
                            )),

    created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- ============================================================
-- SCHEDULED REMINDERS
-- User-configured recurring tasks chosen from a pre-approved
-- list. No custom cron expressions — structured schema only.
-- Examples: daily summary, weekly digest, vitamin K drops reminder.
-- ============================================================

CREATE TABLE scheduled_reminders (
    reminder_id     TEXT PRIMARY KEY,
    family_id       TEXT NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    reminder_type   TEXT NOT NULL CHECK (reminder_type IN (
                        'daily_summary', 'weekly_newsletter',
                        'medication', 'feed_check', 'custom'
                    )),
    name            TEXT NOT NULL,              -- "Vitamin K drops", "Weekly digest"
    frequency       TEXT NOT NULL CHECK (frequency IN (
                        'once_daily', 'twice_daily', 'weekly', 'monthly'
                    )),
    time_of_day     TEXT,                       -- HH:MM (24h), e.g. "20:00"
    day_of_week     TEXT,                       -- for weekly: "monday", "sunday", etc.
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    notes           TEXT,                       -- e.g. "0.5ml oral drops with feed"
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_reminders_family ON scheduled_reminders(family_id, active);


-- ============================================================
-- MEMBERS
-- Individual caregivers within a family. Each has their own
-- Telegram chat_id and conversation thread, but all share the
-- family's event store.
-- ============================================================

CREATE TABLE members (
    member_id           TEXT PRIMARY KEY,
    family_id           TEXT NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    chat_id             TEXT NOT NULL UNIQUE,   -- Telegram chat_id; the routing key
    name                TEXT NOT NULL,
    role                TEXT NOT NULL DEFAULT 'parent'
                            CHECK (role IN ('parent', 'nanny', 'grandparent', 'other')),

    -- Google OAuth (token stored encrypted; never select * in application code)
    google_oauth_token  TEXT,                   -- AES-256 encrypted at application layer
    google_token_expiry TIMESTAMP,

    active              BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- ============================================================
-- EVENTS
-- All logged baby events (feeds, sleeps, diapers). Written to
-- the family's shared store regardless of which member logged it.
-- Attribution preserved via logged_by_member_id.
-- ============================================================

CREATE TABLE events (
    event_id            TEXT PRIMARY KEY,
    family_id           TEXT NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    logged_by_member_id TEXT NOT NULL REFERENCES members(member_id),

    event_type          TEXT NOT NULL CHECK (event_type IN ('feed', 'sleep', 'diaper')),
    event_timestamp     TIMESTAMP NOT NULL,     -- when the event happened (not when logged)
    raw_transcript      TEXT,                   -- original voice memo transcript; purge after 90 days
    parsed_data         TEXT NOT NULL,          -- JSON: FeedData | SleepData | DiaperData

    created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- ============================================================
-- CONVERSATIONS
-- Per-member chat history. Each member has their own thread.
-- The agent reads from the shared events table for context, not
-- from another member's conversation.
-- ============================================================

CREATE TABLE conversations (
    message_id          TEXT PRIMARY KEY,
    family_id           TEXT NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    member_id           TEXT NOT NULL REFERENCES members(member_id) ON DELETE CASCADE,
    role                TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content             TEXT NOT NULL,
    created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- ============================================================
-- NEWSLETTERS
-- Generated digests. Linked to family; not member-specific.
-- ============================================================

CREATE TABLE newsletters (
    newsletter_id       TEXT PRIMARY KEY,
    family_id           TEXT NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    frequency           TEXT NOT NULL,          -- daily | weekly | monthly
    period_start        DATE NOT NULL,
    period_end          DATE NOT NULL,
    content             TEXT NOT NULL,          -- generated markdown or HTML
    sent_at             TIMESTAMP,              -- NULL = not yet sent
    created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- ============================================================
-- AUDIT LOG
-- Append-only log of all settings changes. Never delete rows.
-- ============================================================

CREATE TABLE audit_log (
    log_id              TEXT PRIMARY KEY,
    family_id           TEXT NOT NULL,          -- not a FK — survives family deletion
    member_id           TEXT,                   -- who made the change (NULL = system)
    action              TEXT NOT NULL,          -- e.g. 'update_persona_tone', 'add_member'
    field_changed       TEXT,
    old_value           TEXT,                   -- masked for sensitive fields
    new_value           TEXT,                   -- masked for sensitive fields
    created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- ============================================================
-- INDEXES
-- Scoped by family_id on every table that will be queried at volume.
-- ============================================================

-- Events: most common queries are "all events for family, recent first"
-- and "all events of a type for family"
CREATE INDEX idx_events_family_time   ON events(family_id, event_timestamp DESC);
CREATE INDEX idx_events_type_time     ON events(family_id, event_type, event_timestamp DESC);

-- Members: primary lookup is chat_id → member → family
CREATE INDEX idx_members_chat_id      ON members(chat_id);
CREATE INDEX idx_members_family       ON members(family_id);

-- Conversations: load recent history for a member's thread
CREATE INDEX idx_conversations_member ON conversations(member_id, created_at DESC);
CREATE INDEX idx_conversations_family ON conversations(family_id, created_at DESC);

-- Newsletters: look up unsent newsletters for dispatch job
CREATE INDEX idx_newsletters_unsent   ON newsletters(family_id, sent_at) WHERE sent_at IS NULL;
