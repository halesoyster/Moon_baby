-- Migration: 009_invitations
-- Sprint: 3
-- Added: 2026-05-25
-- Purpose: Founder-initiated invitation flow (Sprint 3 Theme 1). Replaces the
--          manual "have the caregiver send /start to the bot first so I can
--          grab their chat_id" workflow with a one-shot deep-link redemption.
--          Founder runs scripts/invite_member.py → invitation row created,
--          deep link printed. Invitee taps t.me/<bot>?start=<code> → /start
--          handler in api/main.py claims the invitation and provisions the
--          member.
--
-- Security note (oversight area): invite_code is the entire authentication
--   token for the redemption. Mitigations:
--     1. 6-8 chars from a 32-char readable alphabet (~30-40 bits of entropy)
--     2. One-shot — claimed_at flips on first valid /start
--     3. 7-day expiry (configurable per-invitation; default in app code)
--     4. RLS bounds the blast radius even if a code leaks (the invitation is
--        scoped to a specific family_id; claiming it only adds the invitee to
--        THAT family, never any other)
--     5. Already-provisioned chat_id is rejected with a friendly reply, not
--        silently re-linked
--     6. Every claim attempt — success or failure — writes to audit_log so
--        abuse patterns surface early
--   Out of scope for Sprint 3: rate-limiting /start attempts (becomes a Beta
--   prereq). See docs/sprint3-brief.md "Threat-model notes".
--
-- Pattern: invite_code is the natural PK (it's the lookup key in /start <code>
--          handling). family_id FK with ON DELETE CASCADE so invitations
--          disappear if the family is deleted. role CHECK mirrors members.role.

CREATE TABLE IF NOT EXISTS invitations (
    invite_code            TEXT PRIMARY KEY,
    family_id              UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    name                   TEXT NOT NULL,
    role                   TEXT NOT NULL DEFAULT 'parent'
                               CHECK (role IN ('parent', 'nanny', 'grandparent', 'other')),
    email                  TEXT
                               CHECK (
                                   email IS NULL
                                   OR (
                                       email = lower(email)
                                       AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'
                                   )
                               ),
    created_by_member_id   UUID REFERENCES members(member_id) ON DELETE SET NULL,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at             TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days'),
    claimed_at             TIMESTAMPTZ,
    claimed_by_chat_id     TEXT,

    CONSTRAINT claimed_consistency CHECK (
        (claimed_at IS NULL AND claimed_by_chat_id IS NULL)
        OR (claimed_at IS NOT NULL AND claimed_by_chat_id IS NOT NULL)
    )
);

ALTER TABLE invitations ENABLE ROW LEVEL SECURITY;

-- moon_baby_app: SELECT + UPDATE scoped to current family. UPDATE is needed
-- to claim (set claimed_at + claimed_by_chat_id). INSERT happens from
-- scripts/invite_member.py which runs as postgres (founder tool, BYPASSRLS).
-- DELETE is intentionally not granted via RLS — invitations expire naturally.
CREATE POLICY invitation_select ON invitations
    FOR SELECT
    TO moon_baby_app
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE POLICY invitation_update ON invitations
    FOR UPDATE
    TO moon_baby_app
    USING (family_id = current_setting('app.current_family_id')::uuid)
    WITH CHECK (family_id = current_setting('app.current_family_id')::uuid);

-- postgres (BYPASSRLS) retains full access for the SECURITY DEFINER lookup
-- function below and for the founder CLI tool.

CREATE INDEX IF NOT EXISTS idx_invitations_family
    ON invitations(family_id);

CREATE INDEX IF NOT EXISTS idx_invitations_unclaimed
    ON invitations(family_id, expires_at)
    WHERE claimed_at IS NULL;

COMMENT ON TABLE invitations IS
    'Founder-initiated invitations. One-shot redemption via Telegram deep link. RLS scopes moon_baby_app to its own family_id; lookup by code (pre-RLS) goes through lookup_invitation_by_code (SECURITY DEFINER). See Sprint 3 brief Theme 1 + ADR-0005 (TBD).';
COMMENT ON COLUMN invitations.invite_code IS
    'Natural primary key. Generated app-side from a readable 32-char alphabet (no 0/O/1/I/l confusion). Format example: BABY-7K2A.';
COMMENT ON COLUMN invitations.claimed_by_chat_id IS
    'Telegram chat_id that redeemed the invitation. Audit-only — the live link from chat_id to family_id lives in members.chat_id.';

-- ---------------------------------------------------------------------------
-- SECURITY DEFINER lookup function — pre-RLS invitation read by code.
-- ---------------------------------------------------------------------------
-- Mirrors the pattern in resolve_family_by_chat_id: the /start <code> handler
-- needs to look up an invitation BEFORE any RLS context can be set, because
-- the incoming chat_id is not yet a member of any family. Returning the
-- family_id from this function lets the handler then call set_rls_context()
-- and do the claim under the moon_baby_app role.
--
-- This is the second (and so far only other) sanctioned RLS bypass. Like
-- resolve_family_by_chat_id, it is narrowly scoped: single-row lookup by
-- primary key, no joins, no projection beyond what the handler needs.

CREATE OR REPLACE FUNCTION lookup_invitation_by_code(p_code TEXT)
RETURNS TABLE (
    invite_code         TEXT,
    family_id           UUID,
    name                TEXT,
    role                TEXT,
    email               TEXT,
    expires_at          TIMESTAMPTZ,
    claimed_at          TIMESTAMPTZ
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT invite_code, family_id, name, role, email, expires_at, claimed_at
    FROM invitations
    WHERE invite_code = p_code;
$$;

REVOKE ALL ON FUNCTION lookup_invitation_by_code(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lookup_invitation_by_code(TEXT) TO moon_baby_app;

COMMENT ON FUNCTION lookup_invitation_by_code(TEXT) IS
    'SECURITY DEFINER lookup for the /start <code> handler. Pre-RLS read by primary key only. Returns family_id so the caller can set_rls_context() before claiming.';
