"""Analytics functions for form analysis progression and strength correlation.

Queries the form_analyses table and joins with hevy_exercises/hevy_sets to
surface how technique quality changes over time and whether it predicts
strength improvements.

All functions return list[dict] for consumption by agent tools.
"""

import json

from db.connection import get_connection

# Form-analysis slug (features/form_analysis/analysis.py:SUPPORTED_EXERCISES) → the Hevy
# exercise titles (lowercase) whose sets count as strength data for it. Explicit rather than
# derived from the title so equipment variants (dumbbell, Smith machine) never mix into a
# barbell lift's 1RM, and so "Squat (Barbell)" maps to "barbell_squat".
FORM_SLUG_HEVY_TITLES: dict[str, tuple[str, ...]] = {
    "barbell_squat": ("squat (barbell)",),
    "deadlift": ("deadlift (barbell)",),
    "bench_press": ("bench press (barbell)",),
    "overhead_press": ("overhead press (barbell)",),
}

# Best working-set estimated 1RM per training day for the lift. Shared by both queries.
# Params: user_id, hevy_titles.
_STRENGTH_SESSIONS_CTE = """
    strength_sessions AS (
        SELECT
            w.start_time::date   AS workout_date,
            MAX(s.estimated_1rm) AS session_best_1rm_kg
        FROM hevy_sets s
        JOIN hevy_exercises e ON s.exercise_id = e.id
        JOIN hevy_workouts w  ON e.workout_id  = w.id
        WHERE w.user_id = %(user_id)s
          AND lower(e.title) = ANY(%(hevy_titles)s)
          AND s.estimated_1rm IS NOT NULL
          -- set_type is NULL for most historically synced sets; NULL NOT IN (...) would drop them
          AND (s.set_type IS NULL OR s.set_type NOT IN ('warmup', 'dropset'))
        GROUP BY w.start_time::date
    )
"""


def _params(user_id: int, exercise_name: str) -> dict:
    return {
        "user_id": user_id,
        "exercise_name": exercise_name,
        "hevy_titles": list(FORM_SLUG_HEVY_TITLES.get(exercise_name, ())),
    }


def _float(value) -> float | None:
    return float(value) if value is not None else None


def get_form_progression(user_id: int, exercise_name: str) -> list[dict]:
    """Return every form session for an exercise in chronological order.

    Attaches the nearest Hevy strength session best 1RM (within 14 days)
    alongside each form entry so the agent can correlate technique ratings
    with strength at that point in time.

    Each dict has:
        video_date                  (str, ISO date)
        overall_rating              (str: 'good' | 'needs_work' | 'safety_concern')
        findings                    (list of str)
        cues                        (list of str)
        recovery_score_day_of       (float | None)
        nearest_strength_date       (str | None)
        session_best_1rm_kg         (float | None)
        strength_session_day_offset (int | None — negative = before video, positive = after)

    Returns an empty list if no form analyses exist for the exercise.
    exercise_name must be a form-analysis slug (see FORM_SLUG_HEVY_TITLES), e.g.
    "deadlift", "barbell_squat", "bench_press".
    """
    sql = f"""
        WITH {_STRENGTH_SESSIONS_CTE},
        form_sessions AS (
            SELECT id, video_date, overall_rating, findings, cues, recovery_score_day_of
            FROM form_analyses
            WHERE user_id = %(user_id)s
              AND exercise_name = %(exercise_name)s
        ),
        nearest_strength AS (
            -- For each form session, the strength session with the smallest absolute
            -- day offset within 14 days (ties go to the later date)
            SELECT DISTINCT ON (fs.id)
                fs.id                             AS form_id,
                ss.workout_date                   AS nearest_strength_date,
                ss.session_best_1rm_kg,
                (ss.workout_date - fs.video_date) AS day_offset
            FROM form_sessions fs
            JOIN strength_sessions ss
                ON ABS(ss.workout_date - fs.video_date) <= 14
            ORDER BY fs.id, ABS(ss.workout_date - fs.video_date), ss.workout_date DESC
        )
        SELECT
            fs.video_date,
            fs.overall_rating,
            fs.findings,
            fs.cues,
            fs.recovery_score_day_of,
            ns.nearest_strength_date,
            ns.session_best_1rm_kg,
            ns.day_offset AS strength_session_day_offset
        FROM form_sessions fs
        LEFT JOIN nearest_strength ns ON ns.form_id = fs.id
        ORDER BY fs.video_date, fs.id
    """

    with get_connection() as conn:
        rows = conn.execute(sql, _params(user_id, exercise_name)).fetchall()

    result = []
    for row in rows:
        d = dict(row)
        d["video_date"] = str(d["video_date"])
        d["nearest_strength_date"] = (
            str(d["nearest_strength_date"]) if d["nearest_strength_date"] is not None else None
        )
        d["session_best_1rm_kg"] = _float(d["session_best_1rm_kg"])
        d["strength_session_day_offset"] = (
            int(d["strength_session_day_offset"])
            if d["strength_session_day_offset"] is not None
            else None
        )
        d["recovery_score_day_of"] = _float(d["recovery_score_day_of"])
        # findings / cues come from JSONB — psycopg returns them as Python objects;
        # if somehow stored as a raw string, parse it.
        for field in ("findings", "cues"):
            val = d.get(field)
            if isinstance(val, str):
                try:
                    d[field] = json.loads(val)
                except (ValueError, TypeError):
                    d[field] = [val]
            elif val is None:
                d[field] = []
        result.append(d)

    return result


