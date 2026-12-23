"""Session management functions behind the /sessions API (agent/sessions.py)."""

import json

import pytest

from agent import sessions


@pytest.fixture
def user(db, monkeypatch):
    # Services commit; the shared test connection must stay inside its rollback-only transaction.
    monkeypatch.setattr(db, "commit", lambda: None)
    return db.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]


@pytest.fixture
def other_user(db):
    return db.execute(
        "INSERT INTO users (email, name) VALUES ('other@localhost', 'Other') RETURNING id"
    ).fetchone()["id"]


def test_update_session_sets_fields_and_unpins(db, user):
    sid = sessions.create_session(user, "Old title")
    row = sessions.update_session(user, sid, {"title": "New", "pinned": True})
    assert row["title"] == "New" and row["pinned"] is True
    row = sessions.update_session(user, sid, {"title": None, "pinned": False})
    assert row["title"] == "New" and row["pinned"] is False


def test_update_session_requires_a_field(db, user):
    sid = sessions.create_session(user, "t")
    with pytest.raises(ValueError):
        sessions.update_session(user, sid, {"title": None, "pinned": None})


def test_other_users_session_is_not_found(db, user, other_user):
    sid = sessions.create_session(user, "mine")
    assert sessions.update_session(other_user, sid, {"title": "x"}) is None
    assert sessions.delete_session(other_user, sid) is False
    assert sessions.get_session_messages(other_user, sid) is None
    assert [s["id"] for s in sessions.list_sessions(other_user)] == []


def test_list_and_delete(db, user):
    a = sessions.create_session(user, "a")
    b = sessions.create_session(user, "b")
    sessions.update_session(user, a, {"pinned": True})
    assert [s["id"] for s in sessions.list_sessions(user)][:2] == [a, b]
    assert sessions.delete_session(user, a) is True
    assert a not in [s["id"] for s in sessions.list_sessions(user)]


def test_get_session_messages_extracts_text(db, user):
    sid = sessions.create_session(user, "t")
    rows = [
        ("human", {"type": "human", "data": {"content": " hi "}}),
        ("ai", {"type": "ai", "data": {"content": [
            {"type": "thinking", "thinking": "hmm"},
            {"type": "text", "text": "hello"},
            {"type": "tool_use", "id": "x"},
        ]}}),
        ("ai", {"type": "ai", "data": {"content": [{"type": "tool_use", "id": "y"}]}}),
        ("tool", {"type": "tool", "data": {"content": "tool output"}}),
    ]
    for role, content in rows:
        db.execute(
            "INSERT INTO messages (session_id, role, content) VALUES (%s, %s, %s)",
            (sid, role, json.dumps(content)),
        )
    assert sessions.get_session_messages(user, sid) == [
        {"role": "human", "text": "hi"},
        {"role": "ai", "text": "hello"},
    ]
