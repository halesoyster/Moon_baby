"""
Top-level pytest config for moon_baby.

Adds a session-scoped sweeper that removes any orphan test families left
behind by interrupted runs (Ctrl+C, OOM, process kill — anything pytest
fixtures' post-yield teardown can't catch). Matches the exact baby_name
patterns used by `tests/test_rls.py` and `tests/integration/conftest.py`:

    - 'IntTestBaby'              (literal — tests/integration/conftest.py)
    - 'TestBaby-<6 hex chars>'   (tests/test_rls.py)

The sweeper runs at session start (clean slate) and session finish (catch
anything *this* run leaked). It is gated on SUPABASE_DB_URL: without DB
credentials the suite skips integration tests anyway, so the sweeper
silently no-ops.
"""

from __future__ import annotations

import asyncio
import os
import ssl

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "asyncio: mark test as async")


# ---------------------------------------------------------------------------
# Orphan-family sweeper
# ---------------------------------------------------------------------------

# Tightly scoped to the seed patterns in tests/test_rls.py and
# tests/integration/conftest.py. Do not broaden — a real family whose
# baby_name happens to start with "Test" would be wiped.
_SWEEP_SQL = """
    DELETE FROM families
    WHERE baby_name = 'IntTestBaby'
       OR baby_name ~ '^TestBaby-[0-9a-f]{6}$'
    RETURNING family_id, baby_name
"""


async def _sweep() -> list[tuple[str, str]]:
    url = os.environ.get("SUPABASE_DB_URL", "")
    if not url:
        return []
    try:
        import asyncpg
    except ImportError:
        return []
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        conn = await asyncpg.connect(url, ssl=ctx)
    except Exception:
        # Bad URL, network down, integration-test-stub sentinel — leave it
        # to the per-test skip path to surface the configuration problem.
        return []
    try:
        rows = await conn.fetch(_SWEEP_SQL)
        return [(str(r["family_id"]), r["baby_name"]) for r in rows]
    finally:
        await conn.close()


def _run_sweep(phase: str) -> None:
    try:
        leaked = asyncio.run(_sweep())
    except Exception as e:
        # Never let a sweeper failure abort the suite.
        print(f"[conftest] orphan-family sweep ({phase}) failed: {e!r}")
        return
    if leaked:
        print(f"[conftest] orphan-family sweep ({phase}) removed {len(leaked)}:")
        for fam_id, baby_name in leaked:
            print(f"  - {baby_name}  {fam_id}")


def pytest_sessionstart(session):
    _run_sweep("start")


def pytest_sessionfinish(session, exitstatus):
    _run_sweep("finish")
