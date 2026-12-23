"""Goal service behind /goals (features/goals/service.py)."""

import pytest

from features.goals import service


@pytest.fixture
def user(db):
    return db.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]


def _goal_with_actions(db, user):
    return db.execute(
        "SELECT g.id FROM goals g JOIN actions a ON a.goal_id = g.id WHERE g.user_id = %s LIMIT 1",
        (user,),
    ).fetchone()["id"]


def test_get_goal(db, user):
    gid = _goal_with_actions(db, user)
    goal = service.get_goal(user, gid)
    assert goal["id"] == gid and goal["actions"]
    assert service.get_goal(user, -1) is None


def test_delete_goal_cascades_and_checks_owner(db, user):
    gid = _goal_with_actions(db, user)
    other = db.execute(
        "INSERT INTO users (email, name) VALUES ('other@localhost', 'Other') RETURNING id"
    ).fetchone()["id"]
    assert service.delete_goal(other, gid) is False

    assert service.delete_goal(user, gid) is True
    assert db.execute("SELECT 1 FROM goals WHERE id = %s", (gid,)).fetchone() is None
    assert db.execute("SELECT 1 FROM actions WHERE goal_id = %s", (gid,)).fetchone() is None
    assert service.delete_goal(user, gid) is False
