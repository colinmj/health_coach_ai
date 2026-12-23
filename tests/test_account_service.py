"""Account deletion (features/account/service.py). DB and Clerk are mocked."""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from features.account import service


def _conn_returning(row):
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = row

    @contextmanager
    def _get_conn():
        yield conn

    return conn, _get_conn


def test_missing_user_returns_false_and_skips_clerk():
    conn, get_conn = _conn_returning(None)
    with patch("features.account.service.get_connection", get_conn), \
         patch("features.account.service.delete_clerk_user") as clerk:
        assert service.delete_account(5) is False
    clerk.assert_not_called()
    assert conn.execute.call_count == 1  # only the lookup, no DELETE


def test_deletes_row_then_clerk_user():
    conn, get_conn = _conn_returning({"id": 5, "clerk_user_id": "user_abc"})
    with patch("features.account.service.get_connection", get_conn), \
         patch("features.account.service.delete_clerk_user") as clerk:
        assert service.delete_account(5) is True
    assert conn.execute.call_args_list[1].args == ("DELETE FROM users WHERE id = %s", (5,))
    clerk.assert_called_once_with("user_abc")


def test_clerk_failure_is_swallowed(monkeypatch):
    monkeypatch.setenv("CLERK_SECRET_KEY", "sk_test")
    with patch("features.account.service.httpx.delete", side_effect=RuntimeError("down")):
        service.delete_clerk_user("user_abc")  # must not raise
