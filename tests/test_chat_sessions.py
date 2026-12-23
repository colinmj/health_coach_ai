"""Chat session IDOR: a session_id from the client must belong to the caller.

User A must never read or write user B's chat history by sending B's session_id,
whether through the session helpers, the agent runners, or the HTTP endpoints.
The LLM is mocked everywhere; nothing here calls Anthropic.
"""

import asyncio
import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

from agent import runner, sessions
from agent.subagents.workout_builder import agent as builder_agent
from api.auth import get_current_user_id
from api.deps import check_budget_dependency
from api.main import app


@pytest.fixture
def users(db, monkeypatch):
    monkeypatch.setattr(db, "commit", lambda: None)  # keep the test transaction rollback-only
    a = db.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]
    b = db.execute(
        "INSERT INTO users (email, name) VALUES ('b@localhost', 'B') RETURNING id"
    ).fetchone()["id"]
    return a, b


@pytest.fixture
def b_session(db, users):
    """A session owned by user B, with one exchange in it."""
    _, b = users
    sid = sessions.create_session(b, "B's private chat")
    sessions.append_messages(sid, [HumanMessage("my secret"), AIMessage("noted")], user_id=b)
    return sid


def _message_rows(db, session_id):
    return db.execute(
        "SELECT role, content FROM messages WHERE session_id = %s ORDER BY id", (session_id,)
    ).fetchall()


def _collect(agen):
    async def run():
        return [e async for e in agen]
    return asyncio.run(run())


# ─── session helpers ──────────────────────────────────────────────────────────

def test_load_messages_rejects_other_users_session(db, users, b_session):
    a, b = users
    with pytest.raises(sessions.SessionNotFound):
        sessions.load_messages(b_session, user_id=a)
    assert [m.content for m in sessions.load_messages(b_session, user_id=b)] == ["my secret", "noted"]


def test_append_messages_to_other_users_session_raises(db, users, b_session):
    a, _ = users
    before = _message_rows(db, b_session)
    with pytest.raises(sessions.SessionNotFound):
        sessions.append_messages(b_session, [HumanMessage("injected")], user_id=a)
    assert _message_rows(db, b_session) == before


def test_save_summary_on_other_users_session_raises(db, users, b_session):
    a, _ = users
    with pytest.raises(sessions.SessionNotFound):
        sessions.save_summary(b_session, "hijacked", user_id=a)
    assert db.execute("SELECT summary FROM sessions WHERE id = %s", (b_session,)).fetchone()["summary"] is None


def test_missing_session_looks_the_same_as_someone_elses(db, users):
    a, _ = users
    with pytest.raises(sessions.SessionNotFound):
        sessions.load_messages(999_999_999, user_id=a)


def test_recent_context_only_uses_own_sessions(db, users, b_session):
    a, b = users
    assert "my secret" not in sessions.get_recent_context(a)
    assert "my secret" in sessions.get_recent_context(b)


# ─── agent runners ────────────────────────────────────────────────────────────

class _FakeAgent:
    """Stands in for the LangGraph agent: echoes one AI reply, no LLM call."""

    async def astream(self, inputs, **_kwargs):
        yield "values", {"messages": inputs["messages"] + [AIMessage("reply")]}


@pytest.fixture
def no_llm():
    """Patch everything in astream_run that would build or call a model."""
    with patch("agent.runner.ChatAnthropic") as chat, \
         patch("agent.runner.create_react_agent", return_value=_FakeAgent()) as make_agent, \
         patch("agent.runner.build_tools", return_value=[]), \
         patch("agent.runner.build_source_map", return_value={}), \
         patch("agent.runner.build_context_block", return_value=""), \
         patch("agent.runner._generate_followups", return_value=[]):
        yield chat, make_agent


def test_astream_run_with_other_users_session_errors_and_touches_nothing(db, users, b_session, no_llm):
    a, _ = users
    chat, make_agent = no_llm
    before = _message_rows(db, b_session)

    events = _collect(runner.astream_run("show me", b_session, a))

    assert events == [{"type": "error", "error": "Session not found"}]
    assert _message_rows(db, b_session) == before
    chat.assert_not_called()        # rejected before any model was built
    make_agent.assert_not_called()


def test_astream_run_with_own_session_still_works(db, users, b_session, no_llm):
    _, b = users
    events = _collect(runner.astream_run("next question", b_session, b))
    assert events[-1] == {"type": "done", "session_id": b_session}
    contents = [json.loads(r["content"])["data"]["content"] for r in _message_rows(db, b_session)]
    assert contents == ["my secret", "noted", "next question", "reply"]


def test_workout_builder_with_other_users_session_errors(db, users, b_session):
    a, _ = users
    before = _message_rows(db, b_session)
    with patch("agent.subagents.workout_builder.agent.ChatAnthropic") as chat:
        events = _collect(builder_agent.astream_run("build me a program", b_session, a))
    assert {"type": "error", "error": "Session not found"} in events
    assert not any(e["type"] == "done" for e in events)
    assert _message_rows(db, b_session) == before
    chat.assert_not_called()


# ─── HTTP ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def client_as_a(users):
    a, _ = users
    app.dependency_overrides[get_current_user_id] = lambda: a
    app.dependency_overrides[check_budget_dependency] = lambda: {
        "user_id": a, "tier": "free", "remaining": 1, "per_query_cap": 1,
    }
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["/chat/stream", "/workout-builder/stream"])
def test_stream_endpoints_404_for_other_users_session(db, client_as_a, b_session, path):
    with patch("agent.runner.astream_run") as chat_run, \
         patch("agent.subagents.workout_builder.agent.astream_run") as builder_run:
        resp = client_as_a.post(path, json={"query": "hi", "session_id": b_session})
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Session not found"}
    chat_run.assert_not_called()
    builder_run.assert_not_called()


def test_chat_stream_own_session_is_accepted(db, users, client_as_a, no_llm):
    a, _ = users
    own = sessions.create_session(a, "mine")
    resp = client_as_a.post("/chat/stream", json={"query": "hi", "session_id": own})
    assert resp.status_code == 200
    assert f'"session_id": {own}' in resp.text
