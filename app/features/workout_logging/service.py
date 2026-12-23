"""Log a workout to Hevy from text or a photo.

Flow: parse_for_hevy (Claude extraction + match each exercise to a Hevy exercise
template) → user reviews/edits in the UI → save_to_hevy (push to Hevy, then store
Hevy's copy locally). Every exercise must be matched to a Hevy template; Hevy
rejects workouts without one.
"""

import logging

import httpx

from db.connection import get_connection
from features.profile.service import get_units
from features.workout_logging.hevy_manual import (
    build_hevy_workout,
    create_on_hevy,
    match_exercises,
    store_hevy_workout,
)
from features.workout_logging.manual import parse_workout_input
from integrations.hevy.templates import ensure_templates, search_templates

logger = logging.getLogger(__name__)


class HevyCatalogUnavailable(Exception):
    """Hevy's exercise library couldn't be fetched and there's no cached copy."""


class HevyRejected(Exception):
    """Hevy refused the workout (4xx/5xx response)."""


class HevyUnconfirmed(Exception):
    """The create call failed in a way that leaves it unclear whether Hevy saved it."""


def _ensure_catalog(conn, user_id: int) -> None:
    """Refresh the template cache if stale; a failed refresh is fine if a cache exists."""
    try:
        ensure_templates(conn, user_id)
    except httpx.HTTPError as exc:
        logger.warning("Hevy template refresh failed for user %s: %s", user_id, exc)
        row = conn.execute(
            "SELECT 1 FROM hevy_exercise_templates WHERE user_id = %s LIMIT 1", (user_id,)
        ).fetchone()
        if not row:  # no cached catalog to fall back on
            raise HevyCatalogUnavailable("Couldn't load your Hevy exercise library. Try again.") from exc


def parse_for_hevy(user_id: int, text: str | None, image_bytes: bytes | None) -> dict:
    """Parse into structured workout JSON with matched_template_id/matched_title/match_score per exercise."""
    user_units = get_units(user_id)
    with get_connection() as conn:
        _ensure_catalog(conn, user_id)

    parsed = parse_workout_input(text=text, image_bytes=image_bytes, user_units=user_units)

    with get_connection() as conn:
        match_exercises(conn, user_id, parsed)
    return parsed


def search_hevy_templates(user_id: int, q: str, limit: int) -> list[dict]:
    """Search the user's Hevy exercise library (for the exercise picker)."""
    with get_connection() as conn:
        _ensure_catalog(conn, user_id)
        return search_templates(conn, user_id, q, limit)


def save_to_hevy(user_id: int, parsed: dict) -> dict:
    """Create the workout on Hevy and store it locally. Returns {workout_id, hevy_id, warnings}.

    Raises WorkoutValidationError, HevyRejected or HevyUnconfirmed.
    """
    with get_connection() as conn:
        workout, adjustments = build_hevy_workout(conn, user_id, parsed)

    try:
        created = create_on_hevy(user_id, workout)
    except httpx.HTTPStatusError as exc:
        logger.warning("Hevy rejected workout for user %s: %s", user_id, exc)
        raise HevyRejected(f"Hevy rejected the workout: {exc}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        # ValueError: unexpected response shape. The workout *may* exist on Hevy; say so.
        logger.warning("Hevy create-workout failed for user %s: %s", user_id, exc)
        raise HevyUnconfirmed(
            "Couldn't confirm the save with Hevy. Check Hevy before retrying to avoid a duplicate."
        ) from exc

    # The workout now exists on Hevy. A local failure must not be reported as a failed
    # save (a retry would duplicate it on Hevy); the next sync will pull it in instead.
    workout_id: int | None = None
    try:
        with get_connection() as conn:
            workout_id = store_hevy_workout(conn, user_id, created)
            conn.commit()
    except Exception:
        logger.exception("Saved workout %s to Hevy but local insert failed (user %s)", created["id"], user_id)
        adjustments.append("Saved to Hevy. It will show up here after your next sync.")

    return {"workout_id": workout_id, "hevy_id": created["id"], "warnings": adjustments}
