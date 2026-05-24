-- Migration: 006_audit_log_rls
-- Sprint: 2
-- Added: 2026-05-24
-- Purpose: Add RLS policy to audit_log so that moon_baby_app can write and
--          read rows scoped to its own family_id. Without this, the role hits
--          an InsufficientPrivilegeError on INSERT even though it holds a
--          table-level GRANT — because Supabase enables RLS by default and no
--          permissive policy existed for audit_log.
--
-- Context: schema.sql originally commented "No RLS on audit_log — service role
--          only". That intent was never enforced (RLS was silently active from
--          the Supabase default), and api/main.py already writes audit_log from
--          within the moon_baby_app transaction context. This migration aligns
--          the schema with reality.
--
-- Security note (oversight area): moon_baby_app can now INSERT/SELECT audit_log
--   rows where family_id = current_setting('app.current_family_id'). It cannot
--   read another family's audit rows (RLS enforces this). UPDATE and DELETE
--   remain denied — audit rows are immutable once written.

ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;

-- Allow moon_baby_app to INSERT rows for the current family.
CREATE POLICY audit_log_insert ON audit_log
    FOR INSERT
    TO moon_baby_app
    WITH CHECK (family_id = current_setting('app.current_family_id')::uuid);

-- Allow moon_baby_app to SELECT rows for the current family (e.g. deduplication
-- checks in observe_patterns, audit trail reads in tests).
CREATE POLICY audit_log_select ON audit_log
    FOR SELECT
    TO moon_baby_app
    USING (family_id = current_setting('app.current_family_id')::uuid);

-- postgres (BYPASSRLS) retains full access without policies.

COMMENT ON TABLE audit_log IS
    'Immutable audit trail of all family-data mutations. RLS restricts moon_baby_app '
    'to its own family_id. Service role (postgres, BYPASSRLS) has unrestricted access.';
