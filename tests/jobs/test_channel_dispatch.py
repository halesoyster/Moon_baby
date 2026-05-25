"""
Unit tests for jobs/daily_summary._deliver_to_member channel dispatch.

The dispatch helper picks which channel(s) to send to per the family's
newsletter_channel setting. Telegram and email sends are both patched so
no network call happens; tests assert which were attempted.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from jobs import daily_summary


class _MemberRecord(dict):
    """asyncpg.Record-like: supports __getitem__ for chat_id + email."""
    pass


def _member(chat_id="chat-1", email="hale@example.com") -> _MemberRecord:
    return _MemberRecord(chat_id=chat_id, email=email)


# ---------------------------------------------------------------------------
# 'telegram' channel — only Telegram is called
# ---------------------------------------------------------------------------

async def test_telegram_channel_sends_only_telegram():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=True)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="telegram",
            member=_member(),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is True
    tg.assert_awaited_once_with("chat-1", "body")
    em.assert_not_awaited()


# ---------------------------------------------------------------------------
# 'email' channel — sends email when present, falls back to TG when absent
# ---------------------------------------------------------------------------

async def test_email_channel_sends_only_email():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=True)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="email",
            member=_member(email="hale@example.com"),
            content="body",
            subject="Your moon_baby daily summary — Wed May 24",
            date_label="Wed May 24",
        )
    assert ok is True
    em.assert_awaited_once()
    kwargs = em.await_args.kwargs
    assert kwargs["to_email"] == "hale@example.com"
    assert kwargs["body_text"] == "body"
    tg.assert_not_awaited()


async def test_email_channel_falls_back_to_telegram_when_no_email():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=True)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="email",
            member=_member(email=None),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is True
    tg.assert_awaited_once_with("chat-1", "body")
    em.assert_not_awaited()


async def test_email_channel_returns_false_when_email_send_fails_and_no_fallback():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=False)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="email",
            member=_member(email="hale@example.com"),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    # Email failed, no fallback configured for 'email'-only families.
    assert ok is False
    em.assert_awaited_once()
    tg.assert_not_awaited()


# ---------------------------------------------------------------------------
# 'both' channel — sends both, success is OR
# ---------------------------------------------------------------------------

async def test_both_channel_sends_to_both():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=True)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="both",
            member=_member(),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is True
    tg.assert_awaited_once()
    em.assert_awaited_once()


async def test_both_channel_succeeds_if_only_telegram_works():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=False)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="both",
            member=_member(),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is True


async def test_both_channel_succeeds_if_only_email_works():
    tg = AsyncMock(return_value=False)
    em = AsyncMock(return_value=True)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="both",
            member=_member(),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is True


async def test_both_channel_fails_when_neither_works():
    tg = AsyncMock(return_value=False)
    em = AsyncMock(return_value=False)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="both",
            member=_member(),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is False


async def test_both_channel_skips_email_when_member_has_none():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=True)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="both",
            member=_member(email=None),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is True
    tg.assert_awaited_once()
    em.assert_not_awaited()


# ---------------------------------------------------------------------------
# Unknown channel — fail-soft, returns False
# ---------------------------------------------------------------------------

async def test_unknown_channel_returns_false():
    tg = AsyncMock(return_value=True)
    em = AsyncMock(return_value=True)
    with patch.object(daily_summary, "_send_telegram", tg), \
         patch.object(daily_summary, "send_newsletter_email", em):
        ok = await daily_summary._deliver_to_member(
            channel="carrier_pigeon",
            member=_member(),
            content="body",
            subject="subj",
            date_label="Wed May 24",
        )
    assert ok is False
    tg.assert_not_awaited()
    em.assert_not_awaited()
