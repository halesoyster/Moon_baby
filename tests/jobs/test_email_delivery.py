"""
Unit tests for jobs/email_delivery.py.

No real network calls — uses an in-process MockTransport so the Resend API
is never hit. Verifies:
- 2xx → returns True; non-2xx → returns False.
- Missing API key or FROM address → returns False without attempting a request.
- Subject line never leaks the baby name (privacy contract).
- mask_email() produces the expected audit-log shape.
- HTML wrapper renders without raising on edge content.
"""

from __future__ import annotations

import httpx
import pytest

from jobs.email_delivery import (
    _wrap_html,
    build_subject,
    mask_email,
    send_newsletter_email,
)


# ---------------------------------------------------------------------------
# mask_email
# ---------------------------------------------------------------------------

def test_mask_email_typical():
    assert mask_email("hale@example.com") == "h***@example.com"


def test_mask_email_short_local():
    assert mask_email("a@example.com") == "a***@example.com"


def test_mask_email_empty():
    assert mask_email("") == "***"


def test_mask_email_no_at_sign():
    assert mask_email("not-an-email") == "***"


def test_mask_email_empty_local():
    assert mask_email("@example.com") == "***@example.com"


# ---------------------------------------------------------------------------
# build_subject — privacy contract
# ---------------------------------------------------------------------------

def test_subject_contains_date_label():
    assert "Wed May 24" in build_subject("Wed May 24")


def test_subject_does_not_contain_baby_name():
    # We can't enumerate every baby name a user might pick, but we can
    # assert the subject never echoes a value passed to it that smells
    # like a name. The function takes only a date label; this is the
    # contract — if someone changes the signature, this test fails.
    subj = build_subject("Wed May 24")
    assert "Goldie" not in subj
    assert "baby_name" not in subj.lower()


def test_subject_format_stable():
    assert build_subject("Wed May 24") == "Your moon_baby daily summary — Wed May 24"


# ---------------------------------------------------------------------------
# _wrap_html — minimal HTML wrapper
# ---------------------------------------------------------------------------

def test_wrap_html_escapes_angle_brackets():
    html = _wrap_html("nothing < should > be raw", "Wed May 24")
    assert "<p" in html  # paragraph wrappers
    assert "nothing &lt; should &gt; be raw" in html


def test_wrap_html_escapes_ampersands():
    html = _wrap_html("milk & cookies", "Wed May 24")
    assert "milk &amp; cookies" in html


def test_wrap_html_has_no_images_or_tracking():
    # ADR-0006 commits to no images and no tracking pixels.
    html = _wrap_html("body text", "Wed May 24")
    assert "<img" not in html.lower()
    assert "tracking" not in html.lower()


def test_wrap_html_includes_date_label_in_header():
    html = _wrap_html("body", "Wed May 24")
    assert "Wed May 24" in html


# ---------------------------------------------------------------------------
# send_newsletter_email — network paths via MockTransport
# ---------------------------------------------------------------------------

def _mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_send_success_returns_true():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"id": "msg_123"})

    async with _mock_client(handler) as client:
        ok = await send_newsletter_email(
            to_email="hale@example.com",
            subject="Your moon_baby daily summary — Wed May 24",
            body_text="Today's recap.",
            date_label="Wed May 24",
            api_key="re_fake",
            from_email="hello@updates.example.com",
            http_client=client,
        )

    assert ok is True
    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["auth"] == "Bearer re_fake"


async def test_send_failure_returns_false():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": "domain not verified"})

    async with _mock_client(handler) as client:
        ok = await send_newsletter_email(
            to_email="hale@example.com",
            subject="subj",
            body_text="body",
            date_label="Wed May 24",
            api_key="re_fake",
            from_email="hello@updates.example.com",
            http_client=client,
        )
    assert ok is False


async def test_send_network_error_returns_false():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("simulated")

    async with _mock_client(handler) as client:
        ok = await send_newsletter_email(
            to_email="hale@example.com",
            subject="subj",
            body_text="body",
            date_label="Wed May 24",
            api_key="re_fake",
            from_email="hello@updates.example.com",
            http_client=client,
        )
    assert ok is False


