"""Sync orchestration and status (integrations/sync_runner.py)."""

from unittest.mock import MagicMock, patch

import pytest

from integrations import credentials, sync_runner


@pytest.fixture
def user(db, monkeypatch):
    monkeypatch.setattr(db, "commit", lambda: None)  # keep the test transaction rollback-only
    return db.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]


def _connect(db, user, source, auth_type="oauth"):
    db.execute(
        "INSERT INTO user_integrations (user_id, source, auth_type, access_token) VALUES (%s, %s, %s, 'tok')",
        (user, source, auth_type),
    )


def test_status_adds_catalogue_labels(db, user):
    _connect(db, user, "whoop")
    _connect(db, user, "mystery", "upload")
    status = {r["source"]: r for r in sync_runner.get_sync_status(user)}
    assert status["whoop"]["label"] == "Whoop" and status["whoop"]["authorized"] is True
    assert "sleep" in status["whoop"]["data_types"]
    assert status["mystery"]["label"] == "mystery" and status["mystery"]["data_types"] == []


def test_run_pending_syncs_only_runs_connected_and_due(db, user):
    _connect(db, user, "whoop")
    _connect(db, user, "withings")
    whoop, withings, hevy = MagicMock(), MagicMock(side_effect=RuntimeError("boom")), MagicMock()
    handlers = {"whoop": whoop, "withings": withings, "hevy": hevy}
    with patch.dict(sync_runner._SYNC_HANDLERS, handlers), \
         patch("integrations.sync_runner.needs_sync", side_effect=lambda uid, src: src != "whoop"):
        sync_runner.run_pending_syncs(user)  # a failing handler must not stop the rest
    whoop.assert_not_called()    # connected but throttled
    withings.assert_called_once()
    hevy.assert_not_called()     # not connected


def test_import_cronometer_marks_synced(db, user):
    _connect(db, user, "cronometer", "upload")
    with patch("integrations.sync_runner.auto_sync_csv", return_value={"rows": 3}):
        assert sync_runner.import_cronometer_csv(user, b"csv") == {"rows": 3}
    assert credentials.get_last_synced_at(user, "cronometer") is not None
