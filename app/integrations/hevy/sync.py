"""Sync Hevy workouts into PostgreSQL.

Run:
    python -m sync.hevy

Each run is idempotent: existing workouts are updated, new ones are inserted.
Workouts are processed oldest-first so that previous-session comparisons are
accurate at insert time.
"""

import os
from typing import Any

import psycopg
from dotenv import load_dotenv

from integrations.hevy.client import get_hevy_client
from db.connection import get_connection, init_db
from db.context import get_request_user_id, set_current_user_id, get_cli_user_id
from integrations.credentials import get_last_synced_at, update_last_synced_at

load_dotenv()


# ---------------------------------------------------------------------------
# 1RM & performance tagging
# ---------------------------------------------------------------------------

def epley_1rm(weight_kg: float, reps: int) -> float | None:
    """Epley formula: weight × (1 + reps/30). Returns None for invalid input."""
    if not weight_kg or not reps:
        return None
    if reps == 1:
        return round(weight_kg, 2)
    return round(weight_kg * (1 + reps / 30), 2)


def _prev_session_best_1rm(
    conn: psycopg.Connection[dict[str, Any]],
    template_id: str,
    before_start_time: str,
    user_id: int,
) -> float | None:
    """Best estimated 1RM for an exercise in the most recent session before this one."""
    row = conn.execute(
        """
        SELECT MAX(s.estimated_1rm) AS best
        FROM hevy_sets s
        JOIN hevy_exercises e ON s.exercise_id = e.id
        JOIN hevy_workouts w  ON e.workout_id  = w.id
        WHERE e.exercise_template_id = %s
          AND w.start_time < %s
          AND w.user_id = %s
        """,
        (template_id, before_start_time, user_id),
    ).fetchone()
    return row["best"] if row and row["best"] is not None else None


def _all_time_best_1rm(
    conn: psycopg.Connection[dict[str, Any]],
    template_id: str,
    exclude_hevy_id: str,
    user_id: int,
) -> float | None:
    """All-time best estimated 1RM excluding the current workout."""
    row = conn.execute(
        """
        SELECT MAX(s.estimated_1rm) AS best
        FROM hevy_sets s
        JOIN hevy_exercises e ON s.exercise_id = e.id
        JOIN hevy_workouts w  ON e.workout_id  = w.id
        WHERE e.exercise_template_id = %s
          AND w.hevy_id != %s
          AND w.user_id = %s
        """,
        (template_id, exclude_hevy_id, user_id),
    ).fetchone()
    return row["best"] if row and row["best"] is not None else None


def tag_performance(
    current_1rm: float | None,
    prev_best: float | None,
    all_time_best: float | None,
) -> str:
    if current_1rm is None:
        return "Neutral"
    # No prior history → first time performing this exercise
    if all_time_best is None:
        return "Baseline"  # First time ever logging this exercise
    if current_1rm > all_time_best:
        return "PR"
    if prev_best is None:
        return "Neutral"
    ratio = current_1rm / prev_best
    if ratio > 1.025:
        return "Better"
    if ratio < 0.975:
        return "Worse"
    return "Neutral"


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def _upsert_workout(conn: psycopg.Connection[dict[str, Any]], workout: dict, user_id: int) -> int:
    hevy_id = workout["id"]
    result = conn.execute(
        """
        INSERT INTO hevy_workouts (user_id, hevy_id, title, start_time, end_time)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (user_id, hevy_id) DO UPDATE
            SET title      = EXCLUDED.title,
                start_time = EXCLUDED.start_time,
                end_time   = EXCLUDED.end_time
        RETURNING id
        """,
        (user_id, hevy_id, workout.get("title"), workout.get("start_time"), workout.get("end_time")),
    ).fetchone()
    assert result is not None
    return result["id"]


def _insert_exercises_and_sets(
    conn: psycopg.Connection[dict[str, Any]],
    workout_db_id: int,
    workout: dict,
    user_id: int,
) -> None:
    hevy_id = workout["id"]
    start_time = workout.get("start_time", "")

    # Wipe and re-insert so sets are always fresh (handles edited workouts)
    conn.execute("DELETE FROM hevy_exercises WHERE workout_id = %s", (workout_db_id,))

    for ex in workout.get("exercises", []):
        template_id = ex.get("exercise_template_id")

        exercise_row = conn.execute(
            """
            INSERT INTO hevy_exercises (workout_id, exercise_template_id, title, notes, exercise_index)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (workout_db_id, template_id, ex.get("title"), ex.get("notes"), ex.get("index")),
        ).fetchone()
        assert exercise_row is not None
        exercise_db_id = exercise_row["id"]

        # Baselines for tagging (only workouts already committed to DB)
        prev_best = _prev_session_best_1rm(conn, template_id, start_time, user_id)
        all_time_best = _all_time_best_1rm(conn, template_id, hevy_id, user_id)

        for s in ex.get("sets", []):
            e1rm = epley_1rm(s.get("weight_kg"), s.get("reps"))
            perf = tag_performance(e1rm, prev_best, all_time_best)

            conn.execute(
                """
                INSERT INTO hevy_sets
                    (exercise_id, set_index, set_type, weight_kg, reps,
                     duration_seconds, distance_meters, rpe, estimated_1rm, performance_tag)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    exercise_db_id,
                    s.get("index"),
                    # Hevy's API names this field "type" (warmup | normal | failure | dropset)
                    s.get("type") or s.get("set_type"),
                    s.get("weight_kg"),
                    s.get("reps"),
                    s.get("duration_seconds"),
                    s.get("distance_meters"),
                    s.get("rpe"),
                    e1rm,
                    perf,
                ),
            )


