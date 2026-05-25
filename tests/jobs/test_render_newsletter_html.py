"""
Unit tests for jobs/email_delivery.render_newsletter_html (v1 rich HTML).

Renderer is pure (no I/O), so tests assert structural and visual contracts:
- Required elements present (KPI cards, AAP pill, deltas, signature, footer)
- AAP assessment maps to expected pill color
- Delta arrows reflect sign correctly
- Empty-state (zero feeds, no yesterday) still renders without errors
- Privacy contract: no images, no SVG, no <link>, no tracking pixels
- Baby name never appears in the first ~120 chars of visible content
  (the inbox-preview window)
"""

from __future__ import annotations

import re

import pytest

from jobs.email_delivery import (
    _aap_pill,
    _delta_line,
    _esc,
    _event_list_block,
    _highlights_block,
    render_newsletter_html,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _full_data(**overrides) -> dict:
    """A representative day for an 18-week-old baby. Override any field."""
    base = {
        "baby_name": "Goldie",
        "date": "Wed May 24",
        "age_weeks": 18,
        "feeds": {
            "count": 8,
            "total_nursing_duration": "2h 15m",
            "total_bottle_oz": None,
            "longest_gap_h": 3.2,
            "shortest_gap_h": 1.5,
        },
        "sleep": {
            "nap_count": 3,
            "total_duration": "4h 30m",
            "longest_stretch": "1h 45m",
            "longest_stretch_min": 105,  # below 2hr highlight threshold
        },
        "diapers": {"wet": 7, "dirty": 2},
        "yesterday": {"feed_count": 7, "sleep_total_duration": "5h"},
        "aap": {"min": 6, "max": 8, "assessment": "on track"},
        "notable": {"detector_fires": 1, "memories_confirmed": 1},
    }
    for k, v in overrides.items():
        base[k] = v
    return base


# ---------------------------------------------------------------------------
# Structure / required elements
# ---------------------------------------------------------------------------

def test_renders_three_kpi_cards():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert ">Feeds<" in html
    assert ">Sleep<" in html
    assert ">Diapers<" in html


def test_renders_h1_daily_summary():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert "Daily summary" in html
    assert "<h1" in html


def test_renders_date_label_in_header():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert "Wed May 24" in html


def test_renders_feed_count_as_big_number():
    html = render_newsletter_html(_full_data(feeds={
        "count": 8, "total_nursing_duration": "2h 15m",
        "total_bottle_oz": None, "longest_gap_h": 3.2, "shortest_gap_h": 1.5,
    }), "Wed May 24")
    # The "8" appears inside a big-number div (font-size >= 28px).
    # Testing behavior, not the exact px — palette refreshes shouldn't break.
    assert re.search(r"font-size:(?:[3-9]\d|1\d\d)px[^>]*>\s*8\s*<", html), html[:500]


def test_renders_diaper_total_as_sum_of_wet_and_dirty():
    html = render_newsletter_html(_full_data(diapers={"wet": 7, "dirty": 2}),
                                  "Wed May 24")
    # 7 + 2 = 9 should appear as the big number; subdetail shows "7 wet · 2 dirty"
    assert "7 wet · 2 dirty" in html
    assert re.search(r"font-size:(?:[3-9]\d|1\d\d)px[^>]*>\s*9\s*<", html)


def test_renders_sleep_duration_when_present():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert "4h 30m" in html
    assert "longest 1h 45m" in html


def test_renders_agent_signature_when_provided():
    html = render_newsletter_html(
        _full_data(), "Wed May 24", agent_name="Luna",
    )
    assert "— Luna" in html


def test_omits_signature_when_agent_name_none():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert "—" not in html or "— Luna" not in html


def test_renders_channel_footer():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert "switch newsletter to telegram" in html


def test_renders_aap_context_line():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert "AAP guidance at 18 weeks" in html
    assert "6–8 feeds/day" in html


def test_renders_memory_notable_line_when_memories_confirmed():
    html = render_newsletter_html(_full_data(notable={
        "detector_fires": 0, "memories_confirmed": 2,
    }), "Wed May 24")
    assert "2 new patterns saved to memory" in html


def test_omits_notable_line_when_nothing_happened():
    html = render_newsletter_html(_full_data(notable={
        "detector_fires": 0, "memories_confirmed": 0,
    }), "Wed May 24")
    assert "saved to memory" not in html
    assert "check-in" not in html.lower()


def test_renders_prose_card_when_provided():
    html = render_newsletter_html(
        _full_data(),
        "Wed May 24",
        prose_body="A warm sentence about today.\n\nAnother paragraph.",
    )
    assert "A warm sentence about today." in html
    assert "Another paragraph." in html


def test_omits_prose_card_when_none():
    html = render_newsletter_html(_full_data(), "Wed May 24", prose_body=None)
    # The soft-grey prose card has F9FAFB; with no prose, that color shouldn't
    # appear because the prose card is the only consumer.
    assert "#F9FAFB" not in html


# ---------------------------------------------------------------------------
# AAP pill — color mapping
# ---------------------------------------------------------------------------

def test_aap_pill_on_track_uses_green():
    from jobs.email_delivery import _PALETTE
    pill = _aap_pill("on track")
    assert _PALETTE["pill_green_bg"] in pill
    assert _PALETTE["pill_green_fg"] in pill
    assert "on track" in pill.lower()


def test_aap_pill_low_uses_amber():
    from jobs.email_delivery import _PALETTE
    pill = _aap_pill("low")
    assert _PALETTE["pill_amber_bg"] in pill
    assert _PALETTE["pill_amber_fg"] in pill
    assert "below AAP range" in pill


def test_aap_pill_high_uses_amber():
    # 'high' isn't alarming; same amber as 'low'
    from jobs.email_delivery import _PALETTE
    pill = _aap_pill("high")
    assert _PALETTE["pill_amber_bg"] in pill
    assert "above AAP range" in pill


def test_aap_pill_unknown_returns_empty():
    assert _aap_pill("inconclusive") == ""
    assert _aap_pill(None) == ""


def test_aap_pill_renders_in_feeds_card():
    html = render_newsletter_html(_full_data(aap={
        "min": 6, "max": 8, "assessment": "on track",
    }), "Wed May 24")
    assert "ON TRACK".lower() in html.lower() or "on track" in html


# ---------------------------------------------------------------------------
# Delta lines — arrow + sign
# ---------------------------------------------------------------------------

def test_delta_positive_shows_up_arrow_and_plus_sign():
    out = _delta_line(8, 7, "")
    assert "▲" in out
    assert "+1" in out
    assert "vs. yesterday" in out


def test_delta_negative_shows_down_arrow():
    out = _delta_line(5, 8, "")
    assert "▼" in out
    assert "-3" in out


def test_delta_zero_shows_same_as_yesterday():
    out = _delta_line(7, 7, "")
    assert "same as yesterday" in out
    assert "▲" not in out
    assert "▼" not in out


def test_delta_missing_previous_returns_empty():
    assert _delta_line(8, None, "") == ""


def test_delta_missing_current_returns_empty():
    assert _delta_line(None, 7, "") == ""


def test_delta_both_zero_returns_empty():
    # Day 1 family with no events yet — don't show '+0 vs yesterday'
    assert _delta_line(0, 0, "") == ""


# ---------------------------------------------------------------------------
# Empty-state — day 1, zero events, no prior day
# ---------------------------------------------------------------------------

def test_empty_state_renders_without_error():
    data = _full_data(
        feeds={"count": 0, "total_nursing_duration": None,
               "total_bottle_oz": None, "longest_gap_h": None,
               "shortest_gap_h": None},
        sleep={"nap_count": 0, "total_duration": None, "longest_stretch": None},
        diapers={"wet": 0, "dirty": 0},
        yesterday={"feed_count": None, "sleep_total_duration": None},
        notable={"detector_fires": 0, "memories_confirmed": 0},
    )
    html = render_newsletter_html(data, "Fri May 26", agent_name="Luna")
    # All three cards still present
    assert ">Feeds<" in html and ">Sleep<" in html and ">Diapers<" in html
    # Big number 0 appears for feeds — flexible on px size
    assert re.search(r"font-size:(?:[3-9]\d|1\d\d)px[^>]*>\s*0\s*<", html)
    # Sleep falls back to em-dash when no duration
    assert "—" in html
    # No delta arrows because yesterday is missing
    assert "▲" not in html and "▼" not in html
    # Footer still present
    assert "switch newsletter" in html


def test_empty_state_does_not_render_aap_when_data_missing():
    # If aap dict has no assessment, the pill section should not render
    data = _full_data(aap={"min": None, "max": None, "assessment": None})
    html = render_newsletter_html(data, "Wed May 24")
    assert "ON TRACK".lower() not in html.lower()
    assert "below AAP range" not in html


# ---------------------------------------------------------------------------
# Privacy contract
# ---------------------------------------------------------------------------

def test_html_contains_no_images():
    html = render_newsletter_html(_full_data(), "Wed May 24",
                                  prose_body="body", agent_name="Luna")
    assert "<img" not in html.lower()
    assert "background-image" not in html.lower()


def test_html_contains_no_svg():
    html = render_newsletter_html(_full_data(), "Wed May 24",
                                  prose_body="body", agent_name="Luna")
    assert "<svg" not in html.lower()


def test_html_contains_no_external_resources():
    html = render_newsletter_html(_full_data(), "Wed May 24",
                                  prose_body="body", agent_name="Luna")
    assert "<link" not in html.lower()
    assert "<script" not in html.lower()
    assert "http://" not in html
    assert "https://" not in html


def test_preheader_does_not_contain_baby_name():
    html = render_newsletter_html(_full_data(), "Wed May 24",
                                  prose_body="body", agent_name="Luna")
    # The pre-header is the invisible span at the very top of <body>; it
    # populates the inbox-preview text. Pull out its content and verify
    # no baby name leaks.
    match = re.search(
        r'display:none[^>]*">([^<]+)</div>', html,
    )
    assert match, "pre-header span not found"
    preheader_text = match.group(1)
    assert "Goldie" not in preheader_text


def test_h1_section_does_not_contain_baby_name():
    # H1 is the first visible content. Inbox preview windows on some clients
    # pull from this. Verify the baby name doesn't appear in the H1.
    html = render_newsletter_html(_full_data(), "Wed May 24")
    h1_match = re.search(r"<h1[^>]*>(.+?)</h1>", html)
    assert h1_match
    assert "Goldie" not in h1_match.group(1)


# ---------------------------------------------------------------------------
# HTML escaping
# ---------------------------------------------------------------------------

def test_esc_escapes_angle_brackets_and_ampersand():
    assert _esc("milk & < > cookies") == "milk &amp; &lt; &gt; cookies"


def test_esc_handles_none():
    assert _esc(None) == ""


def test_prose_body_is_escaped():
    html = render_newsletter_html(
        _full_data(), "Wed May 24",
        prose_body="<script>alert(1)</script>",
    )
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_agent_name_is_escaped():
    html = render_newsletter_html(
        _full_data(), "Wed May 24", agent_name="<bad>",
    )
    assert "<bad>" not in html.split("</h1>", 1)[1]
    assert "&lt;bad&gt;" in html


# ---------------------------------------------------------------------------
# Masthead 🌙 ornament
# ---------------------------------------------------------------------------

def test_masthead_includes_moon_emoji():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    # The moon should appear inside the H1 lockup, not floating in body text
    h1_match = re.search(r"<h1[^>]*>(.+?)</h1>", html, re.DOTALL)
    assert h1_match
    assert "🌙" in h1_match.group(1)


def test_masthead_moon_is_left_of_title():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    h1_inner = re.search(r"<h1[^>]*>(.+?)</h1>", html, re.DOTALL).group(1)
    moon_idx = h1_inner.find("🌙")
    title_idx = h1_inner.find("Daily summary")
    assert moon_idx >= 0 and title_idx > moon_idx


# ---------------------------------------------------------------------------
# Notable line — emoji prefixes
# ---------------------------------------------------------------------------

def test_notable_memory_uses_lightbulb_emoji():
    html = render_newsletter_html(_full_data(notable={
        "detector_fires": 0, "memories_confirmed": 2,
    }), "Wed May 24")
    assert "💡 2 new patterns saved to memory" in html


def test_notable_detector_uses_bell_emoji():
    html = render_newsletter_html(_full_data(notable={
        "detector_fires": 3, "memories_confirmed": 0,
    }), "Wed May 24")
    assert "🔔 3 check-ins from your detectors" in html


def test_notable_singular_grammar():
    html = render_newsletter_html(_full_data(notable={
        "detector_fires": 1, "memories_confirmed": 1,
    }), "Wed May 24")
    assert "💡 1 new pattern saved to memory" in html
    assert "🔔 1 check-in from your detectors" in html


# ---------------------------------------------------------------------------
# Highlights block — data-driven badges
# ---------------------------------------------------------------------------

def test_highlights_empty_when_nothing_notable():
    # Baseline _full_data has stretch 105m (under 2hr), no long gap, no bottle
    assert _highlights_block(_full_data()) == ""


def test_highlights_renders_long_sleep_stretch_star():
    data = _full_data(sleep={
        "nap_count": 3,
        "total_duration": "4h 30m",
        "longest_stretch": "2h 15m",
        "longest_stretch_min": 135,  # over 2hr threshold
    })
    out = _highlights_block(data)
    assert "🌟" in out
    assert "Longest stretch" in out
    assert "2h 15m" in out


def test_highlights_renders_long_feed_gap_clock():
    data = _full_data(feeds={
        "count": 5, "total_nursing_duration": "1h 20m",
        "total_bottle_oz": None, "longest_gap_h": 4.8, "shortest_gap_h": 2.0,
    })
    out = _highlights_block(data)
    assert "⏰" in out
    assert "4.8h" in out


def test_highlights_renders_bottle_when_combo_day():
    data = _full_data(feeds={
        "count": 8, "total_nursing_duration": "1h 30m",
        "total_bottle_oz": 4.5, "longest_gap_h": 2.5, "shortest_gap_h": 1.0,
    })
    out = _highlights_block(data)
    assert "🍼" in out
    assert "4.5 oz bottle" in out


def test_highlights_renders_multiple_when_day_is_busy():
    # A "rich" day — long stretch, long gap, combo feeding — all three badges
    data = _full_data(
        sleep={
            "nap_count": 3,
            "total_duration": "5h",
            "longest_stretch": "2h 30m",
            "longest_stretch_min": 150,
        },
        feeds={
            "count": 8, "total_nursing_duration": "1h 30m",
            "total_bottle_oz": 4.5, "longest_gap_h": 5.1, "shortest_gap_h": 1.0,
        },
    )
    out = _highlights_block(data)
    assert out.count("🌟") == 1
    assert out.count("⏰") == 1
    assert out.count("🍼") == 1


def test_highlights_block_appears_in_rendered_html_when_present():
    data = _full_data(sleep={
        "nap_count": 3, "total_duration": "4h 30m",
        "longest_stretch": "2h", "longest_stretch_min": 120,
    })
    html = render_newsletter_html(data, "Wed May 24")
    assert "🌟" in html


def test_quiet_day_renders_no_emoji_clutter():
    # Empty / quiet day should have ONLY the masthead 🌙 — no badges,
    # no notable emojis. This is the 'minimal punctuation' contract.
    data = _full_data(
        feeds={"count": 0, "total_nursing_duration": None,
               "total_bottle_oz": None, "longest_gap_h": None,
               "shortest_gap_h": None},
        sleep={"nap_count": 0, "total_duration": None,
               "longest_stretch": None, "longest_stretch_min": None},
        diapers={"wet": 0, "dirty": 0},
        yesterday={"feed_count": None, "sleep_total_duration": None},
        notable={"detector_fires": 0, "memories_confirmed": 0},
    )
    html = render_newsletter_html(data, "Fri May 26", agent_name="Luna")
    # Masthead moon, yes
    assert html.count("🌙") == 1
    # No data-driven emojis
    for emoji in ("🌟", "⏰", "🍼", "💡", "🔔"):
        assert emoji not in html, f"unexpected {emoji} on quiet day"


def test_long_stretch_at_exactly_120min_triggers_star():
    # Boundary test: exactly 2hr counts
    data = _full_data(sleep={
        "nap_count": 1, "total_duration": "2h",
        "longest_stretch": "2h", "longest_stretch_min": 120,
    })
    assert "🌟" in _highlights_block(data)


def test_long_stretch_at_119min_does_not_trigger_star():
    data = _full_data(sleep={
        "nap_count": 1, "total_duration": "1h 59m",
        "longest_stretch": "1h 59m", "longest_stretch_min": 119,
    })
    assert "🌟" not in _highlights_block(data)


def test_feed_gap_at_exactly_4h_does_not_trigger_clock():
    # Strict > 4, so 4.0 itself does not trigger
    data = _full_data(feeds={
        "count": 5, "total_nursing_duration": "1h 20m",
        "total_bottle_oz": None, "longest_gap_h": 4.0, "shortest_gap_h": 2.0,
    })
    assert "⏰" not in _highlights_block(data)


def test_feed_gap_at_4_1_triggers_clock():
    data = _full_data(feeds={
        "count": 5, "total_nursing_duration": "1h 20m",
        "total_bottle_oz": None, "longest_gap_h": 4.1, "shortest_gap_h": 2.0,
    })
    assert "⏰" in _highlights_block(data)


# ---------------------------------------------------------------------------
# _event_list_block — detailed mode appendix
# ---------------------------------------------------------------------------

def _sample_events():
    return {
        "feed": [
            {"time_local": "09:15", "summary": "20m breast (left)",
             "member_name": "Hale"},
            {"time_local": "12:30", "summary": "4oz bottle",
             "member_name": "Fiona"},
        ],
        "sleep": [
            {"time_local": "10:00", "summary": "45m", "member_name": "Fiona"},
        ],
        "diaper": [
            {"time_local": "08:30", "summary": "wet", "member_name": "Hale"},
        ],
        "supplement": [
            {"time_local": "19:00", "summary": "Vitamin D", "member_name": "Hale"},
        ],
    }


def test_event_list_empty_when_none():
    assert _event_list_block(None) == ""


def test_event_list_empty_when_empty_dict():
    assert _event_list_block({}) == ""


def test_event_list_empty_when_all_groups_empty():
    assert _event_list_block({"feed": [], "sleep": [], "diaper": []}) == ""


def test_event_list_renders_section_heading():
    out = _event_list_block(_sample_events())
    assert "📋 Today's events" in out


def test_event_list_renders_group_labels():
    out = _event_list_block(_sample_events())
    for label in ("Feeds", "Sleep", "Diapers", "Supplements"):
        assert label in out


def test_event_list_omits_empty_groups():
    out = _event_list_block({
        "feed": [{"time_local": "09:00", "summary": "feed",
                  "member_name": "Hale"}],
        "sleep": [],
        "diaper": [],
    })
    assert ">Feeds<" in out or "Feeds</div>" in out
    assert "Sleep</div>" not in out
    assert "Diapers</div>" not in out


def test_event_list_groups_in_canonical_order():
    # Feeds before Sleep before Diapers before Supplements regardless of
    # input dict order
    out = _event_list_block({
        "supplement": [{"time_local": "19:00", "summary": "Vitamin D",
                        "member_name": "Hale"}],
        "diaper": [{"time_local": "08:30", "summary": "wet",
                    "member_name": "Hale"}],
        "feed": [{"time_local": "09:15", "summary": "20m breast",
                  "member_name": "Hale"}],
        "sleep": [{"time_local": "10:00", "summary": "45m",
                   "member_name": "Fiona"}],
    })
    feeds_idx = out.find("Feeds")
    sleep_idx = out.find("Sleep")
    diapers_idx = out.find("Diapers")
    supp_idx = out.find("Supplements")
    assert feeds_idx < sleep_idx < diapers_idx < supp_idx


def test_event_list_includes_time_summary_and_attribution():
    out = _event_list_block(_sample_events())
    assert "09:15" in out
    assert "20m breast (left)" in out
    assert "[Hale]" in out
    assert "[Fiona]" in out


def test_event_list_escapes_html_in_summary_and_member():
    out = _event_list_block({
        "feed": [{"time_local": "09:00", "summary": "<script>",
                  "member_name": "<bad>"}],
    })
    assert "<script>" not in out
    assert "&lt;script&gt;" in out
    assert "&lt;bad&gt;" in out


def test_event_list_handles_missing_member_name():
    out = _event_list_block({
        "feed": [{"time_local": "09:00", "summary": "20m breast",
                  "member_name": None}],
    })
    assert "20m breast" in out
    # No empty brackets
    assert "[]" not in out
    assert "[None]" not in out


def test_render_with_events_includes_appendix():
    html = render_newsletter_html(
        _full_data(), "Wed May 24",
        events_by_type=_sample_events(),
    )
    assert "📋 Today's events" in html
    assert "09:15" in html
    assert "20m breast (left)" in html


def test_render_without_events_omits_appendix():
    html = render_newsletter_html(_full_data(), "Wed May 24")
    assert "📋 Today's events" not in html


def test_render_with_empty_events_dict_omits_appendix():
    html = render_newsletter_html(
        _full_data(), "Wed May 24",
        events_by_type={},
    )
    assert "📋 Today's events" not in html
