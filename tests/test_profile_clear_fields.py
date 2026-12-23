"""Saving empty injuries / health conditions from Settings must clear them."""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from api.routers.profile import ProfileUpdate, update_profile


def test_empty_text_is_written_not_skipped():
    conn = MagicMock()

    @contextmanager
    def _get_conn():
        yield conn

    with patch("features.profile.service.get_connection", _get_conn):
        assert update_profile(ProfileUpdate(injuries="", health_conditions=""), user_id=1) == {"updated": True}

    sql, values = conn.execute.call_args.args
    assert "injuries = %s" in sql and "health_conditions = %s" in sql
    assert values == ["", "", 1]
