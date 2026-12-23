"""Tests for analytics/strength.py (manually logged workouts)."""

from unittest.mock import patch

import analytics.strength as strength


def _add_workout(db, user_id, title, start):
    workout_id = db.execute(
        "INSERT INTO manual_workouts (user_id, title, start_time) VALUES (%s, %s, %s) RETURNING id",
        (user_id, title, start),
    ).fetchone()["id"]
    exercise_id = db.execute(
        "INSERT INTO manual_exercises (workout_id, title, exercise_index) VALUES (%s, 'Row', 0) RETURNING id",
        (workout_id,),
    ).fetchone()["id"]
    db.execute(
        "INSERT INTO manual_sets (exercise_id, set_index, set_type, weight_kg, reps) VALUES (%s, 0, 'normal', 60, 8)",
        (exercise_id,),
    )


def test_recent_workouts_applies_filters_and_user_before_limit(db):
    user_id = db._test_ids["user_id"]
    other_id = db.execute(
        "INSERT INTO users (email, name) VALUES ('other@localhost', 'Other') RETURNING id"
    ).fetchone()["id"]
    _add_workout(db, user_id, "Older", "2024-01-10T10:00:00")
    _add_workout(db, user_id, "Newer", "2024-02-01T10:00:00")
    _add_workout(db, other_id, "Someone else", "2024-03-01T10:00:00")

    with patch.object(strength, "get_connection") as conn:
        conn.return_value.__enter__.return_value = db
        by_date = strength.get_recent_workouts(user_id, 1, since="2024-01-10", until="2024-01-10")
        newest = strength.get_recent_workouts(user_id, 1)

    assert [r["workout_title"] for r in by_date] == ["Older"]
    assert [r["workout_title"] for r in newest] == ["Newer"]
