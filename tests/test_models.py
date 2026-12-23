"""Tests for model configuration and for handling thinking blocks."""

import importlib
import json
from types import SimpleNamespace

import pytest
from anthropic.types import RawContentBlockDeltaEvent, RawContentBlockStartEvent
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import agent.models as models
from agent import sessions

_DEFAULTS = {
    "MAIN_MODEL": "claude-sonnet-5-5",
    "FAST_MODEL": "claude-haiku-5-5",
    "VISION_MODEL": "claude-sonnet-5-5",
    "EXTRACTION_MODEL": "claude-sonnet-5-5",
}
_THINKING = {"type": "thinking", "thinking": "", "signature": "sig"}


@pytest.fixture
def reload_models(monkeypatch):
    """Reload agent.models under a controlled environment, then restore it."""
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    for name in _DEFAULTS:
        monkeypatch.delenv(name, raising=False)

    def _reload(**env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return importlib.reload(models)

    yield _reload
    monkeypatch.undo()
    importlib.reload(models)


def test_defaults(reload_models):
    reloaded = reload_models()
    assert {name: getattr(reloaded, name) for name in _DEFAULTS} == _DEFAULTS


@pytest.mark.parametrize("name", _DEFAULTS)
def test_env_override(reload_models, name):
    assert getattr(reload_models(**{name: "custom-model"}), name) == "custom-model"


@pytest.mark.parametrize("name", _DEFAULTS)
def test_empty_env_value_uses_default(reload_models, name):
    assert getattr(reload_models(**{name: ""}), name) == _DEFAULTS[name]


def test_response_text_skips_thinking():
    response = SimpleNamespace(content=[
        SimpleNamespace(type="thinking", thinking=""),
        SimpleNamespace(type="text", text=' {"a": 1} '),
    ])
    assert models.response_text(response) == '{"a": 1}'


def test_load_messages_strips_thinking(db):
    user_id = db._test_ids["user_id"]
    session_id = db.execute(
        "INSERT INTO sessions (user_id, title) VALUES (%s, 't') RETURNING id", (user_id,)
    ).fetchone()["id"]
    tool_use = {"type": "tool_use", "id": "t1", "name": "f", "input": {}}
    sessions.append_messages(session_id, user_id=user_id, new_messages=[
        HumanMessage("hi"),
        AIMessage(content=[_THINKING, tool_use], tool_calls=[{"name": "f", "args": {}, "id": "t1"}]),
        ToolMessage("result", tool_call_id="t1"),
        AIMessage(content=[_THINKING, {"type": "text", "text": "answer"}]),
        AIMessage(content=[_THINKING]),
    ])

    loaded = sessions.load_messages(session_id, user_id=user_id)

    assert [m.type for m in loaded] == ["human", "ai", "tool", "ai"]
    assert loaded[1].content == [tool_use]
    assert loaded[1].tool_calls[0]["id"] == "t1"
    assert loaded[3].text == "answer"
    assert "thinking" not in json.dumps([m.content for m in loaded])


def test_streamed_empty_thinking_survives_replay():
    """langchain-anthropic 1.4.0 dropped the required 'thinking' field here."""
    llm = ChatAnthropic(model_name="claude-sonnet-5-5", api_key="test")
    events = [
        RawContentBlockStartEvent.model_validate({
            "type": "content_block_start", "index": 0,
            "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
        RawContentBlockDeltaEvent.model_validate({
            "type": "content_block_delta", "index": 0,
            "delta": {"type": "signature_delta", "signature": "sig"}}),
        RawContentBlockStartEvent.model_validate({
            "type": "content_block_start", "index": 1,
            "content_block": {"type": "tool_use", "id": "t1", "name": "f", "input": {}}}),
        RawContentBlockDeltaEvent.model_validate({
            "type": "content_block_delta", "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": "{}"}}),
    ]
    message, start = None, None
    for event in events:
        chunk, start = llm._make_message_chunk_from_anthropic_event(
            event, coerce_content_to_string=False, block_start_event=start)
        if chunk is not None:
            message = chunk if message is None else message + chunk

    payload = llm._get_request_payload(
        [HumanMessage("hi"), message, ToolMessage("r", tool_call_id="t1")])

    assert payload["messages"][1]["content"][0] == _THINKING
