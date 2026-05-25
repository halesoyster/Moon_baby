"""
moon_baby — Email newsletter delivery (Resend)

Sends the daily-summary newsletter to a recipient address via the Resend
HTTPS API. No SDK dependency — one POST per send.

Privacy notes (see ADR-0002):
- Subject line never contains the baby name. Inbox previews on iOS/Android
  show the first ~100 chars of the body, so the body leads with the date
  and totals; the name appears only after the preview window.
- The body is plain text by default. A minimal HTML wrapper is sent only
  when the caller requests it, and contains no images, logos, or tracking
  pixels.
- Audit-log entries that reference an email mask the local-part
  (h***@example.com). The helper `mask_email()` is exposed for callers
  to use when writing audit rows.

Failure mode: this module is fail-soft. A 4xx/5xx from Resend is logged
and the helper returns False; the caller (jobs/daily_summary.py) decides
whether to fall back to Telegram or skip the send.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

import httpx

log = logging.getLogger("moon_baby.jobs.email_delivery")

RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
NEWSLETTER_FROM_EMAIL = os.environ.get("NEWSLETTER_FROM_EMAIL", "")
_RESEND_ENDPOINT = "https://api.resend.com/emails"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def mask_email(email: str) -> str:
    """Return 'h***@example.com' from 'hale@example.com'. Used for audit logs."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


# ---------------------------------------------------------------------------
# v1 rich newsletter HTML
#
# Structured renderer used when the caller passes a `render_data` dict (the
# same payload assembled by jobs/daily_summary.py to feed Claude). Produces:
#   - small date header
#   - generic H1 (no baby name in the preview window — privacy contract)
#   - 3 KPI cards (Feeds / Sleep / Diapers) as a <table> row
#   - AAP assessment pill on the Feeds card
#   - small "▲▼ vs. yesterday" lines under cards when prior-day data exists
#   - narrative prose (Claude-rendered) in a soft-grey card below
#   - optional "memory updated today" line
#   - agent signature, channel footer
#
# Constraints: inline CSS only (no <style> blocks — some clients strip them).
# No images, no SVG, no <link>, no tracking pixel. Tables for layout because
# Outlook still mistreats div+flexbox. Pre-header text uses an invisible span
# so the snippet that appears after the subject in inbox lists is privacy-
# safe (date + a soft hello, no name).
# ---------------------------------------------------------------------------

# v1.1 palette — warm cream paper, dusty slate-blue accent (moon vibe),
# pills tuned to play with the cream rather than the previous white.
_PALETTE = {
    "page_bg":   "#FAF5EA",   # warm cream paper
    "card_bg":   "#FFFFFF",   # white cards float on cream
    "card_brdr": "#EFE7D2",   # warm hairline border
    "soft_bg":   "#FBF7EC",   # slightly darker cream for the prose card
    "rule":      "#D9C9A8",   # gold-ish hairline divider, Chateau-style
    "text":      "#2A2620",   # warm near-black
    "muted":     "#7A7160",   # warm grey for labels and meta text
    "accent":    "#3D5A80",   # dusty slate-blue (moon-baby's own voice)
    "primary":   "#3D5A80",   # back-compat alias for legacy callers
    "pill_green_fg": "#1B6E3D", "pill_green_bg": "#DBEFE1",
    "pill_amber_fg": "#9C5E15", "pill_amber_bg": "#F5E7C8",
    "pill_red_fg":   "#8A2A2A", "pill_red_bg":   "#F2D8D8",
}

# Email-safe serif stack. Georgia is on every Windows + macOS install since
# Win98; the macOS/iOS fallbacks let Apple Mail render its prettier serifs
# when available. `serif` is the universal fallback.
_FONT_SERIF = (
    "Georgia, 'Iowan Old Style', Charter, 'Bitstream Charter', "
    "'Hoefler Text', serif"
)
_FONT_SANS = (
    "-apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
)

# Subtle warm drop shadow — Apple Mail + Gmail render it; Outlook strips
# it gracefully (the border alone still defines the card edge).
_CARD_SHADOW = "0 1px 3px rgba(60,45,15,0.06), 0 1px 2px rgba(60,45,15,0.04)"


