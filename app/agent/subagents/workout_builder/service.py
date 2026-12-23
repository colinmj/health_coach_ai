"""Workout Builder service: training programs, training blocks, and Hevy routine sync.

Shared by the workout-builder agent tools and the /workout-builder API. Every
function takes user_id explicitly; nothing here reads the request ContextVar.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone

from integrations.hevy.client import get_hevy_client
from db.connection import get_connection

# ---------------------------------------------------------------------------
# Hevy routine helpers
# ---------------------------------------------------------------------------

def parse_reps(reps_value) -> int:
    """Parse reps as int, range string ('6-8'), or plain string. Returns midpoint for ranges."""
    if isinstance(reps_value, int):
        return reps_value
    s = str(reps_value).strip()
    m = re.match(r"^(\d+)\s*[-–]\s*(\d+)$", s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return (lo + hi) // 2
    try:
        return int(s)
    except ValueError:
        return 8


def build_hevy_exercise(ex: dict) -> dict:
    """Convert a program exercise dict to a Hevy routine exercise object."""
    set_count = int(ex.get("sets", 3))
    reps = parse_reps(ex.get("reps", 8))
    rest = int(ex.get("rest_seconds", 90))

    sets = [
        {
            "type": "normal",
            "weight_kg": None,
            "reps": reps,
            "duration_seconds": None,
            "distance_meters": None,
        }
        for _ in range(set_count)
    ]

    return {
        "exercise_template_id": ex.get("exercise_template_id", ""),
        "superset_id": None,
        "rest_seconds": rest,
        "notes": ex.get("notes", ""),
        "sets": sets,
    }


def _insert_training_block(
    conn,
    user_id: int,
    name: str,
    goal: str,
    start: date,
    end: date | None,
    notes: str | None,
) -> dict:
    """Close any open block, insert a new one, return the inserted row as dict."""
    prev_end = start - timedelta(days=1)
    conn.execute(
        "UPDATE training_blocks SET end_date = %s WHERE user_id = %s AND end_date IS NULL",
        (prev_end, user_id),
    )
    row = conn.execute(
        """
        INSERT INTO training_blocks (user_id, name, goal, start_date, end_date, notes)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id, name, goal, start_date, end_date, notes, created_at
        """,
        (user_id, name, goal, start, end, notes),
    ).fetchone()
    result = dict(row)
    result["is_active"] = result["end_date"] is None
    return result


def _query_block_performance(conn, user_id: int, start: date, end: date | None) -> dict:
    """Run the three block-performance queries and return aggregated results."""
    date_filter = "w.start_time::date >= %s AND w.start_time::date <= COALESCE(%s, CURRENT_DATE)"
    base_params = (user_id, start, end)

    stats = conn.execute(
        f"""
        SELECT
            COUNT(DISTINCT w.id)                                           AS workout_count,
            COUNT(s.id)                                                    AS total_sets,
            COUNT(s.id) FILTER (WHERE s.performance_tag = 'PR')           AS pr_sets,
            COUNT(s.id) FILTER (WHERE s.performance_tag = 'Better')       AS better_sets,
            COUNT(s.id) FILTER (WHERE s.performance_tag = 'Neutral')      AS neutral_sets,
            COUNT(s.id) FILTER (WHERE s.performance_tag = 'Worse')        AS worse_sets
        FROM hevy_workouts w
        JOIN hevy_exercises e ON e.workout_id = w.id
        JOIN hevy_sets s      ON s.exercise_id = e.id
        WHERE w.user_id = %s AND {date_filter}
        """,
        base_params,
    ).fetchone()

    top_ex = conn.execute(
        f"""
        SELECT
            e.title                                                        AS exercise_title,
            COUNT(s.id) FILTER (WHERE s.performance_tag = 'PR')           AS pr_count,
            ROUND(MAX(s.estimated_1rm)::numeric, 1)                       AS max_1rm_kg,
            ROUND(SUM(s.weight_kg * s.reps)::numeric, 1)                  AS total_volume_kg
        FROM hevy_workouts w
        JOIN hevy_exercises e ON e.workout_id = w.id
        JOIN hevy_sets s      ON s.exercise_id = e.id
        WHERE w.user_id = %s AND {date_filter}
        GROUP BY e.title
        ORDER BY pr_count DESC, total_volume_kg DESC
        LIMIT 10
        """,
        base_params,
    ).fetchall()

    weekly = conn.execute(
        f"""
        SELECT
            DATE_TRUNC('week', w.start_time)::date AS week_start,
            COUNT(DISTINCT w.id)                   AS workouts,
            COUNT(s.id)                            AS total_sets
        FROM hevy_workouts w
        JOIN hevy_exercises e ON e.workout_id = w.id
        JOIN hevy_sets s      ON s.exercise_id = e.id
        WHERE w.user_id = %s AND {date_filter}
        GROUP BY week_start
        ORDER BY week_start
        """,
        base_params,
    ).fetchall()

    return {
        "workout_count": stats["workout_count"],
        "total_sets": stats["total_sets"],
        "performance_tag_distribution": {
            "PR": stats["pr_sets"],
            "Better": stats["better_sets"],
            "Neutral": stats["neutral_sets"],
            "Worse": stats["worse_sets"],
        },
        "top_exercises": [dict(r) for r in top_ex],
        "weekly_volume_trend": [dict(r) for r in weekly],
    }


def sync_program_to_hevy(user_id: int, program_id: str) -> dict:
    """Core logic for syncing a training program to Hevy.

    Returns: {routines_created, routines_skipped, folder_id, hevy_synced_at}
    Raises ValueError if the program has type='manual' or is not found.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, type, blocks FROM training_programs WHERE id = %s AND user_id = %s",
            (program_id, user_id),
        ).fetchone()

    if not row:
        raise ValueError(f"Program {program_id} not found.")
    if row["type"] != "hevy":
        raise ValueError("This program is not linked to Hevy. Only programs with type='hevy' can be synced.")

    program_name = row["name"]
    blocks = row["blocks"] if isinstance(row["blocks"], list) else json.loads(row["blocks"])

    with get_hevy_client(user_id) as client:
        existing_titles = {r.get("title", "") for r in client.get_routines()}
        folder = client.create_routine_folder(program_name)
        folder_id = folder.get("id") or folder.get("folder_id")

        routines_created = 0
        routines_skipped = 0

        for block_idx, block in enumerate(blocks):
            block_name = block.get("name", f"Block {block_idx + 1}")
            block_sessions = block.get("sessions", [])

            for session_idx, session in enumerate(block_sessions):
                day_label = session.get("day_label", f"Day {session_idx + 1}")
                routine_title = f"{program_name} — {block_name} — {day_label}"

                if routine_title in existing_titles:
                    routines_skipped += 1
                    continue

                exercises = [
                    build_hevy_exercise(ex)
                    for ex in session.get("exercises", [])
                    if ex.get("exercise_template_id")
                ]

                try:
                    client.create_routine(
                        title=routine_title,
                        folder_id=folder_id,
                        exercises=exercises,
                    )
                    routines_created += 1
                except Exception as e:
                    raise ValueError(
                        f"Hevy rejected '{routine_title}' — this program may have been built "
                        f"without valid exercise IDs. Please rebuild the program. (Detail: {e})"
                    )

    now = datetime.now(timezone.utc)
    with get_connection() as conn:
        conn.execute(
            "UPDATE training_programs SET hevy_synced_at = %s WHERE id = %s AND user_id = %s",
            (now, program_id, user_id),
        )

    return {
        "routines_created": routines_created,
        "routines_skipped": routines_skipped,
        "folder_id": str(folder_id) if folder_id is not None else None,
        "hevy_synced_at": now.isoformat(),
    }


