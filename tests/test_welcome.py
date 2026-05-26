"""
Unit tests for agent/welcome.py — no DB required.
"""

from agent.welcome import WELCOME_MESSAGE_TEMPLATE, render_welcome


def test_render_welcome_substitutes_agent_name():
    result = render_welcome(agent_name="Luna", baby_name="Goldie")
    assert "Luna" in result


def test_render_welcome_substitutes_baby_name():
    result = render_welcome(agent_name="Luna", baby_name="Goldie")
    assert "Goldie" in result


def test_render_welcome_no_unformatted_placeholders():
    result = render_welcome(agent_name="Luna", baby_name="Goldie")
    assert "{agent_name}" not in result
    assert "{baby_name}" not in result


def test_render_welcome_is_nonempty():
    assert render_welcome(agent_name="Luna", baby_name="Goldie").strip()


def test_render_welcome_different_names():
    a = render_welcome(agent_name="Stella", baby_name="Max")
    b = render_welcome(agent_name="Luna", baby_name="Goldie")
    assert "Stella" in a and "Max" in a
    assert "Luna" in b and "Goldie" in b
    assert a != b


def test_template_contains_example_prompts():
    assert "nursing" in WELCOME_MESSAGE_TEMPLATE
    assert "asleep" in WELCOME_MESSAGE_TEMPLATE
    assert "diaper" in WELCOME_MESSAGE_TEMPLATE.lower()
