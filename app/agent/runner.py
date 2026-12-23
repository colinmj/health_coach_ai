import asyncio
import datetime
import logging
from pathlib import Path
from typing import AsyncGenerator

from dotenv import load_dotenv

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, AIMessageChunk
from langgraph.prebuilt import create_react_agent

from agent.context import build_context_block
from agent.followups import _generate_followups
from agent.models import MAIN_MODEL
from agent.tools import build_tools
from agent.tools._config import build_source_map
from agent import sessions
from policy.tool_confirmation import ConfirmationRequired, get_pending_confirmation, set_confirmed
from db.context import get_request_user_id, set_current_user_id

load_dotenv()

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT_TEMPLATE = (Path(__file__).parent / "prompts" / "system.md").read_text()


def run(query: str, session_id: int | None = None) -> tuple[str, int]:
    """Invoke the agent for one turn.

    If session_id is None, a new session is created.
    Returns (response_text, session_id).
    Raises sessions.SessionNotFound if session_id isn't the current user's.
    """
    today = datetime.date.today().isoformat()
    user_id = get_request_user_id()

    if session_id is None:
        session_id = sessions.create_session(user_id, query)
        history = []
    else:
        history = sessions.load_messages(session_id, user_id=user_id)  # checks ownership

    source_map = build_source_map(user_id)
    context = build_context_block(user_id, current_session_id=session_id, source_map=source_map)
    prompt = _SYSTEM_PROMPT_TEMPLATE.format(today=today, context=context)

    llm = ChatAnthropic(
        model_name=MAIN_MODEL, effort="medium", max_tokens=16000,
        timeout=60, stop=None, max_retries=5,
    )
    agent = create_react_agent(llm, build_tools(source_map), prompt=prompt)

    input_messages = history + [HumanMessage(content=query)]
    result = agent.invoke({"messages": input_messages}, config={"recursion_limit": 10})

    new_messages = result["messages"][len(history):]
    sessions.append_messages(session_id, new_messages, user_id=user_id)

    response = result["messages"][-1].content
    if isinstance(response, list):
        response = " ".join(
            block.get("text", "")
            for block in response
            if isinstance(block, dict) and block.get("type") == "text"
        )

    return response, session_id


