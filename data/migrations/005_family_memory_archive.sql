-- Migration: 005_family_memory_archive
-- Sprint: 2
-- Added: 2026-05-20
-- Purpose: Memory archival at the 50-entry threshold (Sprint 2 §5b).
--          When family_memory.entry_count hits 50, the agent proposes
--          archiving the oldest 10 entries. Confirmed entries move here;
--          family_memory.content is rewritten without them. Archived entries
--          remain queryable (for future search) but are NOT injected into
--          the agent's live context.
-- Security note (oversight area): this is a new table holding family-scoped
--   text. RLS policy uses the same `app.current_family_id` session-variable
--   pattern as every other table. The cross-family RLS test fixture
--   (tests/security/test_rls_isolation.py — to be extended in §5) must
--   include this table: family A's archive rows must be invisible to family B.

CREATE TABLE IF NOT EXISTS family_memory_archive (
    archive_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id           UUID NOT NULL REFERENCES families(family_id) ON DELETE CASCADE,
    archived_section    TEXT NOT NULL CHECK (archived_section IN (
                            'baby_patterns', 'what_works',
                            'what_doesnt_work', 'family_preferences'
                        )),
    archived_text       TEXT NOT NULL,
    original_created_at TIMESTAMPTZ,            -- best-effort; NULL if unknown
    archived_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE family_memory_archive ENABLE ROW LEVEL SECURITY;

CREATE POLICY family_isolation ON family_memory_archive
    USING (family_id = current_setting('app.current_family_id')::uuid);

CREATE INDEX IF NOT EXISTS idx_archive_family_time
    ON family_memory_archive(family_id, archived_at DESC);

COMMENT ON TABLE family_memory_archive IS
    'Archived family_memory entries that have aged out of the live agent context. Retained for future search; never injected into the system prompt. See Sprint 2 §5b.';
