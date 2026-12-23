"""Profile service behind /profile (features/profile/service.py)."""

import pytest

from features.profile import service


def test_get_profile_and_units(db):
    uid = db.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]
    profile = service.get_profile(uid)
    assert profile["email"] == "test@localhost"
    assert "workout_source" in profile and "clerk_user_id" not in profile
    assert service.get_profile(-1) is None
    assert service.get_units(-1) == "metric"


def test_update_profile_rejects_unknown_columns():
    with pytest.raises(ValueError):
        service.update_profile(1, {"tier": "elite"})


def test_update_profile_nothing_to_write():
    assert service.update_profile(1, {"name": None}) is False
