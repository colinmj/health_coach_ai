"""Account lifecycle: permanent deletion of a user and their Clerk identity."""

import logging
import os

import httpx

from db.connection import get_connection

_log = logging.getLogger(__name__)


def delete_clerk_user(clerk_user_id: str) -> None:
    """Best-effort delete of the Clerk user; logs and swallows failures."""
    secret = os.environ.get("CLERK_SECRET_KEY", "")
    if not secret:
        return
    try:
        httpx.delete(
            f"https://api.clerk.com/v1/users/{clerk_user_id}",
            headers={"Authorization": f"Bearer {secret}"},
            timeout=10,
        )
    except Exception as e:
        _log.warning("Failed to delete Clerk user %s: %s", clerk_user_id, e)


def delete_account(user_id: int) -> bool:
    """Delete the users row (cascading to all data), then the Clerk account.

    Returns False if the user doesn't exist.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, clerk_user_id FROM users WHERE id = %s", (user_id,)
        ).fetchone()
        if row is None:
            return False
        clerk_user_id = row["clerk_user_id"]
        conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
        conn.commit()
    if clerk_user_id:
        delete_clerk_user(clerk_user_id)
    return True
