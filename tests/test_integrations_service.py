"""Connect/disconnect and data-import functions (integrations/credentials.py)."""

import pytest

from integrations import credentials


@pytest.fixture
def user(db, monkeypatch):
    monkeypatch.setattr(db, "commit", lambda: None)  # keep the test transaction rollback-only
    return db.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]


def _workout_source(db, user):
    return db.execute("SELECT workout_source FROM users WHERE id = %s", (user,)).fetchone()["workout_source"]


def test_activate_ignores_unknown_sources_and_sets_workout_source(db, user):
    assert credentials.activate_integrations(user, ["nope"], {}) == 0
    assert credentials.activate_integrations(user, ["hevy", "cronometer", "nope"], {}) == 2
    assert _workout_source(db, user) == "hevy"


def test_delete_integration_clears_imports_and_resets_workout_source(db, user):
    credentials.activate_integrations(user, ["hevy"], {})
    credentials.save_data_imports(user, {"strength_workouts": "hevy", "nutrition": "cronometer"})
    credentials.delete_integration(user, "hevy")
    assert credentials.get_data_imports(user) == {"nutrition": "cronometer"}
    assert _workout_source(db, user) == "manual"


def test_save_data_imports_upserts(db, user):
    assert credentials.save_data_imports(user, {}) == 0
    credentials.save_data_imports(user, {"sleep": "whoop"})
    credentials.save_data_imports(user, {"sleep": "oura"})
    assert credentials.get_data_imports(user)["sleep"] == "oura"