def _esc(s: str) -> str:
    """HTML-escape, but accept None gracefully."""
    if s is None:
        return ""
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _delta_line(current: Optional[float], previous: Optional[float], unit: str) -> str:
    """
    Render a small '▲ +1 vs. yesterday' line. Returns '' if we cannot compute
    a meaningful delta (no prior data, or both zero on a fresh family).
    """
    if current is None or previous is None:
        return ""
    if current == 0 and previous == 0:
        return ""
    diff = current - previous
    if diff == 0:
        return f"<span style=\"color:{_PALETTE['muted']};font-size:12px\">same as yesterday</span>"
    if diff > 0:
        arrow, color = "▲", _PALETTE["pill_green_fg"]
        sign = "+"
    else:
        arrow, color = "▼", _PALETTE["pill_amber_fg"]
        sign = ""  # the negative sign is implicit in the number
    # Format integers without trailing decimal
    if isinstance(diff, float) and diff.is_integer():
        diff_str = f"{int(diff)}"
    else:
        diff_str = f"{diff}"
    return (
        f"<span style=\"color:{color};font-size:12px;font-weight:600\">"
        f"{arrow} {sign}{diff_str}{unit}</span>"
        f"<span style=\"color:{_PALETTE['muted']};font-size:12px\"> vs. yesterday</span>"
    )


def _aap_pill(assessment: Optional[str]) -> str:
    """Render the AAP assessment as a colored pill, or '' if no assessment."""
    if not assessment:
        return ""
    if assessment == "on track":
        fg, bg, label = _PALETTE["pill_green_fg"], _PALETTE["pill_green_bg"], "on track"
    elif assessment == "low":
        fg, bg, label = _PALETTE["pill_amber_fg"], _PALETTE["pill_amber_bg"], "below AAP range"
    elif assessment == "high":
        fg, bg, label = _PALETTE["pill_amber_fg"], _PALETTE["pill_amber_bg"], "above AAP range"
    else:
        return ""
    return (
        f"<span style=\"display:inline-block;background:{bg};color:{fg};"
        f"font-size:11px;font-weight:600;padding:3px 8px;border-radius:10px;"
        f"text-transform:uppercase;letter-spacing:0.3px\">{label}</span>"
    )


def _kpi_card(*, label: str, big: str, sub: str = "", pill_html: str = "",
              delta_html: str = "") -> str:
    """
    One KPI card. Inner HTML returned (no <td> wrapper — that's added by the
    row builder). Serif big-number on a white card with a warm drop shadow,
    small-caps label in muted brown. Email-safe: degrades to a clean
    bordered card when shadows are stripped (Outlook).
    """
    pill_block = (
        f"<div style=\"margin-top:10px\">{pill_html}</div>" if pill_html else ""
    )
    delta_block = (
        f"<div style=\"margin-top:8px\">{delta_html}</div>" if delta_html else ""
    )
    sub_block = (
        f"<div style=\"color:{_PALETTE['muted']};font-size:12px;"
        f"font-family:{_FONT_SANS};margin-top:6px;line-height:1.4\">"
        f"{_esc(sub)}</div>" if sub else ""
    )
    return (
        f"<div style=\""
        f"background:{_PALETTE['card_bg']};"
        f"border:1px solid {_PALETTE['card_brdr']};"
        f"border-radius:8px;"
        f"padding:18px 14px;"
        f"text-align:center;"
        f"box-shadow:{_CARD_SHADOW};"
        f"\">"
        # Big serif number (Chateau-style)
        f"<div style=\"color:{_PALETTE['text']};font-family:{_FONT_SERIF};"
        f"font-size:38px;line-height:1.05;font-weight:700\">"
        f"{_esc(big)}</div>"
        # Small-caps label, warm muted, letter-spaced
        f"<div style=\"color:{_PALETTE['muted']};font-family:{_FONT_SANS};"
        f"font-size:10px;text-transform:uppercase;letter-spacing:1.2px;"
        f"font-weight:600;margin-top:10px\">"
        f"{_esc(label)}</div>"
        f"{sub_block}"
        f"{pill_block}"
        f"{delta_block}"
        f"</div>"
    )