def _known_template_ids(user_id: int, template_ids: list[str]) -> set[str]:
    """The subset of template_ids this user can use: in their cached Hevy exercise
    library, or in their own logged workouts. Other users' data is never consulted."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT template_id AS id FROM hevy_exercise_templates
            WHERE user_id = %(uid)s AND template_id = ANY(%(ids)s)
            UNION
            SELECT e.exercise_template_id FROM hevy_exercises e
            JOIN hevy_workouts w ON w.id = e.workout_id
            WHERE w.user_id = %(uid)s AND e.exercise_template_id = ANY(%(ids)s)
            """,
            {"uid": user_id, "ids": template_ids},
        ).fetchall()
    return {r["id"] for r in rows}


def sync_session_to_hevy(user_id: int, program_id: str, block_index: int, session_index: int) -> dict:
    """Sync a single session from a training program to Hevy as one routine.

    Returns: {routine_title, created, skipped}
    Raises ValueError if the program is not found or not type='hevy'.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, type, blocks FROM training_programs WHERE id = %s AND user_id = %s",
            (program_id, user_id),
        ).fetchone()

    if not row:
        raise ValueError(f"Program {program_id} not found.")
    if row["type"] != "hevy":
        raise ValueError("This program is not linked to Hevy.")

    program_name = row["name"]
    blocks = row["blocks"] if isinstance(row["blocks"], list) else json.loads(row["blocks"])

    try:
        block = blocks[block_index]
        session = block["sessions"][session_index]
    except (IndexError, KeyError) as e:
        raise ValueError(f"Invalid block_index={block_index} or session_index={session_index}: {e}")

    block_name = block.get("name", f"Block {block_index + 1}")
    day_label = session.get("day_label", f"Day {session_index + 1}")
    routine_title = f"{program_name} — {block_name} — {day_label}"

    with get_hevy_client(user_id) as client:
        existing_titles = {r.get("title", "") for r in client.get_routines()}
        if routine_title in existing_titles:
            return {"routine_title": routine_title, "created": False, "skipped": True}

        folder = client.create_routine_folder(program_name)
        folder_id = folder.get("id") or folder.get("folder_id")

        raw_exercises = [ex for ex in session.get("exercises", []) if ex.get("exercise_template_id")]
        template_ids = [ex["exercise_template_id"] for ex in raw_exercises]

        known = _known_template_ids(user_id, template_ids)

        invalid = [ex for ex in raw_exercises if ex["exercise_template_id"] not in known]
        if invalid:
            names = ", ".join(
                f"{ex.get('exercise_title', 'Unknown')} ({ex['exercise_template_id']})"
                for ex in invalid
            )
            raise ValueError(
                f"This session contains exercises with unrecognised Hevy IDs: {names}. "
                f"Please rebuild the program so the agent uses real exercise IDs."
            )

        exercises = [build_hevy_exercise(ex) for ex in raw_exercises]
        try:
            client.create_routine(
                title=routine_title,
                folder_id=folder_id,
                exercises=exercises,
            )
        except Exception as e:
            raise ValueError(f"Hevy rejected the routine. (Detail: {e})")

    return {"routine_title": routine_title, "created": True, "skipped": False}


# ---------------------------------------------------------------------------
# Programs
# ---------------------------------------------------------------------------

def list_programs(user_id: int) -> list[dict]:
    """All programs, metadata only (no blocks JSONB), newest first. Shape used by the API."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                id::text,
                name,
                type,
                goal_type,
                training_iq_at_generation,
                version,
                is_active,
                hevy_synced_at,
                created_at,
                jsonb_array_length(blocks) AS block_count
            FROM training_programs
            WHERE user_id = %s
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def list_programs_for_agent(user_id: int, include_inactive: bool = False) -> list[dict]:
    """Programs with total_weeks; only the active one unless include_inactive. Shape used by the agent."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                id::text,
                name,
                type,
                goal_type,
                training_iq_at_generation,
                is_active,
                hevy_synced_at,
                created_at,
                jsonb_array_length(blocks) AS block_count,
                (SELECT COALESCE(SUM((b->>'duration_weeks')::int), 0)
                 FROM jsonb_array_elements(blocks) AS b) AS total_weeks
            FROM training_programs
            WHERE user_id = %s
              AND (is_active = TRUE OR %s = TRUE)
            ORDER BY created_at DESC
            """,
            (user_id, include_inactive),
        ).fetchall()
    return [dict(r) for r in rows]


