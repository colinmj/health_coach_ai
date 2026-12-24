"""Log workouts described as free-text or photos to Hevy.

Pipeline:
  1. parse_workout_input  — features/workout_logging/parser.py; Claude extracts structured JSON (weights in kg)
  2. match_exercises      — every exercise is matched to a Hevy exercise template (required by Hevy)
  3. build_hevy_workout   — validate and convert to Hevy's request shape
  4. create_on_hevy       — POST /v1/workouts
  5. store_hevy_workout   — store the created workout locally under its real Hevy id
                            (same rows the regular sync writes, so no duplicates later)
"""

from datetime import date, datetime, timedelta, timezone
from typing import Any

import psycopg

from integrations.hevy.client import get_hevy_client
from integrations.hevy.sync import _insert_exercises_and_sets, _upsert_workout
from integrations.hevy.templates import get_templates_by_id, match_template

# Hevy only accepts these RPE values (PostWorkoutsRequestSet.rpe enum)
_VALID_RPE = (6.0, 7.0, 7.5, 8.0, 8.5, 9.0, 9.5, 10.0)
_VALID_SET_TYPES = {"warmup", "normal", "failure", "dropset"}
_DEFAULT_DURATION = timedelta(hours=1)


class WorkoutValidationError(ValueError):
    """The parsed workout can't be sent to Hevy as-is (message is user-facing)."""


def match_exercises(conn: psycopg.Connection[dict[str, Any]], user_id: int, parsed: dict) -> None:
    """Attach matched_template_id / matched_title / match_score to each parsed exercise in place."""
    for ex in parsed.get("exercises", []):
        match = match_template(conn, user_id, ex.get("name", ""))
        ex["matched_template_id"] = match["exercise_template_id"] if match else None
        ex["matched_title"] = match["title"] if match else None
        ex["match_score"] = match["score"] if match else None


def _snap_rpe(rpe: object) -> float | None:
    """Snap to the nearest RPE Hevy accepts; values below 5.5 are dropped (Hevy has no RPE < 6)."""
    if rpe is None:
        return None
    try:
        value = float(rpe)
    except (TypeError, ValueError):
        return None
    if value < 5.5:
        return None
    # On ties (e.g. 6.5) prefer the higher value
    return min(_VALID_RPE, key=lambda v: (abs(v - value), -v))


def _workout_times(workout_date: str | None) -> tuple[str, str]:
    """Pick start/end timestamps for a date-only log.

    Past dates use 12:00–13:00 UTC so the workout lands on the same calendar day in
    (almost) every timezone. Today uses the hour ending now, so it is never in the future.
    """
    now = datetime.now(timezone.utc)
    try:
        day = date.fromisoformat(workout_date) if workout_date else now.date()
    except ValueError:
        day = now.date()

    if day >= now.date():
        end = now.replace(microsecond=0)
        start = end - _DEFAULT_DURATION
    else:
        start = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)
        end = start + _DEFAULT_DURATION
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return start.strftime(fmt), end.strftime(fmt)


def build_hevy_workout(
    conn: psycopg.Connection[dict[str, Any]], user_id: int, parsed: dict
) -> tuple[dict, list[str]]:
    """Validate a (client-edited) parsed workout and convert it to Hevy's request shape.

    Returns (workout_body, adjustments) where adjustments are user-facing notes about
    values changed to satisfy Hevy (e.g. RPE snapping). Raises WorkoutValidationError.
    """
    exercises = parsed.get("exercises") or []
    if not exercises:
        raise WorkoutValidationError("Add at least one exercise before saving.")

    unmatched = [ex.get("name") or "(unnamed)" for ex in exercises if not ex.get("matched_template_id")]
    if unmatched:
        raise WorkoutValidationError(
            "Every exercise must be matched to a Hevy exercise. Unmatched: " + ", ".join(unmatched)
        )

    template_ids = [str(ex["matched_template_id"]) for ex in exercises]
    known = get_templates_by_id(conn, user_id, template_ids)
    unknown = [tid for tid in template_ids if tid not in known]
    if unknown:
        raise WorkoutValidationError(
            "Some selected exercises are no longer in your Hevy library. Please re-select them."
        )

    adjustments: list[str] = []
    hevy_exercises: list[dict] = []
    for ex in exercises:
        tid = str(ex["matched_template_id"])
        title = known[tid]["title"]
        sets: list[dict] = []
        for s in ex.get("sets") or []:
            weight = s.get("weight_kg")
            reps = s.get("reps")
            if weight is None and reps is None:
                continue  # empty row in the editor
            rpe = _snap_rpe(s.get("rpe"))
            if s.get("rpe") is not None and rpe != s.get("rpe"):
                adjustments.append(
                    f"{title}: RPE {s.get('rpe')} saved as {rpe if rpe is not None else 'blank'} "
                    "(Hevy only supports 6, 7, 7.5 … 10)"
                )
            set_type = s.get("set_type") if s.get("set_type") in _VALID_SET_TYPES else "normal"
            sets.append({
                "type": set_type,
                "weight_kg": round(float(weight), 4) if weight is not None else None,
                "reps": int(reps) if reps is not None else None,
                "distance_meters": None,
                "duration_seconds": None,
                "custom_metric": None,
                "rpe": rpe,
            })
        if not sets:
            raise WorkoutValidationError(f"{title} has no sets with weight or reps.")
        hevy_exercises.append({
            "exercise_template_id": tid,
            "superset_id": None,
            "sets": sets,
        })

    start_time, end_time = _workout_times(parsed.get("date"))
    workout = {
        "title": (parsed.get("title") or "").strip() or "Workout",
        "start_time": start_time,
        "end_time": end_time,
        "is_private": False,
        "exercises": hevy_exercises,
    }
    return workout, adjustments


def create_on_hevy(user_id: int, workout: dict) -> dict:
    """POST the workout to Hevy. Returns Hevy's created workout (with its real id)."""
    with get_hevy_client(user_id) as client:
        return client.create_workout(workout)


def store_hevy_workout(conn: psycopg.Connection[dict[str, Any]], user_id: int, created: dict) -> int:
    """Store Hevy's copy of a created workout locally. Returns hevy_workouts.id. Caller commits.

    Reuses the regular sync's upsert, keyed on the real Hevy id, so the next sync updates
    this row instead of duplicating it.
    """
    db_id = _upsert_workout(conn, created, user_id)
    _insert_exercises_and_sets(conn, db_id, created, user_id)
    return db_id
