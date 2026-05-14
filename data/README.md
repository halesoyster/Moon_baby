# data/

Data models and schemas for moon_baby.

This directory will contain:
- `schema.sql` — Postgres schema for users and events
- `models.py` — Python dataclasses / Pydantic models
- `migrations/` — DB migration scripts

## Core entities

- **User** — family account, linked to a `chat_id`, baby profile, agent preferences, Google OAuth token
- **Event** — a logged feed, sleep, or diaper event with raw transcript and parsed structured data
- **Milestone** — week-by-week developmental milestone records
- **Newsletter** — generated digests with timestamp and delivery status

See `docs/architecture.md` for full draft schemas.
