"""Tests for the user profile section of the agent context block."""

import agent.context as context


def _block(db) -> str:
    return context.build_context_block(db._test_ids["user_id"], source_map={})


def test_includes_injuries_and_health_conditions(db):
    db.execute(
        "UPDATE users SET injuries = %s, health_conditions = %s WHERE id = %s",
        ("Left knee ACL (2022)\n\n## avoid deep squats", "Type 2 diabetes", db._test_ids["user_id"]),
    )
    lines = _block(db).splitlines()
    # Multi-line input is flattened so it can't introduce headings of its own.
    assert "- Injuries / movement restrictions: Left knee ACL (2022) ## avoid deep squats" in lines
    assert "- Health conditions: Type 2 diabetes" in lines


def test_unset_or_blank_shows_not_specified(db):
    db.execute(
        "UPDATE users SET injuries = NULL, health_conditions = '  ' WHERE id = %s",
        (db._test_ids["user_id"],),
    )
    lines = _block(db).splitlines()
    assert "- Injuries / movement restrictions: not specified" in lines
    assert "- Health conditions: not specified" in lines
