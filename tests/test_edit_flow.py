"""
Unit tests for the edit-flow helpers in api/main.py.

No DB required — tests the pure functions only:
  - _append_to_memory_content
  - _proposal_keyboard
  - _paginate
"""

from api.main import _append_to_memory_content, _paginate, _proposal_keyboard


# ---------------------------------------------------------------------------
# _proposal_keyboard
# ---------------------------------------------------------------------------

def test_proposal_keyboard_has_three_buttons():
    kb = _proposal_keyboard("abc-123")
    buttons = kb["inline_keyboard"][0]
    assert len(buttons) == 3


def test_proposal_keyboard_callback_data():
    pid = "550e8400-e29b-41d4-a716-446655440000"
    kb = _proposal_keyboard(pid)
    data = {b["callback_data"] for b in kb["inline_keyboard"][0]}
    assert f"save:{pid}" in data
    assert f"edit:{pid}" in data
    assert f"skip:{pid}" in data


# ---------------------------------------------------------------------------
# _append_to_memory_content
# ---------------------------------------------------------------------------

def test_append_creates_section_when_absent():
    result = _append_to_memory_content("", "baby_patterns", "Feeds every 3 hours")
    assert "## Baby Patterns" in result
    assert "- Feeds every 3 hours" in result


def test_append_under_existing_section():
    content = "## Baby Patterns\n- First entry\n"
    result = _append_to_memory_content(content, "baby_patterns", "Second entry")
    assert "- First entry" in result
    assert "- Second entry" in result
    assert result.index("- First entry") < result.index("- Second entry")


def test_append_does_not_duplicate_section_header():
    content = "## Baby Patterns\n- First entry\n"
    result = _append_to_memory_content(content, "baby_patterns", "Second entry")
    assert result.count("## Baby Patterns") == 1


def test_append_inserts_before_next_section():
    content = (
        "## Baby Patterns\n"
        "- First entry\n"
        "## What Works\n"
        "- White noise\n"
    )
    result = _append_to_memory_content(content, "baby_patterns", "New pattern")
    lines = result.split("\n")
    new_idx = next(i for i, l in enumerate(lines) if "New pattern" in l)
    what_works_idx = next(i for i, l in enumerate(lines) if "## What Works" in l)
    assert new_idx < what_works_idx


def test_append_what_works_section():
    result = _append_to_memory_content("", "what_works", "White noise helps")
    assert "## What Works" in result
    assert "- White noise helps" in result


def test_append_what_doesnt_work_section():
    result = _append_to_memory_content("", "what_doesnt_work", "Rocking alone")
    assert "## What Doesn't Work" in result
    assert "- Rocking alone" in result


def test_append_family_preferences_section():
    result = _append_to_memory_content("", "family_preferences", "Hale logs feeds")
    assert "## Family Preferences" in result
    assert "- Hale logs feeds" in result


def test_append_multiple_entries_accumulate():
    content = ""
    for i in range(3):
        content = _append_to_memory_content(content, "baby_patterns", f"Entry {i}")
    for i in range(3):
        assert f"Entry {i}" in content


def test_append_preserves_other_sections():
    content = (
        "## What Works\n"
        "- White noise\n"
    )
    result = _append_to_memory_content(content, "baby_patterns", "Feeds every 3h")
    assert "## What Works" in result
    assert "- White noise" in result
    assert "## Baby Patterns" in result


# ---------------------------------------------------------------------------
# _paginate
# ---------------------------------------------------------------------------

def test_paginate_short_text_returns_one_chunk():
    chunks = _paginate("hello", limit=100)
    assert chunks == ["hello"]


def test_paginate_exact_limit():
    text = "x" * 100
    chunks = _paginate(text, limit=100)
    assert len(chunks) == 1


def test_paginate_splits_at_limit():
    text = "x" * 250
    chunks = _paginate(text, limit=100)
    assert len(chunks) == 3
    assert all(len(c) <= 100 for c in chunks)
    assert "".join(chunks) == text


def test_paginate_empty_returns_one_empty_chunk():
    chunks = _paginate("")
    assert chunks == [""]