def _highlights_block(data: dict) -> str:
    """
    Optional row of emoji-prefixed badges that surface notable facts about
    the day. Renders only when at least one badge applies — quiet days stay
    visually clean. Each badge maps to a real value in the structured data;
    no decorative emojis without backing data.

    Today's badge set:
      - 🌟 Long sleep stretch (≥ 2hr)
      - ⏰ Long feed gap (> 4hr) — surface a fact, not an alarm
      - 🍼 First bottle today (when bottle volume > 0 and nursing time > 0)
    """
    sleep = data.get("sleep", {}) or {}
    feeds = data.get("feeds", {}) or {}

    badges: list[str] = []

    stretch_min = sleep.get("longest_stretch_min") or 0
    if stretch_min >= 120:
        badges.append(
            f"🌟 Longest stretch: {_esc(sleep.get('longest_stretch') or '—')}"
        )

    longest_gap = feeds.get("longest_gap_h")
    if longest_gap is not None and longest_gap > 4:
        badges.append(f"⏰ Feed gap reached {longest_gap:g}h")

    bottle_oz = feeds.get("total_bottle_oz")
    nursing = feeds.get("total_nursing_duration")
    if bottle_oz and nursing:
        # Combo-feeding day — call it out
        badges.append(f"🍼 {bottle_oz} oz bottle alongside nursing")

    if not badges:
        return ""

    badge_html = "".join(
        f"<span style=\"display:inline-block;background:{_PALETTE['card_bg']};"
        f"border:1px solid {_PALETTE['card_brdr']};border-radius:14px;"
        f"padding:6px 12px;margin:4px 4px 0 4px;"
        f"font-family:{_FONT_SANS};font-size:12px;"
        f"color:{_PALETTE['text']};"
        f"box-shadow:{_CARD_SHADOW};\">"
        f"{b}</span>"
        for b in badges
    )
    return (
        f"<div style=\"text-align:center;margin:18px 0 0 0\">{badge_html}</div>"
    )


_EVENT_GROUP_ORDER = ("feed", "sleep", "diaper", "supplement")
_EVENT_GROUP_LABELS = {
    "feed":       "Feeds",
    "sleep":      "Sleep",
    "diaper":     "Diapers",
    "supplement": "Supplements",
}


def _event_list_block(events_by_type: dict | None) -> str:
    """
    Appendix-style chronological event list for families on daily_detail =
    'detailed'. Modeled on OpenCLAW's "Daily Detail" pattern: section
    heading, then per-type groups, each a bulleted chronological list with
    member attribution.

    `events_by_type` shape:
      {
        'feed':       [{'time_local': '09:15', 'summary': '20m breast (left)',
                        'member_name': 'Hale'}, ...],
        'sleep':      [...],
        'diaper':     [...],
        'supplement': [...],
      }
    Pass None or {} to skip rendering entirely (brief mode).
    Each list MUST already be sorted chronologically — the caller (the
    daily_summary job) is the source of truth for ordering.
    """
    if not events_by_type:
        return ""

    # Drop empty groups, render in canonical order
    sections: list[str] = []
    for kind in _EVENT_GROUP_ORDER:
        items = events_by_type.get(kind) or []
        if not items:
            continue
        rows = []
        for ev in items:
            time_s = _esc(ev.get("time_local") or "—")
            summary = _esc(ev.get("summary") or "")
            member = _esc(ev.get("member_name") or "")
            member_html = (
                f"<span style=\"color:{_PALETTE['muted']};font-style:italic;"
                f"font-size:13px\"> [{member}]</span>" if member else ""
            )
            rows.append(
                f"<li style=\"margin:4px 0\">"
                f"<span style=\"color:{_PALETTE['muted']};"
                f"font-variant-numeric:tabular-nums\">{time_s}</span>"
                f" · {summary}{member_html}"
                f"</li>"
            )
        sections.append(
            f"<div style=\"margin-top:14px\">"
            f"<div style=\"color:{_PALETTE['text']};font-family:{_FONT_SERIF};"
            f"font-size:15px;font-weight:700;margin:0 0 4px 0\">"
            f"{_EVENT_GROUP_LABELS[kind]}</div>"
            f"<ul style=\"margin:0;padding-left:20px;font-family:{_FONT_SERIF};"
            f"font-size:14px;color:{_PALETTE['text']};line-height:1.55\">"
            f"{''.join(rows)}"
            f"</ul>"
            f"</div>"
        )

    if not sections:
        return ""

    return (
        # Section divider — same gold hairline as masthead
        f"<div style=\"height:1px;width:80px;margin:32px auto 0 auto;"
        f"background:{_PALETTE['rule']}\"></div>"
        # Section heading — Chateau-style: emoji + serif header
        f"<h2 style=\"color:{_PALETTE['text']};font-family:{_FONT_SERIF};"
        f"font-size:20px;font-weight:700;margin:18px 0 12px 0;"
        f"text-align:center\">"
        f"📋 Today's events"
        f"</h2>"
        # Cream-tinted card containing the per-type groups
        f"<div style=\"background:{_PALETTE['soft_bg']};"
        f"border:1px solid {_PALETTE['card_brdr']};"
        f"border-left:3px solid {_PALETTE['accent']};"
        f"border-radius:6px;padding:14px 20px 18px 20px\">"
        f"{''.join(sections)}"
        f"</div>"
    )


