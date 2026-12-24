"""API endpoints for logging workouts to Hevy via text/photo description.

Flow: /log/parse → user reviews/edits in the UI → /log/save. See
features/workout_logging/service.py.
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from api.auth import get_current_user_id
from features.workout_logging import service as logging_service
from features.workout_logging.log_to_hevy import WorkoutValidationError

router = APIRouter(prefix="/workouts", tags=["workouts"])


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

    image_bytes = await file.read() if file is not None else None
    try:
        # Claude extraction + DB: keep it off the event loop.
        parsed = await run_in_threadpool(logging_service.parse_for_hevy, user_id, text, image_bytes)
    except logging_service.HevyCatalogUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"parsed": parsed, "warnings": parsed.get("warnings", [])}


@router.get("/log/templates")
def list_templates(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=20, ge=1, le=50),
    user_id: int = Depends(get_current_user_id),
) -> list[dict]:
    """Search the user's Hevy exercise library for the exercise picker."""
    try:
        return logging_service.search_hevy_templates(user_id, q, limit)
    except logging_service.HevyCatalogUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc))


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
    try:
        return logging_service.save_to_hevy(user_id, body.parsed)
    except WorkoutValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (logging_service.HevyRejected, logging_service.HevyUnconfirmed) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
