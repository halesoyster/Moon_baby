-- Migration: 007_newsletter_email
-- Sprint: 2.5 (mid-Sprint-2 addition, 2026-05-24)
-- Added: 2026-05-24
-- ADR: docs/decisions/0006-newsletter-delivery-channels.md
-- Purpose: Add email as a newsletter delivery channel alongside Telegram.
--          The daily-summary newsletter currently delivers to Telegram only.
--          Founder dogfooding surfaced that digests are hard to re-find in a
--          chat full of voice-memo replies — email is the right surface for
--          a digest, Telegram is the right surface for conversational logging.
--
-- Two columns:
--   - members.email TEXT NULL — per-member recipient. Mirrors members.chat_id.
--     Nullable so existing rows are not retroactively invalid; a member without
--     an email falls back to Telegram when the family channel is 'both'.
--   - families.newsletter_channel TEXT NOT NULL DEFAULT 'telegram' — selects
--     which channel(s) the daily-summary job uses for this family.
--
-- Security note (oversight area):
--   1. members.email is PII but not a credential. Stored cleartext, same as
--      members.name. Protected by the same RLS policy that scopes members
--      rows by family_id. Audit-log entries referencing email mask the
--      local-part (h***@example.com) — enforced at the application layer.
--   2. The CHECK constraint on email format is a coarse server-side sanity
--      check. Real validation lives at the model layer (Pydantic EmailStr).
--      The DB CHECK prevents a stray ALTER or manual INSERT from landing
--      obviously-malformed data; it is not a security boundary.
--   3. The newsletter_channel CHECK constrains the value set to a known
--      enum. Same pattern as persona_tone and newsletter_frequency.
--
-- Scope discipline (named, not silent):
--   This column is NOT a generic "communication channel" — it is specifically
--   the newsletter channel. Detector messages, gap alerts, memory-confirmation
--   prompts, and the Edit/Save/Skip flow all stay on Telegram because they
--   require inline keyboards that email cannot render. The column name is
--   deliberately narrow to prevent future code from accidentally routing
--   interactive prompts through email and silently dropping the buttons.
--
-- Pattern: nullable text column with format CHECK + lowercase normalization;
--          enum-style TEXT column with a CHECK constraint and a non-null
--          default that preserves current behavior for existing families.

-- ---------------------------------------------------------------------------
-- members.email
-- ---------------------------------------------------------------------------

ALTER TABLE members
    ADD COLUMN IF NOT EXISTS email TEXT;

-- Coarse format sanity check. Real validation is at the Pydantic layer.
-- Allows NULL (no email recorded yet). When set, must contain '@' and a dot
-- in the domain, and be lowercase (matching what the app normalizes on write).
ALTER TABLE members
    DROP CONSTRAINT IF EXISTS members_email_format_chk;

ALTER TABLE members
    ADD CONSTRAINT members_email_format_chk
    CHECK (
        email IS NULL
        OR (
            email = lower(email)
            AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'
        )
    );

COMMENT ON COLUMN members.email IS
    'Per-member email for newsletter delivery. Nullable. Lowercase. Used only when families.newsletter_channel is ''email'' or ''both''. PII but not a credential — RLS-scoped, not encrypted. See ADR-0006.';


-- ---------------------------------------------------------------------------
-- families.newsletter_channel
-- ---------------------------------------------------------------------------

ALTER TABLE families
    ADD COLUMN IF NOT EXISTS newsletter_channel TEXT NOT NULL DEFAULT 'telegram';

ALTER TABLE families
    DROP CONSTRAINT IF EXISTS families_newsletter_channel_chk;

ALTER TABLE families
    ADD CONSTRAINT families_newsletter_channel_chk
    CHECK (newsletter_channel IN ('telegram', 'email', 'both'));

COMMENT ON COLUMN families.newsletter_channel IS
    'Newsletter delivery channel for this family. ''telegram'' (default, current behavior), ''email'' (Resend), or ''both''. Scoped to newsletters only — detector messages and memory-confirmation prompts always go to Telegram. See ADR-0006.';
