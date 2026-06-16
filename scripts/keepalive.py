"""
Supabase keepalive — runs as a Render cron job once daily.

Supabase free-tier projects pause after 7 days with no SQL activity.
This script fires a trivial query to reset that window.
"""

from __future__ import annotations

import asyncio
import logging
import os
import ssl
import sys

import asyncpg
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("moon_baby.keepalive")


async def ping() -> None:
    url = os.environ.get("SUPABASE_DB_URL")
    if not url:
        log.error("SUPABASE_DB_URL not set")
        sys.exit(1)

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    conn = await asyncpg.connect(url, ssl=ctx)
    try:
        await conn.fetchval("SELECT 1")
        log.info("keepalive: Supabase ping ok")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(ping())