def get_active_program_id(user_id: int) -> str | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id::text FROM training_programs WHERE user_id = %s AND is_active = TRUE",
            (user_id,),
        ).fetchone()
    return row["id"] if row else None


def get_program(user_id: int, program_id: str) -> dict | None:
    """One program with its full blocks JSONB, or None."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id::text, name, type, goal_type, training_iq_at_generation, version, "
            "is_active, hevy_synced_at, created_at, blocks "
            "FROM training_programs WHERE id = %s AND user_id = %s",
            (program_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def delete_program(user_id: int, program_id: str) -> bool:
    with get_connection() as conn:
        result = conn.execute(
            "DELETE FROM training_programs WHERE id = %s AND user_id = %s",
            (program_id, user_id),
        )
        conn.commit()
    return result.rowcount > 0


# ---------------------------------------------------------------------------
# Training blocks
# ---------------------------------------------------------------------------

_BLOCK_COLUMNS = "id, name, goal, start_date, end_date, notes, end_date IS NULL AS is_active, created_at"


def list_blocks(user_id: int) -> list[dict]:
    """All training blocks, newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT {_BLOCK_COLUMNS}
            FROM training_blocks
            WHERE user_id = %s
            ORDER BY start_date DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_training_block(
    user_id: int,
    name: str,
    goal: str,
    start: date,
    end: date | None,
    notes: str | None,
) -> dict:
    """Close any open block, insert a new one, return the inserted row (with is_active)."""
    with get_connection() as conn:
        return _insert_training_block(conn, user_id, name, goal, start, end, notes)


_UPDATABLE_BLOCK_FIELDS = frozenset({"name", "goal", "end_date", "notes"})


def update_block(user_id: int, block_id: int, updates: dict) -> dict | None:
    """Update the given block fields (None is written, e.g. to reopen a block).

    Raises ValueError if updates is empty or has unknown fields. None if the block isn't the user's.
    """
    if not updates:
        raise ValueError("No fields to update")
    unknown = set(updates) - _UPDATABLE_BLOCK_FIELDS
    if unknown:
        raise ValueError(f"Not updatable: {sorted(unknown)}")

    set_clause = ", ".join(f"{k} = %s" for k in updates)  # keys whitelisted above
    values = list(updates.values()) + [block_id, user_id]
    with get_connection() as conn:
        row = conn.execute(
            f"UPDATE training_blocks SET {set_clause} WHERE id = %s AND user_id = %s "
            f"RETURNING {_BLOCK_COLUMNS}",
            values,
        ).fetchone()
    return dict(row) if row else None


def get_block_with_performance(user_id: int, block_id: int) -> dict | None:
    """{block: {...}, workout_count, total_sets, ...} for the block's date range, or None."""
    with get_connection() as conn:
        block = conn.execute(
            "SELECT * FROM training_blocks WHERE id = %s AND user_id = %s",
            (block_id, user_id),
        ).fetchone()
        if not block:
            return None
        perf = _query_block_performance(conn, user_id, block["start_date"], block["end_date"])
    return {"block": dict(block), **perf}
