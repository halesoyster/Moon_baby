# integrations/telegram/

Telegram bot wiring for moon_baby.

This directory will contain:
- `bot.py` — Telegram bot setup and webhook handler
- `router.py` — routes incoming messages by `chat_id` to the correct user's agent context

## Current state
Each family has a manually provisioned Telegram bot wired to OpenCLAW. Target state is a single shared bot that routes by `chat_id`.

## Migration target
Single bot → `POST /message {chat_id, text}` → moon_baby API

**Note:** Telegram is the current interface layer and will be deprecated once the iOS app is ready. The agent backend should remain channel-agnostic.
