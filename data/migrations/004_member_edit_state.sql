-- Migration: 004_member_edit_state
-- Sprint: 2
-- Added: 2026-05-20
-- Purpose: State machine for the Edit flow on memory proposals (Sprint 2 §3).
--          When a parent taps ✏️ Edit on a pending_memories proposal, the agent
--          loop needs to know the next inbound message from that member is the
--          edit text — not a new event log. Two columns on members track that:
--            - pending_edit_id: which proposal is being edited
--            - pending_edit_started_at: timeout anchor (5 min default; tune
--              after first real use — Sprint 2 brief Open Question #5)
-- Security note (oversight area): this is a new attack surface. The agent's
--   message-routing logic must:
--     1. Only honor pending_edit_id if the member actually owns that
--        pending_memories row (same family_id; RLS enforces this).
--     2. Auto-clear the state on any of: timeout > 5 min, Save tapped,
--        Skip tapped, or a second member acting on the same proposal.
--     3. Log every transition to audit_log (memory_edit_started, memory_edited,
--        memory_edit_collision).
--   Regression test required before §3 lands: confirm a member from family A
--   cannot set pending_edit_id to a pending_memories.pending_id belonging to
--   family B (RLS on pending_memories blocks the lookup, but we test it).
-- Pattern: nullable FK + nullable timestamp; partial index keeps lookups cheap
--          when most members are not mid-edit.

ALTER TABLE members
    ADD COLUMN IF NOT EXISTS pending_edit_id UUID
        REFERENCES pending_memories(pending_id) ON DELETE SET NULL;

ALTER TABLE members
    ADD COLUMN IF NOT EXISTS pending_edit_started_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_members_pending_edit
    ON members(pending_edit_id)
    WHERE pending_edit_id IS NOT NULL;

COMMENT ON COLUMN members.pending_edit_id IS
    'When non-null, the next inbound message from this member is treated as the new proposed_text for this pending_memories row. Cleared on Save/Skip/timeout. See Sprint 2 §3.';
COMMENT ON COLUMN members.pending_edit_started_at IS
    'Timeout anchor for the Edit flow. Treated as expired after 5 minutes; subject to tuning post-first-use.';
