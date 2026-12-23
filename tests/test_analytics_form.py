"""Tests for analytics/form_analysis.py (form ratings vs Hevy strength).

Seeds its own data on top of the shared `db` fixture (rolled back after each test).

Timeline for user A, relative to D = 2024-03-01:
  Squat (Barbell) sessions (best working-set 1RM):
    D+5   110  (sets: 100 normal, 110 with NULL set_type, 120 warmup → warmup excluded)
    D+20  130
    D+40  140
  Squat (Dumbbell) D+20  500   → different equipment, must be ignored
  Bench Press (Barbell) D+3 90 (NULL set_type);  Bench Press (Dumbbell) D+5 200 → ignored
  Form sessions:
    barbell_squat  good        D     recovery 80   window (D, D+30]    → 110, 130
    barbell_squat  good        D+15  recovery 60   window (D+15, D+45] → 130, 140
    barbell_squat  needs_work  D+30  recovery 40   window (D+30, D+60] → 140
    bench_press    good        D     recovery 70   window (D, D+30]    → 90
User B has a 9999 squat on D+5 that must never appear for user A.
"""

from datetime import date, timedelta

import pytest

from analytics.form_analysis import FORM_SLUG_HEVY_TITLES, get_form_progression, get_form_vs_strength
from features.form_analysis.analysis import SUPPORTED_EXERCISES

D = date(2024, 3, 1)


def _day(offset: int) -> str:
    return (D + timedelta(days=offset)).isoformat()


def _add_session(conn, user_id: int, offset: int, title: str, sets: list[tuple[float, str | None]]) -> None:
    w = conn.execute(
        "INSERT INTO hevy_workouts (user_id, hevy_id, title, start_time, end_time) "
        "VALUES (%s, %s, 'w', %s, %s) RETURNING id",
        (user_id, f"form-{user_id}-{offset}-{title}", f"{_day(offset)}T12:00:00Z", f"{_day(offset)}T13:00:00Z"),
    ).fetchone()["id"]
    e = conn.execute(
        "INSERT INTO hevy_exercises (workout_id, title, exercise_index) VALUES (%s, %s, 0) RETURNING id",
        (w, title),
    ).fetchone()["id"]
    for i, (e1rm, set_type) in enumerate(sets):
        conn.execute(
            "INSERT INTO hevy_sets (exercise_id, set_index, set_type, weight_kg, reps, estimated_1rm) "
            "VALUES (%s, %s, %s, %s, 1, %s)",
            (e, i, set_type, e1rm, e1rm),
        )


def _add_form(conn, user_id: int, exercise: str, offset: int, rating: str, recovery: float) -> None:
    conn.execute(
        "INSERT INTO form_analyses (user_id, exercise_name, video_date, frame_count, overall_rating, "
        "findings, cues, recovery_score_day_of) VALUES (%s, %s, %s, 10, %s, '[]', '[]', %s)",
        (user_id, exercise, _day(offset), rating, recovery),
    )


@pytest.fixture
def users(db):
    a = db.execute("INSERT INTO users (email) VALUES ('form-a@localhost') RETURNING id").fetchone()["id"]
    b = db.execute("INSERT INTO users (email) VALUES ('form-b@localhost') RETURNING id").fetchone()["id"]

    _add_session(db, a, 5, "Squat (Barbell)", [(100, "normal"), (110, None), (120, "warmup")])
    _add_session(db, a, 20, "Squat (Barbell)", [(130, "normal")])
    _add_session(db, a, 40, "Squat (Barbell)", [(140, "normal")])
    _add_session(db, a, 20, "Squat (Dumbbell)", [(500, "normal")])
    _add_session(db, a, 3, "Bench Press (Barbell)", [(90, None)])
    _add_session(db, a, 5, "Bench Press (Dumbbell)", [(200, "normal")])
    _add_form(db, a, "barbell_squat", 0, "good", 80)
    _add_form(db, a, "barbell_squat", 15, "good", 60)
    _add_form(db, a, "barbell_squat", 30, "needs_work", 40)
    _add_form(db, a, "bench_press", 0, "good", 70)

    _add_session(db, b, 5, "Squat (Barbell)", [(9999, "normal")])
    _add_form(db, b, "barbell_squat", 0, "good", 99)
    return a, b


def test_every_supported_exercise_has_a_hevy_mapping():
    assert SUPPORTED_EXERCISES <= FORM_SLUG_HEVY_TITLES.keys()


def test_form_vs_strength_groups_by_rating(users):
    a, _ = users
    rows = {r["overall_rating"]: r for r in get_form_vs_strength(a, "barbell_squat")}

    assert rows["good"] == {
        "overall_rating": "good",
        "session_count": 2,
        "avg_followup_1rm_kg": 127.5,       # mean of (110+130)/2 and (130+140)/2
        "avg_peak_followup_1rm_kg": 135.0,  # mean of 130 and 140
        "avg_recovery_score": 70.0,         # mean of 80 and 60, not weighted by follow-ups
        "total_followup_sessions": 3,       # D+5, D+20, D+40; D+20 counted once
    }
    assert rows["needs_work"] == {
        "overall_rating": "needs_work",
        "session_count": 1,
        "avg_followup_1rm_kg": 140.0,
        "avg_peak_followup_1rm_kg": 140.0,
        "avg_recovery_score": 40.0,
        "total_followup_sessions": 1,
    }


def test_form_vs_strength_uses_barbell_sets_only(users):
    a, _ = users
    [row] = get_form_vs_strength(a, "bench_press")
    assert row["avg_peak_followup_1rm_kg"] == 90.0  # dumbbell 200 ignored; NULL set_type kept


def test_form_vs_strength_without_form_sessions(users):
    a, _ = users
    assert get_form_vs_strength(a, "deadlift") == []


def test_form_vs_strength_without_followups(db, users):
    a, _ = users
    _add_form(db, a, "deadlift", 0, "safety_concern", 50)  # no deadlift sets at all
    assert get_form_vs_strength(a, "deadlift") == [{
        "overall_rating": "safety_concern",
        "session_count": 1,
        "avg_followup_1rm_kg": None,
        "avg_peak_followup_1rm_kg": None,
        "avg_recovery_score": 50.0,
        "total_followup_sessions": 0,
    }]


def test_form_progression_attaches_nearest_strength(users):
    a, _ = users
    rows = get_form_progression(a, "barbell_squat")
    assert [(r["video_date"], r["nearest_strength_date"], r["session_best_1rm_kg"], r["strength_session_day_offset"])
            for r in rows] == [
        (_day(0), _day(5), 110.0, 5),
        (_day(15), _day(20), 130.0, 5),    # D+20 is 5 days away vs D+5 at 10
        (_day(30), _day(40), 140.0, 10),   # D+20 and D+40 tie at 10 → later date wins
    ]


def test_no_cross_user_leakage(users):
    a, b = users
    for row in get_form_vs_strength(a, "barbell_squat"):
        assert row["avg_peak_followup_1rm_kg"] != 9999
    [row_b] = get_form_vs_strength(b, "barbell_squat")
    assert row_b["avg_peak_followup_1rm_kg"] == 9999.0
