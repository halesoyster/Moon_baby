"""
Pydantic-layer validation for the email + newsletter_channel additions
introduced by ADR-0006 / migration 007. Mirrors the DB CHECK constraints.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from data.models import DailyDetail, Family, Member, NewsletterChannel


# ---------------------------------------------------------------------------
# Member.email
# ---------------------------------------------------------------------------

def test_member_accepts_valid_email():
    m = Member(family_id="f", chat_id="c", name="Hale", email="hale@example.com")
    assert m.email == "hale@example.com"


def test_member_lowercases_email():
    m = Member(family_id="f", chat_id="c", name="Hale", email="Hale@Example.COM")
    assert m.email == "hale@example.com"


def test_member_strips_email_whitespace():
    m = Member(family_id="f", chat_id="c", name="Hale", email="  hale@example.com  ")
    assert m.email == "hale@example.com"


def test_member_email_none_is_allowed():
    m = Member(family_id="f", chat_id="c", name="Hale", email=None)
    assert m.email is None


def test_member_email_empty_string_becomes_none():
    m = Member(family_id="f", chat_id="c", name="Hale", email="")
    assert m.email is None


def test_member_email_rejects_missing_at_sign():
    with pytest.raises(ValidationError):
        Member(family_id="f", chat_id="c", name="Hale", email="not-an-email")


def test_member_email_rejects_internal_whitespace():
    with pytest.raises(ValidationError):
        Member(family_id="f", chat_id="c", name="Hale", email="ha le@example.com")


def test_member_email_rejects_missing_domain_tld():
    with pytest.raises(ValidationError):
        Member(family_id="f", chat_id="c", name="Hale", email="hale@example")


# ---------------------------------------------------------------------------
# Family.newsletter_channel
# ---------------------------------------------------------------------------

def test_family_defaults_to_telegram_channel():
    f = Family(baby_name="Goldie", baby_dob="2026-01-15")
    assert f.newsletter_channel == NewsletterChannel.TELEGRAM


def test_family_accepts_email_channel():
    f = Family(
        baby_name="Goldie", baby_dob="2026-01-15",
        newsletter_channel=NewsletterChannel.EMAIL,
    )
    assert f.newsletter_channel == NewsletterChannel.EMAIL


def test_family_accepts_both_channel():
    f = Family(
        baby_name="Goldie", baby_dob="2026-01-15",
        newsletter_channel="both",
    )
    assert f.newsletter_channel == NewsletterChannel.BOTH


def test_family_rejects_unknown_channel():
    with pytest.raises(ValidationError):
        Family(
            baby_name="Goldie", baby_dob="2026-01-15",
            newsletter_channel="carrier_pigeon",
        )


# ---------------------------------------------------------------------------
# Family.daily_detail
# ---------------------------------------------------------------------------

def test_family_defaults_to_brief_daily_detail():
    f = Family(baby_name="Goldie", baby_dob="2026-01-15")
    assert f.daily_detail == DailyDetail.BRIEF


def test_family_accepts_detailed():
    f = Family(
        baby_name="Goldie", baby_dob="2026-01-15",
        daily_detail=DailyDetail.DETAILED,
    )
    assert f.daily_detail == DailyDetail.DETAILED


def test_family_accepts_string_detailed():
    f = Family(
        baby_name="Goldie", baby_dob="2026-01-15",
        daily_detail="detailed",
    )
    assert f.daily_detail == DailyDetail.DETAILED


def test_family_rejects_unknown_daily_detail():
    with pytest.raises(ValidationError):
        Family(
            baby_name="Goldie", baby_dob="2026-01-15",
            daily_detail="verbose",
        )
