"""Lifting-video form analysis: run it, store it, list past results."""

import anthropic

from db.connection import get_connection
from features.form_analysis.analysis import SUPPORTED_EXERCISES, analyze_video, save_form_analysis


class UnsupportedExercise(Exception):
    """The exercise has no form standards to analyse against."""


class AnalysisServiceBusy(Exception):
    """The AI provider is temporarily overloaded; the user should retry."""


def check_supported(exercise_name: str) -> None:
    if exercise_name not in SUPPORTED_EXERCISES:
        raise UnsupportedExercise(
            f"Unsupported exercise '{exercise_name}'. "
            f"Supported: {', '.join(sorted(SUPPORTED_EXERCISES))}"
        )


def analyze_and_save(user_id: int, exercise_name: str, content: bytes) -> dict:
    """Analyse a lifting video (MP4/MOV) and persist the result in form_analyses.

    Raises UnsupportedExercise, AnalysisServiceBusy, or ValueError/RuntimeError
    for unreadable videos and analysis failures.
    """
    check_supported(exercise_name)
    try:
        with get_connection() as conn:
            result = analyze_video(content, exercise_name, conn)
            save_form_analysis(result, user_id, exercise_name, conn)
            conn.commit()
    except anthropic._exceptions.OverloadedError as exc:
        raise AnalysisServiceBusy() from exc
    return result


def list_form_analyses(user_id: int, limit: int = 20) -> list[dict]:
    """The user's most recent form analyses, newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, exercise_name, video_date, frame_count, overall_rating,
                   findings, cues, recovery_score_day_of, created_at
            FROM form_analyses
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (user_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]
