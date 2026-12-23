"""API endpoints for logging workouts to Hevy via text/photo description.

Flow: /log/parse (Claude extraction + match each exercise to a Hevy exercise template)
→ user reviews/edits in the UI → /log/save (push to Hevy, then store Hevy's copy locally).
Every exercise must be matched to a Hevy template; Hevy rejects workouts without one.
"""

import logging

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from api.auth import get_current_user_id
from db.connection import get_connection
from features.workout_logging.hevy_manual import (
    WorkoutValidationError,
    build_hevy_workout,
    create_on_hevy,
    match_exercises,
    store_hevy_workout,
)
from integrations.hevy.templates import ensure_templates, search_templates
from features.workout_logging.manual import parse_workout_input
from integrations.utils import get_integration_tokens

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workouts", tags=["workouts"])


def _hevy_api_key(user_id: int) -> str:
    try:
        api_key, _ = get_integration_tokens(user_id, "hevy")
    except RuntimeError:
        raise HTTPException(status_code=400, detail="Connect Hevy in Settings to log workouts to Hevy.")
    return api_key


def _ensure_catalog(conn, user_id: int, api_key: str) -> None:
    try:
        ensure_templates(conn, user_id, api_key)
    except httpx.HTTPError as exc:
        logger.warning("Hevy template refresh failed for user %s: %s", user_id, exc)
        row = conn.execute(
            "SELECT 1 FROM hevy_exercise_templates WHERE user_id = %s LIMIT 1", (user_id,)
        ).fetchone()
        if not row:  # no cached catalog to fall back on
            raise HTTPException(status_code=502, detail="Couldn't load your Hevy exercise library. Try again.")


@router.post("/log/parse")
async def parse_workout(
    text: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Parse free-text or photo into structured workout JSON with Hevy template matches.

    Returns {parsed: {...exercises with matched_template_id/matched_title/match_score...}, warnings}.
    """
    if not text and file is None:
        raise HTTPException(status_code=400, detail="Provide text, a file, or both.")

    api_key = _hevy_api_key(user_id)

    image_bytes: bytes | None = None
    if file is not None:
        image_bytes = await file.read()

    with get_connection() as conn:
        row = conn.execute("SELECT units FROM users WHERE id = %s", (user_id,)).fetchone()
        user_units = row["units"] if row else "metric"
        _ensure_catalog(conn, user_id, api_key)

    parsed = parse_workout_input(text=text, image_bytes=image_bytes, user_units=user_units)

    with get_connection() as conn:
        match_exercises(conn, user_id, parsed)

    return {"parsed": parsed, "warnings": parsed.get("warnings", [])}


@router.get("/log/templates")
def list_templates(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=20, ge=1, le=50),
    user_id: int = Depends(get_current_user_id),
) -> list[dict]:
    """Search the user's Hevy exercise library for the exercise picker."""
    api_key = _hevy_api_key(user_id)
    with get_connection() as conn:
        _ensure_catalog(conn, user_id, api_key)
        return search_templates(conn, user_id, q, limit)


class SaveWorkoutRequest(BaseModel):
    parsed: dict


@router.post("/log/save")
def save_workout(
    body: SaveWorkoutRequest,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Create the workout on Hevy and store it locally.

    Accepts the parsed dict from /log/parse (or a client-edited version).
    Returns {workout_id, hevy_id, warnings}.
    """
    api_key = _hevy_api_key(user_id)

    with get_connection() as conn:
        try:
            workout, adjustments = build_hevy_workout(conn, user_id, body.parsed)
        except WorkoutValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    try:
        created = create_on_hevy(api_key, workout)
    except httpx.HTTPStatusError as exc:
        logger.warning("Hevy rejected workout for user %s: %s", user_id, exc)
        raise HTTPException(status_code=502, detail=f"Hevy rejected the workout: {exc}")
    except (httpx.HTTPError, ValueError) as exc:
        # ValueError: unexpected response shape. The workout *may* exist on Hevy; say so.
        logger.warning("Hevy create-workout failed for user %s: %s", user_id, exc)
        raise HTTPException(
            status_code=502,
            detail="Couldn't confirm the save with Hevy. Check Hevy before retrying to avoid a duplicate.",
        )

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