def get_form_vs_strength(user_id: int, exercise_name: str) -> list[dict]:
    """Group form sessions by overall_rating and compare 1RM in the 30 days after each.

    Answers: "do my squat numbers improve after good-form sessions compared to
    needs_work sessions?"

    Each form session is summarised on its own first (mean and peak of the best 1RM per
    follow-up session), then those summaries are averaged per rating, so every form
    session carries equal weight however many follow-up sessions it has.

    Each dict has:
        overall_rating           (str: 'good' | 'needs_work' | 'safety_concern')
        session_count            (int — number of form sessions with that rating)
        avg_followup_1rm_kg      (float | None — mean over form sessions of the average
                                  best 1RM across that session's follow-up window)
        avg_peak_followup_1rm_kg (float | None — mean over form sessions of the peak
                                  1RM in that session's follow-up window)
        avg_recovery_score       (float | None — mean recovery on the days of form sessions)
        total_followup_sessions  (int — distinct Hevy sessions within 30 days after any
                                  form session with that rating)

    Returns an empty list if no form analyses exist for the exercise.
    """
    sql = f"""
        WITH {_STRENGTH_SESSIONS_CTE},
        followups AS (
            -- Each form session paired with every strength session in the 30 days after it
            SELECT
                fa.id AS form_id,
                fa.overall_rating,
                fa.recovery_score_day_of,
                ss.workout_date,
                ss.session_best_1rm_kg
            FROM form_analyses fa
            LEFT JOIN strength_sessions ss
                ON ss.workout_date >  fa.video_date
               AND ss.workout_date <= fa.video_date + 30
            WHERE fa.user_id = %(user_id)s
              AND fa.exercise_name = %(exercise_name)s
        ),
        per_form AS (
            SELECT
                form_id,
                overall_rating,
                recovery_score_day_of,
                AVG(session_best_1rm_kg) AS followup_avg_1rm,
                MAX(session_best_1rm_kg) AS followup_peak_1rm
            FROM followups
            GROUP BY form_id, overall_rating, recovery_score_day_of
        ),
        distinct_followups AS (
            SELECT overall_rating, COUNT(DISTINCT workout_date) AS total_followup_sessions
            FROM followups
            GROUP BY overall_rating
        )
        SELECT
            pf.overall_rating,
            COUNT(*)                                          AS session_count,
            ROUND(AVG(pf.followup_avg_1rm)::numeric, 2)       AS avg_followup_1rm_kg,
            ROUND(AVG(pf.followup_peak_1rm)::numeric, 2)      AS avg_peak_followup_1rm_kg,
            ROUND(AVG(pf.recovery_score_day_of)::numeric, 1)  AS avg_recovery_score,
            df.total_followup_sessions
        FROM per_form pf
        JOIN distinct_followups df USING (overall_rating)
        GROUP BY pf.overall_rating, df.total_followup_sessions
        ORDER BY pf.overall_rating
    """

    with get_connection() as conn:
        rows = conn.execute(sql, _params(user_id, exercise_name)).fetchall()

    return [
        {
            "overall_rating": row["overall_rating"],
            "session_count": int(row["session_count"]),
            "avg_followup_1rm_kg": _float(row["avg_followup_1rm_kg"]),
            "avg_peak_followup_1rm_kg": _float(row["avg_peak_followup_1rm_kg"]),
            "avg_recovery_score": _float(row["avg_recovery_score"]),
            "total_followup_sessions": int(row["total_followup_sessions"] or 0),
        }
        for row in rows
    ]
