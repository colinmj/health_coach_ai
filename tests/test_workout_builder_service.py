"""Workout Builder service (agent/subagents/workout_builder/service.py), shared by tools and API."""

import json
from datetime import date

import pytest

from agent.subagents.workout_builder import service


@pytest.fixture
def user(db, monkeypatch):
    monkeypatch.setattr(db, "commit", lambda: None)  # keep the test transaction rollback-only
    return db.execute("SELECT id FROM users LIMIT 1").fetchone()["id"]


@pytest.fixture
def other(db):
    return db.execute(
        "INSERT INTO users (email, name) VALUES ('other@localhost', 'Other') RETURNING id"
    ).fetchone()["id"]


def _program(db, user, active=True, blocks=None):
    blocks = blocks or [{"name": "B1", "duration_weeks": 4, "sessions": []}]
    return db.execute(
        "INSERT INTO training_programs (user_id, name, type, goal_type, training_iq_at_generation, is_active, blocks) "
        "VALUES (%s, 'P', 'hevy', 'strength', 'novice', %s, %s) RETURNING id::text",
        (user, active, json.dumps(blocks)),
    ).fetchone()["id"]


def test_parse_reps():
    assert service.parse_reps(5) == 5
    assert service.parse_reps("6-8") == 7
    assert service.parse_reps("10") == 10
    assert service.parse_reps("AMRAP") == 8


def test_program_shapes_differ_by_caller(db, user):
    pid = _program(db, user)
    _program(db, user, active=False)
    api_rows = service.list_programs(user)
    assert len(api_rows) == 2 and "version" in api_rows[0] and "total_weeks" not in api_rows[0]
    agent_rows = service.list_programs_for_agent(user)
    assert [r["id"] for r in agent_rows] == [pid] and agent_rows[0]["total_weeks"] == 4
    assert len(service.list_programs_for_agent(user, include_inactive=True)) == 2
    assert service.get_active_program_id(user) == pid


def test_program_get_delete_are_tenant_scoped(db, user, other):
    pid = _program(db, user)
    assert service.get_program(other, pid) is None
    assert service.delete_program(other, pid) is False
    assert service.get_program(user, pid)["blocks"][0]["name"] == "B1"
    assert service.delete_program(user, pid) is True
    assert service.get_program(user, pid) is None


def test_create_block_closes_open_block(db, user):
    first = service.create_training_block(user, "A", "base", date(2024, 1, 1), None, None)
    second = service.create_training_block(user, "B", "peak", date(2024, 2, 1), None, "n")
    assert second["is_active"] is True
    blocks = {b["id"]: b for b in service.list_blocks(user)}
    assert blocks[first["id"]]["end_date"] == "2024-01-31"
    assert blocks[first["id"]]["is_active"] is False


def test_update_block(db, user, other):
    block = service.create_training_block(user, "A", "base", date(2024, 1, 1), None, None)
    assert service.update_block(other, block["id"], {"name": "x"}) is None
    updated = service.update_block(user, block["id"], {"name": "A2", "end_date": "2024-01-20"})
    assert updated["name"] == "A2" and updated["is_active"] is False
    with pytest.raises(ValueError):
        service.update_block(user, block["id"], {})
    with pytest.raises(ValueError):
        service.update_block(user, block["id"], {"user_id": other})


def test_block_performance_uses_block_date_range(db, user, other):
    block = service.create_training_block(user, "Jan", "base", date(2024, 1, 1), date(2024, 1, 12), None)
    perf = service.get_block_with_performance(user, block["id"])
    assert perf["block"]["id"] == block["id"]
    assert perf["workout_count"] == 1  # seed has workouts on Jan 10 and Jan 17
    assert service.get_block_with_performance(other, block["id"]) is None


def test_known_template_ids_are_scoped_to_the_user(db, user, other):
    # Seed: the test user has logged bench-001 and squat-001.
    ids = ["bench-001", "squat-001", "custom-xyz"]
    assert service._known_template_ids(user, ids) == {"bench-001", "squat-001"}
    assert service._known_template_ids(other, ids) == set()  # someone else's history doesn't count

    db.execute(
        "INSERT INTO hevy_exercise_templates (user_id, template_id, title) VALUES (%s, 'custom-xyz', 'My Lift')",
        (other,),
    )
    assert service._known_template_ids(other, ids) == {"custom-xyz"}  # their own library does
    assert "custom-xyz" not in service._known_template_ids(user, ids)
