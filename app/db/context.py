from contextvars import ContextVar

from db.connection import get_connection

_current_user_id: ContextVar[int | None] = ContextVar("current_user_id", default=None)


def set_current_user_id(user_id: int) -> None:
    _current_user_id.set(user_id)


def get_request_user_id() -> int:
    """Return the user_id for the current request.

    Reads from the ContextVar set by set_current_user_id() (via API auth or astream_run).
    Raises RuntimeError if not set.
    """
    uid = _current_user_id.get()
    if uid is not None:
        return uid
    raise RuntimeError(
        "No user_id in context — set_current_user_id() must be called before invoking tools."
    )


def get_cli_user_id() -> int:
    """For CLI sync scripts: return the primary registered user's id.

    Looks up the first user in the DB (by id). Raises if no user exists yet.
    """
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
    if row is None:
        raise RuntimeError("No users found. Register via the web app first.")
    return row["id"]
