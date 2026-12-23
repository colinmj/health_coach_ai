"""Session and message persistence for the LangGraph agent.

Each session is a conversation thread. Messages are stored as JSON-serialized
LangChain message dicts so they can be round-tripped through messages_from_dict
and fed back into create_react_agent as full history.

Tenant isolation: every function that reads or writes a session's messages takes the
caller's user_id and checks the session belongs to them. Session ids come from the
client, so a bare session_id must never be trusted.
"""

import json

from psycopg import sql
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, messages_from_dict, messages_to_dict

from db.connection import get_connection


class SessionNotFound(Exception):
    """The session doesn't exist, or belongs to another user. Callers should treat
    both the same (404), so they can't be used to probe for other users' sessions."""


def session_belongs_to(user_id: int, session_id: int) -> bool:
    with get_connection() as conn:
        return _owns(conn, user_id, session_id)


def _owns(conn, user_id: int, session_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM sessions WHERE id = %s AND user_id = %s",
        (session_id, user_id),
    ).fetchone() is not None


def create_session(user_id: int, title: str, session_type: str = "chat") -> int:
    """Create a new session and return its id. Title is truncated to 120 chars."""
    with get_connection() as conn:
        row = conn.execute(
            "INSERT INTO sessions (user_id, title, session_type) VALUES (%s, %s, %s) RETURNING id",
            (user_id, title[:120], session_type),
        ).fetchone()
        assert row is not None
        return row["id"]


def _compress_history(messages: list, max_tool_chars: int = 1500) -> list:
    """Replace oversized ToolMessage content with a truncated summary.

    Keeps the first max_tool_chars of each ToolMessage so the agent
    retains context about which tool was called and the shape of the result,
    while avoiding the token bloat of replaying full JSON datasets.
    """
    compressed = []
    for msg in messages:
        if isinstance(msg, ToolMessage) and len(str(msg.content)) > max_tool_chars:
            content = str(msg.content)
            summary = content[:max_tool_chars] + f"\n[... {len(content) - max_tool_chars} chars truncated from history]"
            msg = ToolMessage(content=summary, tool_call_id=msg.tool_call_id)
        compressed.append(msg)
    return compressed


