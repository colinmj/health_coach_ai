"""Tests for the update_health_profile agent tool."""

import json

import pytest

from agent.tools import build_tools
from agent.tools.goals import update_health_profile
from db.context import _current_user_id


@pytest.fixture
def user_id(db):
    uid = db._test_ids["user_id"]
    db.execute(
        "UPDATE users SET injuries = 'Left knee ACL; right shoulder impingement', "
        "health_conditions = 'Asthma' WHERE id = %s",
        (uid,),
    )
    token = _current_user_id.set(uid)
    yield uid
    _current_user_id.reset(token)


def _update(field: str, new_text: str) -> dict:
    return json.loads(update_health_profile.invoke({"field": field, "new_text": new_text}))


def _profile(db, uid: int) -> tuple:
    row = db.execute("SELECT injuries, health_conditions FROM users WHERE id = %s", (uid,)).fetchone()
    return row["injuries"], row["health_conditions"]


def test_replaces_one_field_and_reports_before_and_after(db, user_id):
    assert _update("injuries", " Right shoulder impingement ") == {
        "updated": True,
        "field": "injuries",
        "previous": "Left knee ACL; right shoulder impingement",
        "current": "Right shoulder impingement",
    }
    assert _profile(db, user_id) == ("Right shoulder impingement", "Asthma")


def test_blank_text_clears_field(db, user_id):
    assert _update("health_conditions", "  ")["current"] is None
    assert _profile(db, user_id) == ("Left knee ACL; right shoulder impingement", None)


def test_rejects_other_columns(db, user_id):
    assert "error" in _update("email", "x@example.invalid")
    assert _profile(db, user_id) == ("Left knee ACL; right shoulder impingement", "Asthma")


def test_only_changes_current_user(db, user_id):
    other = db.execute(
        "INSERT INTO users (email, injuries) VALUES ('other@localhost', 'Back strain') RETURNING id"
    ).fetchone()["id"]
    _update("injuries", "")
    assert _profile(db, other)[0] == "Back strain"


def test_available_without_any_integrations():
    assert "update_health_profile" in {t.name for t in build_tools({})}
