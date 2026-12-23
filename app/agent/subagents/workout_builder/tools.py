"""Workout Builder agent tools.

Covers: training profile lookup, program persistence, Hevy routine sync,
and block management (Advanced/Elite users only).
"""

import json
from datetime import date

from langchain_core.tools import tool

from agent.subagents.workout_builder import service
from db.connection import get_connection
from db.context import get_request_user_id

_VALID_GOAL_TYPES = {"cut", "bulk", "recomp", "strength", "athletic"}
_VALID_PROGRAM_TYPES = {"hevy", "manual"}


# ---------------------------------------------------------------------------
# Program tools
# ---------------------------------------------------------------------------


@tool
def get_training_profile() -> str:
    """Return the user's training profile for workout program generation.

    Includes: training IQ level, hevy_connected bool, active goals, last 12 weeks
    of Hevy workout history (exercise names, set/rep ranges, estimated 1RMs),
    30-day recovery trend, latest body measurement, known injuries, and health conditions.

    Returns a JSON object with keys: training_iq, hevy_connected, goals,
    hevy_summary, recovery_summary, body_summary, injuries, health_conditions."""
    user_id = get_request_user_id()

    with get_connection() as conn:
        user_row = conn.execute(
            "SELECT training_iq, injuries, health_conditions, workout_source FROM users WHERE id = %s",
            (user_id,),
        ).fetchone()

        goal_rows = conn.execute(
            "SELECT goal_text, domains, target_date FROM goals WHERE user_id = %s AND status = 'active' LIMIT 5",
            (user_id,),
        ).fetchall()

        hevy_rows = conn.execute(
            """
            SELECT
                e.exercise_template_id,
                e.title AS exercise_title,
                COUNT(DISTINCT w.id) AS session_count,
                ROUND(MAX(s.estimated_1rm)::numeric, 1) AS max_1rm_kg,
                ROUND(AVG(s.reps)::numeric, 1) AS avg_reps,
                ROUND(AVG(s.weight_kg)::numeric, 1) AS avg_weight_kg
            FROM hevy_workouts w
            JOIN hevy_exercises e ON e.workout_id = w.id
            JOIN hevy_sets s ON s.exercise_id = e.id
            WHERE w.user_id = %s
              AND w.start_time >= NOW() - INTERVAL '12 weeks'
              AND (s.set_type IS NULL OR s.set_type NOT IN ('warmup', 'dropset'))
            GROUP BY e.exercise_template_id, e.title
            ORDER BY session_count DESC
            LIMIT 30
            """,
            (user_id,),
        ).fetchall()

        recovery_row = conn.execute(
            """
            SELECT
                ROUND(AVG(recovery_score)::numeric, 1) AS avg_recovery,
                ROUND(AVG(hrv_rmssd_milli)::numeric, 1) AS avg_hrv,
                MIN(recovery_score) AS min_recovery,
                MAX(recovery_score) AS max_recovery
            FROM recovery
            WHERE user_id = %s AND date >= CURRENT_DATE - INTERVAL '30 days'
            """,
            (user_id,),
        ).fetchone()

        body_row = conn.execute(
            """
            SELECT weight_kg, fat_ratio, muscle_mass_kg
            FROM body_measurements
            WHERE user_id = %s
            ORDER BY measured_at DESC LIMIT 1
            """,
            (user_id,),
        ).fetchone()

    result = {
        "training_iq": user_row["training_iq"] if user_row else None,
        "injuries": user_row["injuries"] if user_row else None,
        "health_conditions": user_row["health_conditions"] if user_row else None,
        "hevy_connected": (user_row["workout_source"] if user_row else None) == "hevy",
        "goals": [dict(r) for r in goal_rows],
        "hevy_summary": [dict(r) for r in hevy_rows],
        "recovery_summary": dict(recovery_row) if recovery_row and recovery_row["avg_recovery"] else None,
        "body_summary": dict(body_row) if body_row and body_row["weight_kg"] else None,
    }
    return json.dumps(result, default=str)


@tool
def save_training_program(
    name: str,
    goal_type: str,
    blocks_json: str,
    program_type: str = "manual",
) -> str:
    """Save a generated training program to the database.

    name: short descriptive program name (e.g. 'Upper/Lower Strength Block').
    goal_type: one of cut / bulk / recomp / strength / athletic.
    blocks_json: JSON array string — the full program structure.

    Block schema (each item in the array):
    {
      "name": "Block A — Hypertrophy",
      "duration_weeks": 4,
      "days_per_week": 4,
      "sessions": [
        {
          "day_label": "Day 1 — Upper Push",
          "exercises": [
            {
              "exercise_template_id": "...",
              "exercise_title": "Bench Press (Barbell)",
              "sets": 4,
              "reps": "6-8",
              "rest_seconds": 120,
              "notes": "RPE 8"
            }
          ]
        }
      ]
    }

    program_type: "hevy" if the user has Hevy connected; "manual" otherwise.
      Only "hevy" programs can later be synced to Hevy.

    Deactivates any currently active program before saving the new one as active.
    Returns JSON with the new program id and metadata."""
    user_id = get_request_user_id()

    try:
        blocks = json.loads(blocks_json)
    except json.JSONDecodeError as e:
        return json.dumps({"error": f"Invalid blocks_json: {e}"})

    if goal_type not in _VALID_GOAL_TYPES:
        return json.dumps({"error": f"goal_type must be one of {sorted(_VALID_GOAL_TYPES)}"})

    if program_type not in _VALID_PROGRAM_TYPES:
        program_type = "manual"

    with get_connection() as conn:
        iq_row = conn.execute(
            "SELECT training_iq, workout_source FROM users WHERE id = %s", (user_id,)
        ).fetchone()
        iq = iq_row["training_iq"] if iq_row else None

        if not (iq_row and iq_row["workout_source"] == "hevy"):
            program_type = "manual"

        conn.execute(
            "UPDATE training_programs SET is_active = FALSE WHERE user_id = %s AND is_active = TRUE",
            (user_id,),
        )

        row = conn.execute(
            """
            INSERT INTO training_programs
                (user_id, name, type, goal_type, training_iq_at_generation, blocks, is_active)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, TRUE)
            RETURNING id::text, version, created_at
            """,
            (user_id, name, program_type, goal_type, iq, json.dumps(blocks)),
        ).fetchone()

    return json.dumps({
        "program_id": row["id"],
        "version": row["version"],
        "name": name,
        "type": program_type,
        "goal_type": goal_type,
        "training_iq_at_generation": iq,
        "created_at": row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else row["created_at"],
        "message": "Program saved and set as active.",
    })