async def test_send_missing_api_key_returns_false_without_request():
    called = {"yes": False}

    def handler(request: httpx.Request) -> httpx.Response:
        called["yes"] = True
        return httpx.Response(200)

    async with _mock_client(handler) as client:
        ok = await send_newsletter_email(
            to_email="hale@example.com",
            subject="subj",
            body_text="body",
            date_label="Wed May 24",
            api_key="",  # explicit empty
            from_email="hello@updates.example.com",
            http_client=client,
        )
    assert ok is False
    assert called["yes"] is False


async def test_send_missing_from_returns_false_without_request():
    called = {"yes": False}

    def handler(request: httpx.Request) -> httpx.Response:
        called["yes"] = True
        return httpx.Response(200)

    async with _mock_client(handler) as client:
        ok = await send_newsletter_email(
            to_email="hale@example.com",
            subject="subj",
            body_text="body",
            date_label="Wed May 24",
            api_key="re_fake",
            from_email="",
            http_client=client,
        )
    assert ok is False
    assert called["yes"] is False


async def test_send_payload_shape():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "msg_1"})

    async with _mock_client(handler) as client:
        await send_newsletter_email(
            to_email="hale@example.com",
            subject="Your moon_baby daily summary — Wed May 24",
            body_text="Today's recap.",
            date_label="Wed May 24",
            api_key="re_fake",
            from_email="hello@updates.example.com",
            http_client=client,
        )

    body = captured["body"]
    assert body["to"] == ["hale@example.com"]
    assert body["from"] == "hello@updates.example.com"
    assert body["subject"].startswith("Your moon_baby daily summary")
    assert body["text"] == "Today's recap."
    assert "<html" in body["html"]


async def test_send_uses_v1_renderer_when_render_data_provided():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "msg_1"})

    render_data = {
        "baby_name": "Goldie",
        "date": "Wed May 24",
        "age_weeks": 18,
        "feeds": {"count": 8, "total_nursing_duration": "2h 15m",
                  "total_bottle_oz": None, "longest_gap_h": None,
                  "shortest_gap_h": None},
        "sleep": {"nap_count": 3, "total_duration": "4h 30m",
                  "longest_stretch": "1h 45m"},
        "diapers": {"wet": 7, "dirty": 2},
        "yesterday": {"feed_count": 7, "sleep_total_duration": "5h"},
        "aap": {"min": 6, "max": 8, "assessment": "on track"},
        "notable": {"detector_fires": 0, "memories_confirmed": 1},
    }

    async with _mock_client(handler) as client:
        await send_newsletter_email(
            to_email="hale@example.com",
            subject="subj",
            body_text="Plain text body for the text/plain part.",
            date_label="Wed May 24",
            render_data=render_data,
            agent_name="Luna",
            api_key="re_fake",
            from_email="hello@updates.example.com",
            http_client=client,
        )

    html = captured["body"]["html"]
    # KPI cards present — proof we went through render_newsletter_html, not _wrap_html
    assert ">Feeds<" in html
    assert ">Sleep<" in html
    assert ">Diapers<" in html
    assert "— Luna" in html
    # text/plain part is still the simple body
    assert captured["body"]["text"] == "Plain text body for the text/plain part."


async def test_send_falls_back_to_simple_wrapper_when_no_render_data():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "msg_1"})

    async with _mock_client(handler) as client:
        await send_newsletter_email(
            to_email="hale@example.com",
            subject="subj",
            body_text="just text",
            date_label="Wed May 24",
            api_key="re_fake",
            from_email="hello@updates.example.com",
            http_client=client,
        )

    html = captured["body"]["html"]
    # No KPI cards in the simple wrapper output
    assert ">Feeds<" not in html
    assert ">Sleep<" not in html
    # The simple wrapper does include "moon_baby · Wed May 24" at the top
    assert "moon_baby · Wed May 24" in html


async def test_send_text_only_when_include_html_false():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "msg_1"})

    async with _mock_client(handler) as client:
        await send_newsletter_email(
            to_email="hale@example.com",
            subject="subj",
            body_text="text",
            date_label="Wed May 24",
            api_key="re_fake",
            from_email="hello@updates.example.com",
            include_html=False,
            http_client=client,
        )

    assert "html" not in captured["body"]
    assert captured["body"]["text"] == "text"
