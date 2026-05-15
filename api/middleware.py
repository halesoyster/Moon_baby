"""
moon_baby — RLS middleware

Every DB query MUST be preceded by set_rls_context(). This sets the
app.current_family_id Postgres session variable that the RLS policies
evaluate. Without it, all queries against user-data tables return 0 rows
(the policies reject unset or mismatched family_id).
"""

from __future__ import annotations

import asyncpg


async def set_rls_context(conn: asyncpg.Connection, family_id: str) -> None:
    """
    Set the RLS session variable for this connection.

    Must be called before ANY query against a family-scoped table:
      families, members, events, conversations, family_memory,
      pending_memories, detectors, scheduled_reminders, newsletters.

    The TRUE flag scopes the setting to the current transaction only,
    which is safe because we acquire a fresh connection per request.
    """
    await conn.execute(
        "SELECT set_config('app.current_family_id', $1, TRUE)",
        family_id,
    )