def render_newsletter_html(
    data: dict,
    date_label: str,
    *,
    prose_body: Optional[str] = None,
    agent_name: Optional[str] = None,
    events_by_type: dict | None = None,
) -> str:
    """
    Render the v1 rich-HTML newsletter from the same structured payload
    that jobs/daily_summary.py builds for Claude.

    Expected `data` shape (see jobs/daily_summary.py:run_daily_summary):
      {
        "baby_name": str,
        "date": str,
        "age_weeks": float,
        "feeds":     {count, total_nursing_duration, total_bottle_oz,
                      longest_gap_h, shortest_gap_h},
        "sleep":     {nap_count, total_duration, longest_stretch},
        "diapers":   {wet, dirty},
        "yesterday": {feed_count, sleep_total_duration},
        "aap":       {min, max, assessment},
        "notable":   {detector_fires, memories_confirmed},
      }

    `prose_body` is the Claude-rendered narrative; if provided it appears
    in a soft card below the KPIs. None is fine — the KPIs stand alone.

    `agent_name` is rendered in the signature ('— Luna'). None → no signature.

    `events_by_type` is the per-type chronological event list for families
    on daily_detail = 'detailed'. Pass None (the default) to skip — that's
    the 'brief' mode. The caller (jobs/daily_summary.py) decides based on
    the family's preference column.

    Privacy: the H1 is generic ('Daily summary'). The baby name appears only
    in the narrative card and signature, both below the inbox-preview window.
    """
    feeds   = data.get("feeds", {}) or {}
    sleep   = data.get("sleep", {}) or {}
    diapers = data.get("diapers", {}) or {}
    yest    = data.get("yesterday", {}) or {}
    aap     = data.get("aap", {}) or {}
    notable = data.get("notable", {}) or {}

    # --- Feeds card ----------------------------------------------------------
    feed_count = feeds.get("count", 0) or 0
    feed_sub_parts = []
    if feeds.get("total_nursing_duration"):
        feed_sub_parts.append(f"{feeds['total_nursing_duration']} nursing")
    if feeds.get("total_bottle_oz"):
        feed_sub_parts.append(f"{feeds['total_bottle_oz']} oz bottle")
    feeds_card = _kpi_card(
        label="Feeds",
        big=str(feed_count),
        sub=" · ".join(feed_sub_parts),
        pill_html=_aap_pill(aap.get("assessment")),
        delta_html=_delta_line(feed_count, yest.get("feed_count"), ""),
    )

    # --- Sleep card ----------------------------------------------------------
    sleep_big = sleep.get("total_duration") or "—"
    sleep_sub_parts = []
    if sleep.get("nap_count"):
        sleep_sub_parts.append(
            f"{sleep['nap_count']} nap{'s' if sleep['nap_count'] != 1 else ''}"
        )
    if sleep.get("longest_stretch"):
        sleep_sub_parts.append(f"longest {sleep['longest_stretch']}")
    sleep_card = _kpi_card(
        label="Sleep",
        big=str(sleep_big),
        sub=" · ".join(sleep_sub_parts),
    )

    # --- Diapers card --------------------------------------------------------
    wet = diapers.get("wet", 0) or 0
    dirty = diapers.get("dirty", 0) or 0
    total_diapers = wet + dirty
    diaper_card = _kpi_card(
        label="Diapers",
        big=str(total_diapers),
        sub=f"{wet} wet · {dirty} dirty",
    )

    # --- Card row (table, equal widths, mobile-tolerant) --------------------
    card_row = (
        f"<table role=\"presentation\" cellpadding=\"0\" cellspacing=\"0\" "
        f"border=\"0\" width=\"100%\" style=\"border-collapse:separate;"
        f"border-spacing:8px;margin:16px 0 0 0\">"
        f"<tr>"
        f"<td width=\"33%\" valign=\"top\">{feeds_card}</td>"
        f"<td width=\"33%\" valign=\"top\">{sleep_card}</td>"
        f"<td width=\"33%\" valign=\"top\">{diaper_card}</td>"
        f"</tr></table>"
    )

    # --- AAP context line ---------------------------------------------------
    age_weeks = data.get("age_weeks")
    aap_min = aap.get("min")
    aap_max = aap.get("max")
    aap_line = ""
    if age_weeks is not None and aap_min is not None and aap_max is not None:
        aap_line = (
            f"<p style=\"color:{_PALETTE['muted']};font-family:{_FONT_SERIF};"
            f"font-size:14px;font-style:italic;text-align:center;"
            f"margin:20px 0 0 0\">"
            f"AAP guidance at {age_weeks:g} weeks: "
            f"{aap_min}–{aap_max} feeds/day."
            f"</p>"
        )

    # --- Narrative card -----------------------------------------------------
    # Cream-tinted card with an accent left-border (Chateau callout pattern,
    # but moon_baby's dusty-blue instead of gold).
    prose_card = ""
    if prose_body:
        escaped_paragraphs = "".join(
            f"<p style=\"margin:0 0 10px 0\">{_esc(p)}</p>"
            for p in prose_body.split("\n\n")
            if p.strip()
        )
        prose_card = (
            f"<div style=\"background:{_PALETTE['soft_bg']};"
            f"border:1px solid {_PALETTE['card_brdr']};"
            f"border-left:3px solid {_PALETTE['accent']};"
            f"border-radius:6px;padding:18px 20px;margin:24px 0 0 0;"
            f"font-family:{_FONT_SERIF};font-size:15px;"
            f"color:{_PALETTE['text']};line-height:1.6\">"
            f"{escaped_paragraphs}"
            f"</div>"
        )

    # --- Notable line -------------------------------------------------------
    # Emoji prefix per event type — 💡 for learned patterns, 🔔 for detector
    # check-ins. The number of emojis on this line reflects how active the
    # day was on the memory/detector axis.
    notable_line = ""
    mem_count = notable.get("memories_confirmed", 0) or 0
    det_count = notable.get("detector_fires", 0) or 0
    notable_parts = []
    if mem_count > 0:
        notable_parts.append(
            f"💡 {mem_count} new pattern{'s' if mem_count != 1 else ''} saved to memory"
        )
    if det_count > 0:
        notable_parts.append(
            f"🔔 {det_count} check-in{'s' if det_count != 1 else ''} from your detectors"
        )
    if notable_parts:
        notable_line = (
            f"<p style=\"color:{_PALETTE['muted']};font-family:{_FONT_SANS};"
            f"font-size:12px;text-align:center;margin:18px 0 0 0\">"
            f"{' · '.join(notable_parts)}"
            f"</p>"
        )

    # --- Agent signature ----------------------------------------------------
    sig = ""
    if agent_name:
        sig = (
            f"<p style=\"color:{_PALETTE['muted']};font-family:{_FONT_SERIF};"
            f"font-size:14px;font-style:italic;text-align:center;"
            f"margin:22px 0 0 0\">— {_esc(agent_name)}</p>"
        )

    # --- Pre-header (snippet text after subject in inbox lists) -------------
    # Hidden visually; rendered by mail clients as the preview. Privacy-safe.
    preheader = (
        f"<div style=\"display:none;max-height:0;overflow:hidden;\">"
        f"Your daily snapshot for {_esc(date_label)}."
        f"</div>"
    )

    # --- Typographic divider — gold hairline, Chateau-style ----------------
    rule = (
        f"<div style=\"height:1px;width:80px;margin:18px auto 0 auto;"
        f"background:{_PALETTE['rule']}\"></div>"
    )

    # --- Page chrome --------------------------------------------------------
    return (
        f"<!doctype html><html><body style=\""
        f"margin:0;padding:0;background:{_PALETTE['page_bg']};"
        f"font-family:{_FONT_SANS};"
        f"color:{_PALETTE['text']};\">"
        f"{preheader}"
        # Outer wrapper for background color (some clients ignore body bg)
        f"<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" "
        f"cellspacing=\"0\" border=\"0\" "
        f"style=\"background:{_PALETTE['page_bg']}\">"
        f"<tr><td align=\"center\" style=\"padding:32px 16px\">"
        f"<div style=\"max-width:600px;margin:0 auto;text-align:left\">"

        # --- Masthead: centered tagline → serif H1 → italic date → divider
        f"<div style=\"text-align:center\">"
        # Small-caps tagline (Chateau "FROM THE CHATEAU" treatment)
        f"<p style=\"color:{_PALETTE['accent']};font-family:{_FONT_SANS};"
        f"font-size:11px;letter-spacing:3px;text-transform:uppercase;"
        f"font-weight:700;margin:0\">moon_baby · daily</p>"
        # Big serif H1 with moon ornament (lockup matches Chateau's leaf+title
        # pattern — emoji to the left, baseline-aligned, same group). No baby
        # name — privacy contract.
        f"<h1 style=\"color:{_PALETTE['text']};font-family:{_FONT_SERIF};"
        f"font-size:38px;font-weight:700;margin:10px 0 6px 0;"
        f"line-height:1.15\">"
        f"<span style=\"font-size:32px;vertical-align:-2px;"
        f"margin-right:8px\">🌙</span>"
        f"Daily summary</h1>"
        # Italic date
        f"<p style=\"color:{_PALETTE['muted']};font-family:{_FONT_SERIF};"
        f"font-style:italic;font-size:16px;margin:0\">{_esc(date_label)}</p>"
        # Gold hairline ornament
        f"{rule}"
        f"</div>"

        # Cards
        f"{card_row}"
        # Data-driven highlight badges (only renders when warranted)
        f"{_highlights_block(data)}"
        # AAP context
        f"{aap_line}"
        # Narrative
        f"{prose_card}"
        # Notable
        f"{notable_line}"
        # Detailed event list (appendix) — only when caller passes data
        f"{_event_list_block(events_by_type)}"
        # Signature
        f"{sig}"
        # Footer
        f"<p style=\"color:{_PALETTE['muted']};font-family:{_FONT_SANS};"
        f"font-size:11px;margin:32px 0 0 0;"
        f"border-top:1px solid {_PALETTE['card_brdr']};"
        f"padding-top:14px;line-height:1.55;text-align:center\">"
        f"You're receiving this because newsletter delivery is set to "
        f"email or both on your moon_baby family.<br>"
        f"To change channels, ask your agent: "
        f"\"switch newsletter to telegram\"."
        f"</p>"
        f"</div>"
        f"</td></tr></table>"
        f"</body></html>"
    )