async def astream_run(
    query: str,
    session_id: int | None = None,
    user_id: int | None = None,
    confirmed: bool = False,
) -> AsyncGenerator[dict, None]:
    """Stream one agent turn, yielding event dicts.

    Event types:
      {"type": "tool_start", "name": "<tool_name>"}  — tool is about to be called
      {"type": "token",      "text": "..."}           — AI response text token
      {"type": "done",       "session_id": <int>}     — stream finished, messages persisted
      {"type": "error",      "error": "..."}          — e.g. session_id isn't this user's
                                                       (then nothing else is yielded)
    """
    today = datetime.date.today().isoformat()
    if user_id is None:
        user_id = get_request_user_id()
    set_current_user_id(user_id)
    set_confirmed(confirmed)

    if session_id is None:
        session_id = sessions.create_session(user_id, query)
        history = []
    else:
        try:
            history = sessions.load_messages(session_id, user_id=user_id)  # checks ownership
        except sessions.SessionNotFound:
            logger.warning("astream_run: user %s requested session %s they don't own", user_id, session_id)
            yield {"type": "error", "error": "Session not found"}
            return

    source_map = build_source_map(user_id)
    context = build_context_block(user_id, current_session_id=session_id, source_map=source_map)
    prompt = _SYSTEM_PROMPT_TEMPLATE.format(today=today, context=context)

    llm = ChatAnthropic(
        model_name=MAIN_MODEL, effort="medium", max_tokens=16000,
        timeout=60, stop=None, max_retries=5,
    )
    agent = create_react_agent(llm, build_tools(source_map), prompt=prompt)
    input_messages = history + [HumanMessage(content=query)]

    final_state = None
    announced: set[str] = set()

    _MAX_RETRIES = 5
    for _attempt in range(_MAX_RETRIES):
        tokens_yielded_this_attempt = False
        try:
            async for mode, data in agent.astream(
                {"messages": input_messages},
                stream_mode=["messages", "values"],
                config={"recursion_limit": 10},
            ):
                if mode == "messages":
                    if not isinstance(data, tuple):
                        continue
                    chunk, _metadata = data
                    if isinstance(chunk, AIMessageChunk):
                        for tc in chunk.tool_call_chunks or []:
                            key = str(tc.get("index", ""))
                            if tc.get("name") and key not in announced:
                                announced.add(key)
                                yield {"type": "tool_start", "name": tc["name"]}
                                _tool_tokens = {
                                    "create_goal": "Saving your goal...",
                                }
                                if tc["name"] in _tool_tokens:
                                    tokens_yielded_this_attempt = True
                                    yield {"type": "token", "text": _tool_tokens[tc["name"]]}
                        if isinstance(chunk.content, str) and chunk.content:
                            tokens_yielded_this_attempt = True
                            yield {"type": "token", "text": chunk.content}
                        elif isinstance(chunk.content, list):
                            for block in chunk.content:
                                if isinstance(block, dict) and block.get("type") == "text":
                                    text = block.get("text", "")
                                    if text:
                                        tokens_yielded_this_attempt = True
                                        yield {"type": "token", "text": text}
                elif mode == "values":
                    final_state = data
                    pending = get_pending_confirmation()
                    if pending is not None:
                        yield pending.to_event()
                        yield {"type": "done", "session_id": session_id}
                        return
            break
        except Exception as exc:
            status = getattr(exc, 'status_code', None)
            body = getattr(exc, 'body', None) or {}
            error_type = body.get('error', {}).get('type', '') if isinstance(body, dict) else ''
            is_overloaded = status == 529 or error_type == 'overloaded_error'

            if status == 429:
                logger.warning("Rate limit hit (429) during agent stream: %s", exc)
                if tokens_yielded_this_attempt:
                    yield {"type": "stream_reset"}
                yield {
                    "type": "error",
                    "error": "I hit a rate limit — the conversation context is too large. "
                             "Please start a new chat or wait a moment and try again.",
                }
                yield {"type": "done", "session_id": session_id}
                return
            if not is_overloaded or _attempt == _MAX_RETRIES - 1:
                raise
            if tokens_yielded_this_attempt:
                yield {"type": "stream_reset"}
            await asyncio.sleep(2 ** _attempt)

    if final_state and isinstance(final_state, dict):
        new_messages = final_state["messages"][len(history):]
        sessions.append_messages(session_id, new_messages, user_id=user_id)

        try:
            human_msg = next(
                (m for m in reversed(final_state["messages"]) if isinstance(m, HumanMessage)),
                None,
            )
            ai_msg = final_state["messages"][-1]
            ai_text = (
                ai_msg.content if isinstance(ai_msg.content, str)
                else " ".join(
                    b.get("text", "") for b in ai_msg.content
                    if isinstance(b, dict) and b.get("type") == "text"
                )
            )
            if human_msg and ai_text:
                questions = await _generate_followups(human_msg.content, ai_text)
                if questions:
                    yield {"type": "suggested_questions", "questions": questions}
        except Exception:
            logger.warning("Failed to generate follow-up questions", exc_info=True)

    yield {"type": "done", "session_id": session_id}


if __name__ == "__main__":
    import sys
    from db.context import get_cli_user_id

    set_current_user_id(get_cli_user_id())

    async def _repl() -> None:
        current_session: int | None = None
        first_query = " ".join(sys.argv[1:])

        async def _ask(q: str) -> None:
            nonlocal current_session
            print("\nAssistant: ", end="", flush=True)
            async for event in astream_run(q, current_session):
                if event["type"] == "token":
                    print(event["text"], end="", flush=True)
                elif event["type"] == "tool_start":
                    print(f"\n[{event['name']}...]", end="", flush=True)
                elif event["type"] == "done":
                    current_session = event["session_id"]
            print("\n")

        if first_query:
            await _ask(first_query)

        while True:
            try:
                query = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not query:
                continue
            await _ask(query)

    asyncio.run(_repl())
