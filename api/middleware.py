"""
moon_baby — RLS middleware

Every DB query MUST be preceded by set_rls_context(), and the whole
request MUST run inside an explicit transaction (`async with conn.transaction():`).

The flow:
  1. Open a transaction on the pooled connection (still authenticated as postgres).
  2. resolve_family() — runs as postgres via a SECURITY DEFINER function that
     looks up family_id from chat_id. This is the only sanctioned RLS bypass.
  3. set_rls_context() — sets the app.current_family_id session variable AND
     switches the role to moon_baby_app (no BYPASSRLS).
  4. All subsequent queries run under RLS.
  5. Transaction commits → SET LOCAL settings auto-discard → connection returns
     to the pool as postgres again. No manual RESET ROLE needed.

The transaction is load-bearing: `SET LOCAL ROLE` and `set_config(..., TRUE)`
both scope to the current transaction. In autocommit mode each statement is
its own implicit tx, so the settings would evaporate before the next query.
"""

from __future__ import annotations

import asyncpg


async def set_rls_context(conn: asyncpg.Connection, family_id: str) -> None:
    """
    Set the RLS family context and switch to the unprivileged app role.

    Must be called inside an active transaction. After this call, every query
    on the connection runs as moon_baby_app and is filtered by the
    family_isolation policy on each table.
    """
    await conn.execute(
        "SELECT set_config('app.current_family_id', $1, TRUE)",
        family_id,
    )
    await conn.execute("SET LOCAL ROLE moon_baby_app")