@tool
def get_training_programs(include_inactive: bool = False) -> str:
    """Return the user's saved training programs.

    include_inactive: if False (default), returns only the active program.
    Returns a JSON list with fields: id, name, type, goal_type,
    training_iq_at_generation, is_active, hevy_synced_at, created_at,
    block_count, total_weeks."""
    user_id = get_request_user_id()
    return json.dumps(service.list_programs_for_agent(user_id, include_inactive), default=str)


@tool
def sync_program_to_hevy(program_id: str = "") -> str:
    """Push the user's training program to Hevy as a set of named routines.

    Creates a routine folder named after the program, then creates one routine
    per session in each block. Skips sessions whose title already exists in Hevy.

    program_id: optional UUID string. If blank, uses the currently active program.

    Only works for programs with type='hevy'. Call this only after explicit user
    confirmation that they want to sync to Hevy.

    Returns a JSON summary: routines_created, routines_skipped, folder_id, hevy_synced_at."""
    user_id = get_request_user_id()

    pid = program_id.strip() or service.get_active_program_id(user_id)
    if not pid:
        return json.dumps({"error": "No active program found. Save a program first."})

    try:
        result = service.sync_program_to_hevy(user_id, pid)
        return json.dumps(result)
    except (ValueError, RuntimeError) as e:
        return json.dumps({"error": str(e)})


# ---------------------------------------------------------------------------
# Block management tools (Advanced / Elite only)
# ---------------------------------------------------------------------------


@tool
def create_training_block(
    name: str,
    goal: str,
    start_date: str,
    end_date: str = "",
    notes: str = "",
) -> str:
    """Create a named training block for Advanced or Elite users.

    Only offer this tool to users with training_iq of 'advanced' or 'elite'.

    name: short descriptive name, e.g. 'Hypertrophy Phase 1'.
    goal: open text description of the block goal, e.g. 'Build upper body hypertrophy base'.
    start_date: YYYY-MM-DD.
    end_date: YYYY-MM-DD. If omitted, the block is open/ongoing.
    notes: optional free text.

    Automatically closes any currently open block (sets its end_date to start_date - 1 day)
    before creating the new one.

    Returns JSON with the new block id and metadata."""
    user_id = get_request_user_id()

    try:
        start = date.fromisoformat(start_date.strip())
    except ValueError:
        return json.dumps({"error": f"Invalid start_date: {start_date!r}. Use YYYY-MM-DD."})

    end: date | None = None
    if end_date.strip():
        try:
            end = date.fromisoformat(end_date.strip())
        except ValueError:
            return json.dumps({"error": f"Invalid end_date: {end_date!r}. Use YYYY-MM-DD."})

    result = service.create_training_block(user_id, name, goal, start, end, notes.strip() or None)

    return json.dumps({
        "block_id": result["id"],
        "name": result["name"],
        "goal": result["goal"],
        "start_date": result["start_date"].isoformat() if hasattr(result["start_date"], "isoformat") else result["start_date"],
        "end_date": result["end_date"].isoformat() if result["end_date"] and hasattr(result["end_date"], "isoformat") else result["end_date"],
        "is_active": result["is_active"],
        "created_at": result["created_at"].isoformat() if hasattr(result["created_at"], "isoformat") else result["created_at"],
    })


@tool
def get_training_blocks() -> str:
    """Return all training blocks for the user, ordered newest first.

    Only relevant for users with training_iq of 'advanced' or 'elite'.

    Returns a JSON list with fields: id, name, goal, start_date, end_date,
    notes, is_active, created_at."""
    user_id = get_request_user_id()
    return json.dumps(service.list_blocks(user_id), default=str)


@tool
def get_block_performance(block_id: int) -> str:
    """Return training performance data for a specific training block.

    Queries all workout data that falls within the block's date range.

    Only relevant for users with training_iq of 'advanced' or 'elite'.

    block_id: integer block id from get_training_blocks().

    Returns JSON with: block metadata, workout_count, pr_count, total_sets,
    performance_tag_distribution, top_exercises (by PR count and volume),
    and weekly_volume_trend."""
    user_id = get_request_user_id()
    result = service.get_block_with_performance(user_id, block_id)
    if result is None:
        return json.dumps({"error": f"Block {block_id} not found."})
    return json.dumps(result, default=str)
