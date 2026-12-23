import json

from langchain_core.tools import tool

from integrations.hevy.client import HevyClient
from db.connection import get_connection
from db.context import get_request_user_id
from integrations.utils import get_integration_tokens
from agent.subagents.workout_builder.tools import _build_hevy_exercise


@tool
def get_hevy_routines() -> str:
    """Return the user's current Hevy routines so you can reason about their existing plan.
    Use this before creating a new routine to avoid duplicates, or when the user asks what
    routines they have set up. Returns a JSON list of routines with their title, notes, and
    exercises (name, sets, reps, rest)."""
    user_id = get_request_user_id()
    api_key, _ = get_integration_tokens(user_id, "hevy")
    with HevyClient(api_key) as client:
        routines = client.get_routines()

    simplified = []
    for r in routines:
        exercises = []
        for ex in r.get("exercises", []):
            sets = ex.get("sets", [])
            exercises.append({
                "title": ex.get("title") or ex.get("exercise_template_id"),
                "sets": len(sets),
                "reps": sets[0].get("reps") if sets else None,
                "rest_seconds": ex.get("rest_seconds"),
            })
        simplified.append({
            "id": r.get("id"),
            "title": r.get("title"),
            "notes": r.get("notes") or "",
            "exercise_count": len(exercises),
            "exercises": exercises,
        })

    return json.dumps(simplified)


@tool
def create_hevy_routine(
    title: str,
    exercises_json: str,
    notes: str = "",
) -> str:
    """Create a routine in Hevy from a list of exercises. Use this when the user asks to build,
    save, or set up a routine or workout plan in Hevy. Always call get_exercise_list first to
    get valid exercise_template_id values — never invent IDs.

    title: routine name, e.g. "Push Day" or "Leg Day — Thursday"
    exercises_json: JSON array of exercise objects, each with:
        exercise_template_id (string, required)
        sets (int, default 3)
        reps (int or range string like "6-8", default 8)
        rest_seconds (int, default 90)
        notes (string, optional)
    notes: optional routine-level notes

    Returns JSON with routine_title and created status, or an error message.
    """
    user_id = get_request_user_id()

    try:
        exercises = json.loads(exercises_json)
        if not isinstance(exercises, list) or not exercises:
            return json.dumps({"error": "exercises_json must be a non-empty JSON array"})
    except json.JSONDecodeError as e:
        return json.dumps({"error": f"Invalid exercises_json: {e}"})

    # Validate that every exercise_template_id exists in this user's history.
    template_ids = [ex.get("exercise_template_id", "") for ex in exercises]
    unknown_ids: list[str] = []
    if template_ids:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT exercise_template_id
                FROM hevy_exercises he
                JOIN hevy_workouts hw ON hw.id = he.workout_id
                WHERE hw.user_id = %s AND he.exercise_template_id = ANY(%s)
                """,
                (user_id, template_ids),
            ).fetchall()
        found = {r["exercise_template_id"] for r in rows}
        unknown_ids = [tid for tid in template_ids if tid not in found]

    if unknown_ids:
        return json.dumps({
            "error": "Unknown exercise_template_id(s) — not found in your Hevy history. "
                     "Call get_exercise_list to get valid IDs.",
            "unknown_ids": unknown_ids,
        })

    hevy_exercises = [_build_hevy_exercise(ex) for ex in exercises]

    api_key, _ = get_integration_tokens(user_id, "hevy")
    with HevyClient(api_key) as client:
        result = client.create_routine(title, notes=notes, exercises=hevy_exercises)

    routine_id = None
    if isinstance(result, dict):
        routine_id = result.get("id")
    elif isinstance(result, list) and result:
        routine_id = result[0].get("id")

    return json.dumps({"routine_title": title, "created": True, "routine_id": routine_id})