def _strip_thinking(messages: list) -> list:
    """Remove thinking blocks from saved AI messages.

    The API ties each thinking block to the exact conversation that produced it. History
    is trimmed and truncated here and the system prompt is rebuilt every turn, so replaying
    old blocks can be rejected with a 400. Within a turn, LangGraph keeps them intact.
    """
    stripped = []
    for msg in messages:
        if isinstance(msg, AIMessage) and isinstance(msg.content, list):
            content = [
                b for b in msg.content
                if not (isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking"))
            ]
            if not content and not msg.tool_calls:
                continue
            msg = msg.model_copy(update={"content": content})
        stripped.append(msg)
    return stripped


_HISTORY_MESSAGE_LIMIT = 60  # ~15 ReAct turns (human + AI-plan + tool-result + AI-response per turn)


def load_messages(session_id: int, *, user_id: int) -> list:
    """Return recent messages for a session as LangChain message objects, ordered oldest-first.

    Raises SessionNotFound unless the session belongs to user_id.

    Caps at _HISTORY_MESSAGE_LIMIT to prevent input-token bloat on long sessions.
    Tool message content is further truncated by _compress_history, and thinking blocks
    are removed by _strip_thinking.
    """
    with get_connection() as conn:
        if not _owns(conn, user_id, session_id):
            raise SessionNotFound(session_id)
        rows = conn.execute(
            """
            SELECT m.content FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE m.session_id = %s AND s.user_id = %s
            ORDER BY m.id DESC LIMIT %s
            """,
            (session_id, user_id, _HISTORY_MESSAGE_LIMIT),
        ).fetchall()
    if not rows:
        return []
    # fetchall returned newest-first; reverse to restore chronological order
    rows = list(reversed(rows))
    messages = messages_from_dict([json.loads(r["content"]) for r in rows])

    # If history was trimmed mid-session, the first message may be a ToolMessage or
    # mid-sequence AIMessage — Anthropic requires every tool_result to have a preceding
    # tool_use. Trim to the first HumanMessage to guarantee a clean turn boundary.
    for i, msg in enumerate(messages):
        if isinstance(msg, HumanMessage):
            messages = messages[i:]
            break

    return _compress_history(_strip_thinking(messages))


def append_messages(session_id: int, new_messages: list, *, user_id: int) -> None:
    """Persist new LangChain message objects. Raises SessionNotFound unless the session is user_id's."""
    dicts = messages_to_dict(new_messages)
    with get_connection() as conn:
        if not _owns(conn, user_id, session_id):
            raise SessionNotFound(session_id)
        for d in dicts:
            role = d["type"]  # human | ai | tool
            tool_name = d.get("data", {}).get("name") if role == "tool" else None
            conn.execute(
                "INSERT INTO messages (session_id, role, content, tool_name) "
                "VALUES (%s, %s, %s, %s)",
                (session_id, role, json.dumps(d), tool_name),
            )


def save_summary(session_id: int, summary: str, *, user_id: int) -> None:
    """Save or update the summary for a session. Raises SessionNotFound unless it's user_id's."""
    with get_connection() as conn:
        result = conn.execute(
            "UPDATE sessions SET summary = %s, updated_at = NOW() WHERE id = %s AND user_id = %s",
            (summary, session_id, user_id),
        )
        if result.rowcount == 0:
            raise SessionNotFound(session_id)


def get_recent_context(user_id: int, exclude_session_id: int | None = None) -> str:
    """Return a formatted excerpt of the most recent prior session for cross-session memory.

    Filters to human and AI messages only (skips tool call/result noise).
    Only includes AI messages that have actual text content (skips pure tool-dispatch steps).
    Returns an empty string if no prior sessions exist.
    """
    with get_connection() as conn:
        query = (
            "SELECT id, title FROM sessions WHERE user_id = %s AND session_type = 'chat'"
            + (" AND id != %s" if exclude_session_id is not None else "")
            + " ORDER BY created_at DESC LIMIT 1"
        )
        params = (user_id, exclude_session_id) if exclude_session_id is not None else (user_id,)
        session = conn.execute(query, params).fetchone()
        if not session:
            return ""

        rows = conn.execute(
            """
            SELECT m.role, m.content FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE m.session_id = %s AND s.user_id = %s AND m.role IN ('human', 'ai')
            ORDER BY m.id DESC LIMIT 16
            """,
            (session["id"], user_id),
        ).fetchall()

    if not rows:
        return ""

    lines = [f"## Most recent session: \"{session['title']}\"\n"]
    turns = 0
    for row in reversed(rows):
        if turns >= 8:
            break
        d = json.loads(row["content"])
        raw_content = d.get("data", {}).get("content", "")

        # AI messages with tool_calls have content as a list of blocks; extract text only
        if isinstance(raw_content, list):
            text = " ".join(
                block.get("text", "")
                for block in raw_content
                if isinstance(block, dict) and block.get("type") == "text"
            ).strip()
        else:
            text = (raw_content or "").strip()

        if not text:
            continue  # skip tool-dispatch AI steps and empty messages

        label = "User" if row["role"] == "human" else "Assistant"
        lines.append(f"**{label}:** {text[:600]}")
        turns += 1

    if len(lines) == 1:
        return ""
    return "\n".join(lines)


# ─── Session management (used by the /sessions API) ───────────────────────────

_SESSION_COLUMNS = "id, title, summary, pinned, created_at, updated_at"
_UPDATABLE_SESSION_FIELDS = ("title", "pinned")


def list_sessions(user_id: int) -> list[dict]:
    """The user's chat sessions, pinned first, then most recently updated."""
    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT {_SESSION_COLUMNS}
            FROM sessions
            WHERE user_id = %s AND session_type = 'chat'
            ORDER BY pinned DESC, updated_at DESC
            """,
            (user_id,),
        ).fetchall()
    return list(rows)


def update_session(user_id: int, session_id: int, updates: dict) -> dict | None:
    """Apply title/pinned updates; None values are ignored (so pinned=False still unpins).

    Raises ValueError if nothing updatable was given. Returns the updated row,
    or None if the session doesn't exist for this user.
    """
    fields = {k: updates[k] for k in _UPDATABLE_SESSION_FIELDS if updates.get(k) is not None}
    if not fields:
        raise ValueError("No updatable fields provided")

    set_clause = sql.SQL(", ").join(
        sql.SQL("{} = %s").format(sql.Identifier(col)) for col in fields
    )
    query = sql.SQL(
        "UPDATE sessions SET {set_clause}, updated_at = NOW() "
        "WHERE id = %s AND user_id = %s "
        "RETURNING " + _SESSION_COLUMNS
    ).format(set_clause=set_clause)

    with get_connection() as conn:
        row = conn.execute(query, [*fields.values(), session_id, user_id]).fetchone()
        if not row:
            return None
        conn.commit()
    return dict(row)


def delete_session(user_id: int, session_id: int) -> bool:
    """Delete a session (messages cascade). Returns False if it doesn't exist for this user."""
    with get_connection() as conn:
        row = conn.execute(
            "DELETE FROM sessions WHERE id = %s AND user_id = %s RETURNING id",
            (session_id, user_id),
        ).fetchone()
        if not row:
            return False
        conn.commit()
    return True


def _message_text(content_json: str) -> str:
    """Plain text of a stored message: joins text blocks, drops tool_use/thinking blocks."""
    raw = json.loads(content_json).get("data", {}).get("content", "")
    if isinstance(raw, list):
        return " ".join(
            block.get("text", "")
            for block in raw
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
    return (raw or "").strip()


def get_session_messages(user_id: int, session_id: int) -> list[dict] | None:
    """Human/AI messages of a session as [{role, text}], or None if the session isn't the user's."""
    with get_connection() as conn:
        if not _owns(conn, user_id, session_id):
            return None

        rows = conn.execute(
            """
            SELECT m.role, m.content
            FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE m.session_id = %s AND s.user_id = %s AND m.role IN ('human', 'ai')
            ORDER BY m.id
            """,
            (session_id, user_id),
        ).fetchall()

    messages = []
    for row in rows:
        text = _message_text(row["content"])
        if text:
            messages.append({"role": row["role"], "text": text})
    return messages