def _wrap_html(body_text: str, date_label: str) -> str:
    """
    Minimal HTML wrapper. No images, no tracking, no CTAs — just preserves
    line breaks and adds a small footer. Kept inline so the module has no
    template dependency.
    """
    escaped = (
        body_text
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    paragraphs = "".join(
        f"<p style=\"margin:0 0 12px 0\">{line}</p>"
        for line in escaped.split("\n\n")
        if line.strip()
    )
    return (
        "<!doctype html><html><body style=\""
        "font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;"
        " font-size: 15px; line-height: 1.5; color: #222; max-width: 560px;"
        " margin: 0 auto; padding: 20px;\">"
        f"<p style=\"color:#888;font-size:13px;margin:0 0 16px 0\">"
        f"moon_baby · {date_label}</p>"
        f"{paragraphs}"
        "<p style=\"color:#888;font-size:12px;margin:24px 0 0 0;"
        "border-top:1px solid #eee;padding-top:12px\">"
        "You're receiving this because newsletter delivery is set to email "
        "or both on your moon_baby family. To change channels, ask your "
        "agent: \"switch newsletter to telegram\"."
        "</p></body></html>"
    )


# ---------------------------------------------------------------------------
# Main send helper
# ---------------------------------------------------------------------------

async def send_newsletter_email(
    *,
    to_email: str,
    subject: str,
    body_text: str,
    date_label: str,
    render_data: Optional[dict] = None,
    agent_name: Optional[str] = None,
    events_by_type: Optional[dict] = None,
    api_key: Optional[str] = None,
    from_email: Optional[str] = None,
    include_html: bool = True,
    http_client: Optional[httpx.AsyncClient] = None,
) -> bool:
    """
    Send a newsletter email via Resend. Returns True on 2xx, False otherwise.

    Parameters:
        to_email:     recipient. Caller is responsible for having validated
                      it (Pydantic Member.email).
        subject:      pre-built subject line. Caller must ensure no baby
                      name leaks here — privacy contract is enforced by the
                      caller, not this function.
        body_text:    plain-text newsletter content. Always sent as the
                      text/plain part of the email.
        date_label:   short date used in the HTML header ('Wed May 24').
        render_data:  optional structured payload (same dict assembled by
                      daily_summary.py for Claude). When present, the HTML
                      part is the v1 rich renderer (KPI cards + narrative).
                      When None, falls back to the minimal _wrap_html shape.
        agent_name:   used in the v1 signature line ('— Luna'). Ignored
                      when render_data is None.
        events_by_type: per-type chronological event list for families on
                      daily_detail = 'detailed'. None → brief mode (no
                      appendix). Ignored when render_data is None.
        api_key:      override RESEND_API_KEY env var. Used by tests.
        from_email:   override NEWSLETTER_FROM_EMAIL env var. Used by tests.
        include_html: send both text and HTML parts. Default True.
        http_client:  inject for tests. Default: a new AsyncClient per call.

    Fail-soft: a non-2xx response logs a WARN and returns False. The caller
    decides whether to fall back to Telegram or mark the send as failed.
    """
    key = api_key or RESEND_API_KEY
    sender = from_email or NEWSLETTER_FROM_EMAIL

    if not key:
        log.error("email_delivery: RESEND_API_KEY not set; cannot send to %s",
                  mask_email(to_email))
        return False
    if not sender:
        log.error("email_delivery: NEWSLETTER_FROM_EMAIL not set; cannot send "
                  "to %s", mask_email(to_email))
        return False

    payload: dict = {
        "from": sender,
        "to": [to_email],
        "subject": subject,
        "text": body_text,
    }
    if include_html:
        if render_data is not None:
            payload["html"] = render_newsletter_html(
                render_data,
                date_label,
                prose_body=body_text,
                agent_name=agent_name,
                events_by_type=events_by_type,
            )
        else:
            payload["html"] = _wrap_html(body_text, date_label)

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=10.0)
    try:
        r = await client.post(_RESEND_ENDPOINT, json=payload, headers=headers)
        if 200 <= r.status_code < 300:
            log.info("email_delivery: sent to %s (status %d)",
                     mask_email(to_email), r.status_code)
            return True
        log.warning(
            "email_delivery: send to %s failed (status %d): %s",
            mask_email(to_email), r.status_code, r.text[:200],
        )
        return False
    except httpx.HTTPError as e:
        log.warning("email_delivery: network error sending to %s: %s",
                    mask_email(to_email), e)
        return False
    finally:
        if own_client:
            await client.aclose()


def build_subject(date_label: str, kind: str = "daily") -> str:
    """
    Privacy-safe subject line. No baby name; the date is enough for the
    parent to recognize the message in their inbox without leaking
    identifying info to a lock-screen preview.

    `kind` is "daily" (default) or "weekly". Other values pass through as
    the descriptor — e.g. build_subject("Jun", kind="monthly") works.
    """
    return f"Your moon_baby {kind} summary — {date_label}"
