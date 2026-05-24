"""
Unit tests for memory archival pure functions in api/main.py.

No DB, no Telegram — pure Python logic only.
Covers:
  - _archive_keyboard
  - _parse_memory_entries
  - _rebuild_without_entries
"""

import pytest

from api.main import (
    _archive_keyboard,
    _parse_memory_entries,
    _rebuild_without_entries,
)


# ---------------------------------------------------------------------------
# _archive_keyboard
# ---------------------------------------------------------------------------

def test_archive_keyboard_has_two_buttons():
    kb = _archive_keyboard("abc-123")
    buttons = kb["inline_keyboard"][0]
    assert len(buttons) == 2


def test_archive_keyboard_no_edit_button():
    kb = _archive_keyboard("abc-123")
    labels = {b["text"] for b in kb["inline_keyboard"][0]}
    assert not any("edit" in l.lower() for l in labels)


def test_archive_keyboard_has_archive_and_skip():
    pid = "550e8400-e29b-41d4-a716-446655440000"
    kb = _archive_keyboard(pid)
    data = {b["callback_data"] for b in kb["inline_keyboard"][0]}
    assert f"save:{pid}" in data
    assert f"skip:{pid}" in data


# ---------------------------------------------------------------------------
# _parse_memory_entries
# ---------------------------------------------------------------------------

_SAMPLE = """\
## Baby Patterns
- Feeds every 3 hours
- Prefers left side first

## What Works
- White noise helps
- Swaddling during naps

## What Doesn't Work
- Rocking alone
"""


def test_parse_returns_correct_count():
    entries = _parse_memory_entries(_SAMPLE)
    assert len(entries) == 5


def test_parse_section_keys_are_correct():
    entries = _parse_memory_entries(_SAMPLE)
    sections = {k for k, _ in entries}
    assert "baby_patterns" in sections
    assert "what_works" in sections
    assert "what_doesnt_work" in sections


def test_parse_document_order_preserved():
    entries = _parse_memory_entries(_SAMPLE)
    texts = [t for _, t in entries]
    assert texts[0] == "Feeds every 3 hours"
    assert texts[1] == "Prefers left side first"
    assert texts[2] == "White noise helps"


def test_parse_empty_content():
    assert _parse_memory_entries("") == []


def test_parse_content_with_no_known_sections():
    content = "Some intro text\n- Bullet under no section\n"
    assert _parse_memory_entries(content) == []


def test_parse_ignores_blank_lines():
    content = "## Baby Patterns\n\n- Entry 1\n\n- Entry 2\n"
    entries = _parse_memory_entries(content)
    assert len(entries) == 2


def test_parse_strips_bullet_marker():
    entries = _parse_memory_entries("## What Works\n- White noise helps\n")
    assert entries[0][1] == "White noise helps"


def test_parse_section_with_no_entries():
    content = "## Baby Patterns\n## What Works\n- White noise\n"
    entries = _parse_memory_entries(content)
    assert len(entries) == 1
    assert entries[0] == ("what_works", "White noise")


# ---------------------------------------------------------------------------
# _rebuild_without_entries
# ---------------------------------------------------------------------------

def test_rebuild_removes_specified_entry():
    content = "## Baby Patterns\n- Feeds every 3 hours\n- Prefers left side first\n"
    to_remove = [("baby_patterns", "Feeds every 3 hours")]
    result = _rebuild_without_entries(content, to_remove)
    assert "Feeds every 3 hours" not in result
    assert "Prefers left side first" in result


def test_rebuild_preserves_other_sections():
    result = _rebuild_without_entries(
        _SAMPLE,
        [("baby_patterns", "Feeds every 3 hours")],
    )
    assert "## What Works" in result
    assert "White noise helps" in result


def test_rebuild_drops_empty_section():
    content = "## Baby Patterns\n- Only entry\n## What Works\n- White noise\n"
    to_remove = [("baby_patterns", "Only entry")]
    result = _rebuild_without_entries(content, to_remove)
    assert "## Baby Patterns" not in result
    assert "## What Works" in result


def test_rebuild_all_removed_returns_empty():
    content = "## Baby Patterns\n- Entry 1\n"
    result = _rebuild_without_entries(content, [("baby_patterns", "Entry 1")])
    assert result.strip() == ""


def test_rebuild_remove_nothing():
    result = _rebuild_without_entries(_SAMPLE, [])
    # All original entries should still be present
    assert "Feeds every 3 hours" in result
    assert "White noise helps" in result
    assert "Rocking alone" in result


def test_rebuild_entry_not_in_content_is_noop():
    content = "## Baby Patterns\n- Real entry\n"
    result = _rebuild_without_entries(content, [("baby_patterns", "Ghost entry")])
    assert "Real entry" in result


def test_rebuild_multi_section_partial_removal():
    result = _rebuild_without_entries(
        _SAMPLE,
        [
            ("baby_patterns", "Feeds every 3 hours"),
            ("what_works", "White noise helps"),
        ],
    )
    assert "Feeds every 3 hours" not in result
    assert "White noise helps" not in result
    assert "Prefers left side first" in result
    assert "Swaddling during naps" in result
    assert "Rocking alone" in result


def test_rebuild_oldest_batch_round_trip():
    """Simulate the actual archive flow: parse entries, take first 10, rebuild."""
    lines = [f"- Pattern {i}" for i in range(15)]
    content = "## Baby Patterns\n" + "\n".join(lines) + "\n"
    entries = _parse_memory_entries(content)
    to_archive = entries[:10]
    result = _rebuild_without_entries(content, to_archive)
    remaining = _parse_memory_entries(result)
    assert len(remaining) == 5
    for _, text in remaining:
        assert text.startswith("Pattern 1")  # entries 10-14


def test_rebuild_section_order_preserved():
    result = _rebuild_without_entries(
        _SAMPLE,
        [("baby_patterns", "Feeds every 3 hours")],
    )
    bp_idx = result.index("## Baby Patterns")
    ww_idx = result.index("## What Works")
    assert bp_idx < ww_idx


def test_rebuild_no_double_blank_lines():
    """Removing entries should not leave runs of 3+ blank lines."""
    result = _rebuild_without_entries(
        _SAMPLE,
        [("baby_patterns", "Feeds every 3 hours"), ("what_works", "White noise helps")],
    )
    assert "\n\n\n" not in result
