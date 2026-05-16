-- ============================================================
-- Migration 001 — moon_baby_app role + resolve_family function
-- Run against existing Supabase DBs that were created from the
-- pre-RLS-enforcement schema. New DBs get this from schema.sql
-- directly (it's appended there too).
--
-- Run as: postgres (the connection string already in SUPABASE_DB_URL)
-- Idempotent: safe to re-run.
-- ============================================================

-- 1. App role: no BYPASSRLS, NOLOGIN, assumed via SET ROLE
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'moon_baby_app') THEN
        CREATE ROLE moon_baby_app NOLOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO moon_baby_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO moon_baby_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO moon_baby_app;

-- The connecting role (postgres on Supabase) needs membership in
-- moon_baby_app to be able to SET ROLE into it. On Supabase's hosted
-- Postgres the `postgres` role is NOT a true superuser — it's
-- restricted, so explicit membership grants are required even though
-- `postgres` created the role above.
GRANT moon_baby_app TO postgres;

-- 2. SECURITY DEFINER lookup for the pre-RLS chat_id → family_id step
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

-- 3. Sanity checks (manual)
-- SELECT rolname, rolbypassrls FROM pg_roles WHERE rolname = 'moon_baby_app';
--   expected: moon_baby_app | f
-- SELECT proname, prosecdef FROM pg_proc WHERE proname = 'resolve_family_by_chat_id';
--   expected: resolve_family_by_chat_id | t
