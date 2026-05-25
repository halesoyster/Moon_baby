"""
Integration tests — invitation redemption flow (/start <code>).

Mirrors tests/integration/test_memory_flow.py: each test seeds an invitation
row directly, then exercises the api.db helpers (lookup_invitation,
claim_invitation_and_provision_member, record_invitation_claim_failure) and
asserts the resulting DB state.

Prerequisites:
  - SUPABASE_DB_URL set (suite skips otherwise)
  - Migration 009_invitations applied to the target Supabase project

Paths covered:
  1. Valid code + unknown chat_id  → claim + member row + audit_log
  2. Expired code                  → no claim + audit_log claim_failed=expired
  3. Already-claimed code          → no claim + audit_log claim_failed=already_claimed
  4. Unknown code                  → no claim + no audit_log (no family_id available)
  5. Already-provisioned chat_id   → is_chat_id_provisioned returns True;
                                     handler short-circuits before lookup
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import asyncpg
import pytest

from api.db import (
    claim_invitation_and_provision_member,
    is_chat_id_provisioned,
    lookup_invitation,
    record_invitation_claim_failure,
)

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _insert_invitation(
    conn: asyncpg.Connection,
    family_id: str,
    *,
    code: str = "BABY-TEST",
    name: str = "Test Invitee",
    role: str = "parent",
    email: str | None = None,
    expires_at: datetime | None = None,
    claimed_at: datetime | None = None,
    claimed_by_chat_id: str | None = None,
) -> str:
    """Insert an invitations row directly (admin role, no RLS). Returns the code."""
    if expires_at is None:
        expires_at = datetime.now(timezone.utc) + timedelta(days=7)
    await conn.execute(
        """
        INSERT INTO invitations
            (invite_code, family_id, name, role, email,
             expires_at, claimed_at, claimed_by_chat_id)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        """,
        code,
        uuid.UUID(family_id),
        name,
        role,
        email,
        expires_at,
        claimed_at,
        claimed_by_chat_id,
    )
    return code


# ---------------------------------------------------------------------------
# 1. Valid code + unknown chat_id → claim + member row + audit_log
# ---------------------------------------------------------------------------

async def test_valid_code_claims_invitation_and_creates_member(db_conn, test_family):
    """A fresh code redeemed by a new chat_id provisions the member."""
    fid = test_family["family_id"]
    code = await _insert_invitation(db_conn, fid, code="BABY-VALID")
    new_chat_id = "inttest_new_caregiver_1"

    invitation = await lookup_invitation(code, db_conn)
    assert invitation is not None
    assert invitation["claimed_at"] is None
    assert str(invitation["family_id"]) == fid

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        member_id = await claim_invitation_and_provision_member(
            invitation, new_chat_id, db_conn
        )

    member_row = await db_conn.fetchrow(
        "SELECT family_id, chat_id, name, role FROM members WHERE member_id = $1",
        uuid.UUID(member_id),
    )
    assert member_row is not None
    assert str(member_row["family_id"]) == fid
    assert member_row["chat_id"] == new_chat_id
    assert member_row["name"] == "Test Invitee"

    inv_row = await db_conn.fetchrow(
        "SELECT claimed_at, claimed_by_chat_id FROM invitations WHERE invite_code = $1",
        code,
    )
    assert inv_row["claimed_at"] is not None
    assert inv_row["claimed_by_chat_id"] == new_chat_id

    audit = await db_conn.fetchrow(
        """
        SELECT action, new_value FROM audit_log
         WHERE family_id = $1 AND action = 'invitation_claimed'
         ORDER BY created_at DESC LIMIT 1
        """,
        uuid.UUID(fid),
    )
    assert audit is not None
    assert audit["new_value"] == code


# ---------------------------------------------------------------------------
# 2. Expired code → no claim, audit_log records the failure
# ---------------------------------------------------------------------------

async def test_expired_code_is_rejected_and_audited(db_conn, test_family):
    """lookup_invitation returns the row; the handler observes expires_at < now."""
    fid = test_family["family_id"]
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    code = await _insert_invitation(
        db_conn, fid, code="BABY-EXPIR", expires_at=yesterday
    )

    invitation = await lookup_invitation(code, db_conn)
    assert invitation is not None
    assert invitation["expires_at"] < datetime.now(timezone.utc)

    # Mirror _audit_failed_claim (admin role for audit_log write — same pattern
    # as test_memory_flow.py's _do_confirm).
    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await record_invitation_claim_failure(
            invitation, "inttest_stranger_1", "expired", db_conn
        )

    # Invitation must remain unclaimed
    inv_row = await db_conn.fetchrow(
        "SELECT claimed_at FROM invitations WHERE invite_code = $1", code
    )
    assert inv_row["claimed_at"] is None

    # Audit log row written
    audit = await db_conn.fetchrow(
        """
        SELECT action, field_changed, new_value FROM audit_log
         WHERE family_id = $1 AND action = 'invitation_claim_failed'
         ORDER BY created_at DESC LIMIT 1
        """,
        uuid.UUID(fid),
    )
    assert audit is not None
    assert audit["field_changed"] == "expired"
    assert code in audit["new_value"]


# ---------------------------------------------------------------------------
# 3. Already-claimed code → no second claim, audit_log records the failure
# ---------------------------------------------------------------------------

async def test_already_claimed_code_is_rejected_and_audited(db_conn, test_family):
    fid = test_family["family_id"]
    claimed_at = datetime.now(timezone.utc) - timedelta(hours=1)
    code = await _insert_invitation(
        db_conn,
        fid,
        code="BABY-USED",
        claimed_at=claimed_at,
        claimed_by_chat_id="inttest_original_claimer",
    )

    invitation = await lookup_invitation(code, db_conn)
    assert invitation is not None
    assert invitation["claimed_at"] is not None

    async with db_conn.transaction():
        await db_conn.execute(
            "SELECT set_config('app.current_family_id', $1, TRUE)", fid
        )
        await db_conn.execute("SET LOCAL ROLE moon_baby_app")
        await record_invitation_claim_failure(
            invitation, "inttest_second_attempt", "already_claimed", db_conn
        )

    # claimed_at / claimed_by_chat_id remain on the original claimer
    inv_row = await db_conn.fetchrow(
        "SELECT claimed_at, claimed_by_chat_id FROM invitations WHERE invite_code = $1",
        code,
    )
    assert inv_row["claimed_at"] == claimed_at
    assert inv_row["claimed_by_chat_id"] == "inttest_original_claimer"

    audit = await db_conn.fetchrow(
        """
        SELECT action, field_changed FROM audit_log
         WHERE family_id = $1
           AND action = 'invitation_claim_failed'
           AND field_changed = 'already_claimed'
         ORDER BY created_at DESC LIMIT 1
        """,
        uuid.UUID(fid),
    )
    assert audit is not None


# ---------------------------------------------------------------------------
# 4. Unknown code → lookup returns None
# ---------------------------------------------------------------------------

async def test_unknown_code_returns_none_from_lookup(db_conn, test_family):
    """No family_id is available, so no audit_log row is expected."""
    result = await lookup_invitation("BABY-NONE0", db_conn)
    assert result is None


# ---------------------------------------------------------------------------
# 5. Already-provisioned chat_id → is_chat_id_provisioned returns True
# ---------------------------------------------------------------------------

async def test_already_provisioned_chat_id_short_circuits(db_conn, test_family):
    """
    The /start handler calls is_chat_id_provisioned() before looking at the
    code. If that returns True, the friendly "you're already set up" reply
    fires regardless of whether the code is valid.
    """
    already_chat_id = test_family["chat_id"]
    assert await is_chat_id_provisioned(already_chat_id, db_conn) is True

    # And a brand-new chat_id is NOT provisioned
    assert await is_chat_id_provisioned("inttest_unseen_chat", db_conn) is False


# ---------------------------------------------------------------------------
# 6. Cross-family RLS — invitation lookup respects family scoping under RLS
# ---------------------------------------------------------------------------

async def test_invitations_isolated_across_families(db_conn, test_family):
    """
    Under RLS, moon_baby_app can SELECT invitations only for its own family.
    The lookup function (SECURITY DEFINER) bypasses RLS by design — but
    direct SELECT under moon_baby_app must respect it.
    """
    fid = test_family["family_id"]
    code = await _insert_invitation(db_conn, fid, code="BABY-RLS01")

    # Create a second isolated family + invitation
    other_family_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    await db_conn.execute(
        """
        INSERT INTO families
            (family_id, baby_name, baby_dob, agent_name, persona_tone,
             feeding_mode, alert_threshold_hours, timezone, created_at, updated_at)
        VALUES ($1, 'Other', '2026-01-01', 'OtherLuna', 'warm_encouraging',
                'breastfeeding_only', 3.5, 'UTC', $2, $2)
        """,
        uuid.UUID(other_family_id), now,
    )
    await _insert_invitation(db_conn, other_family_id, code="BABY-OTHER")

    try:
        async with db_conn.transaction():
            await db_conn.execute(
                "SELECT set_config('app.current_family_id', $1, TRUE)", fid
            )
            await db_conn.execute("SET LOCAL ROLE moon_baby_app")

            visible = await db_conn.fetch(
                "SELECT invite_code FROM invitations WHERE invite_code IN ($1, $2)",
                code, "BABY-OTHER",
            )
            codes = {row["invite_code"] for row in visible}
            assert code in codes
            assert "BABY-OTHER" not in codes  # RLS blocks the other family's row
    finally:
        await db_conn.execute(
            "DELETE FROM families WHERE family_id = $1",
            uuid.UUID(other_family_id),
        )