# ---------------------------------------------------------------------------
# Single-workout helper (used by webhook handler)
# ---------------------------------------------------------------------------

def upsert_single_workout(user_id: int, workout: dict) -> None:
    """Upsert one workout and its exercises/sets in a single transaction."""
    with get_connection() as conn:
        db_id = _upsert_workout(conn, workout, user_id)
        _insert_exercises_and_sets(conn, db_id, workout, user_id)
        conn.commit()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def sync_workouts() -> None:
    init_db()
    user_id = get_request_user_id()

    # Hevy has no API-level date filter, so we stop paginating early once we
    # hit workouts older than the last sync (API returns newest-first).
    last = get_last_synced_at(user_id, "hevy")
    since = last.isoformat() if last else None
    if since:
        print(f"Incremental sync from {since}")

    print("Fetching workouts from Hevy…")
    all_workouts: list[dict] = []
    with get_hevy_client(user_id) as client:
        for workout in client.iter_workouts():
            start_time = workout.get("start_time") or ""
            if since and start_time < since:
                break  # API is newest-first; everything after this is older
            all_workouts.append(workout)

    # Reverse so older workouts are processed first (required for correct
    # performance tagging — each set compares against prior sessions).
    all_workouts.sort(key=lambda w: w.get("start_time") or "")
    print(f"Processing {len(all_workouts)} workouts (oldest-first)…")

    with get_connection() as conn:
        for workout in all_workouts:
            db_id = _upsert_workout(conn, workout, user_id)
            _insert_exercises_and_sets(conn, db_id, workout, user_id)
            conn.commit()
            print(f"  ✓ {workout.get('title', 'Untitled')}  [{workout['id']}]")

    update_last_synced_at(user_id, "hevy")
    print("Sync complete.")


# Hevy API omits _cm suffix on these seven lower-body circumference fields.
_NO_CM_FIELDS = frozenset({
    "abdomen", "waist", "hips",
    "left_thigh", "right_thigh", "left_calf", "right_calf",
})


def _normalise_measurement(m: dict) -> dict:
    """Rename no-suffix circumference fields to *_cm for schema consistency."""
    out = dict(m)
    for field in _NO_CM_FIELDS:
        if field in out:
            out[f"{field}_cm"] = out.pop(field)
    return out


def sync_body_measurements() -> None:
    user_id = get_request_user_id()

    with get_hevy_client(user_id) as client:
        raw = list(client.iter_body_measurements())

    measurements = [_normalise_measurement(m) for m in raw]
    fetched_dates = [m["date"] for m in measurements]

    with get_connection() as conn:
        for m in measurements:
            conn.execute(
                """
                INSERT INTO hevy_body_measurements
                    (user_id, date, weight_kg, lean_mass_kg, fat_percent,
                     neck_cm, shoulder_cm, chest_cm,
                     left_bicep_cm, right_bicep_cm, left_forearm_cm, right_forearm_cm,
                     abdomen_cm, waist_cm, hips_cm,
                     left_thigh_cm, right_thigh_cm, left_calf_cm, right_calf_cm,
                     picture_url)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, date) DO UPDATE SET
                    weight_kg        = EXCLUDED.weight_kg,
                    lean_mass_kg     = EXCLUDED.lean_mass_kg,
                    fat_percent      = EXCLUDED.fat_percent,
                    neck_cm          = EXCLUDED.neck_cm,
                    shoulder_cm      = EXCLUDED.shoulder_cm,
                    chest_cm         = EXCLUDED.chest_cm,
                    left_bicep_cm    = EXCLUDED.left_bicep_cm,
                    right_bicep_cm   = EXCLUDED.right_bicep_cm,
                    left_forearm_cm  = EXCLUDED.left_forearm_cm,
                    right_forearm_cm = EXCLUDED.right_forearm_cm,
                    abdomen_cm       = EXCLUDED.abdomen_cm,
                    waist_cm         = EXCLUDED.waist_cm,
                    hips_cm          = EXCLUDED.hips_cm,
                    left_thigh_cm    = EXCLUDED.left_thigh_cm,
                    right_thigh_cm   = EXCLUDED.right_thigh_cm,
                    left_calf_cm     = EXCLUDED.left_calf_cm,
                    right_calf_cm    = EXCLUDED.right_calf_cm,
                    picture_url      = EXCLUDED.picture_url,
                    synced_at        = NOW()
                """,
                (
                    user_id, m["date"],
                    m.get("weight_kg"), m.get("lean_mass_kg"), m.get("fat_percent"),
                    m.get("neck_cm"), m.get("shoulder_cm"), m.get("chest_cm"),
                    m.get("left_bicep_cm"), m.get("right_bicep_cm"),
                    m.get("left_forearm_cm"), m.get("right_forearm_cm"),
                    m.get("abdomen_cm"), m.get("waist_cm"), m.get("hips_cm"),
                    m.get("left_thigh_cm"), m.get("right_thigh_cm"),
                    m.get("left_calf_cm"), m.get("right_calf_cm"),
                    m.get("picture_url"),
                ),
            )
        # Only delete stale dates when we got ≥1 record back; guards against
        # wiping the table on a transient empty response.
        if fetched_dates:
            conn.execute(
                "DELETE FROM hevy_body_measurements WHERE user_id = %s AND date != ALL(%s)",
                (user_id, fetched_dates),
            )
        conn.commit()


if __name__ == "__main__":
    set_current_user_id(get_cli_user_id())
    sync_workouts()
