import json

from langchain_core.tools import tool

import analytics.hevy as _hevy
from analytics.form_analysis import FORM_SLUG_HEVY_TITLES
from db.connection import get_connection
from db.context import get_request_user_id

# Reverse map: hevy exercise title (lowercase) → form analysis slug
_HEVY_TITLE_TO_FORM_SLUG: dict[str, str] = {
    title: slug
    for slug, titles in FORM_SLUG_HEVY_TITLES.items()
    for title in titles
}

_PLATEAU_WINDOW = 4       # number of recent sessions to assess
_PLATEAU_THRESHOLD = 0.025  # < 2.5% gain over the window = plateau


@tool
def get_lift_progression(exercise_template_id: str, n_sessions: int = 8) -> str:
    """Return the last N strength sessions for a specific exercise, detect plateau status,
    and include the most recent form analysis if one exists.

    Use this when the user asks how a lift is progressing, whether they're plateauing,
    or what their recent trend looks like. Call get_exercise_list first to resolve
    exercise_template_id — never invent or guess IDs.

    Returns JSON with:
      exercise         — exercise title
      sessions         — list of {date, best_1rm_kg, weight_kg, reps}
      trend_pct        — % change from first to last session in the window
      plateau_detected — true if the last 4 sessions show < 2.5% 1RM improvement
      plateau_since    — date the plateau began (only present when plateau_detected is true)
      plateau_sessions — number of sessions in the stall window (only when plateau_detected)
      latest_form      — most recent form analysis {video_date, overall_rating, findings, cues}
                         (omitted if no form analyses exist for this exercise)
    """
    user_id = get_request_user_id()
    sessions = _hevy.get_recent_1rm_sessions(user_id, exercise_template_id, n_sessions)

    if not sessions:
        return json.dumps({"error": "No data found for that exercise."})

    # Overall trend across the full window
    first_1rm = sessions[0]["session_best_1rm_kg"]
    last_1rm = sessions[-1]["session_best_1rm_kg"]
    trend_pct = round((last_1rm - first_1rm) / first_1rm * 100, 1) if first_1rm else None

    # Plateau: look at the most recent _PLATEAU_WINDOW sessions
    window = sessions[-_PLATEAU_WINDOW:]
    plateau_detected = False
    plateau_since = None
    plateau_sessions = None
    if len(window) >= 2:
        w_start = window[0]["session_best_1rm_kg"]
        w_end = window[-1]["session_best_1rm_kg"]
        if w_start:
            gain = (w_end - w_start) / w_start
            plateau_detected = gain < _PLATEAU_THRESHOLD
            if plateau_detected:
                plateau_since = str(window[0]["workout_date"])
                plateau_sessions = len(window)

    # Latest form analysis — only supported for the 4 barbell lifts
    exercise_title = sessions[-1].get("exercise_title", "")
    form_slug = _HEVY_TITLE_TO_FORM_SLUG.get(exercise_title.lower())
    latest_form = None
    if form_slug:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT exercise_name, video_date, overall_rating, findings, cues
                FROM form_analyses
                WHERE user_id = %s AND exercise_name = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (user_id, form_slug),
            ).fetchone()
        if row:
            d = dict(row)
            d["video_date"] = str(d["video_date"])
            latest_form = d

    result: dict = {
        "exercise": exercise_title,
        "sessions": [
            {
                "date": str(s["workout_date"]),
                "best_1rm_kg": round(float(s["session_best_1rm_kg"]), 1),
                "weight_kg": round(float(s["best_set_weight_kg"]), 1) if s["best_set_weight_kg"] else None,
                "reps": s["best_set_reps"],
            }
            for s in sessions
        ],
        "trend_pct": trend_pct,
        "plateau_detected": plateau_detected,
    }
    if plateau_detected:
        result["plateau_since"] = plateau_since
        result["plateau_sessions"] = plateau_sessions
    if latest_form is not None:
        result["latest_form"] = latest_form

    return json.dumps(result, default=str)
