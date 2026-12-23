"""Form check: upload a lifting video for analysis, and list past analyses."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from api.auth import get_current_user_id
from features.form_analysis import service as form_service

router = APIRouter(prefix="/form-analysis", tags=["form-analysis"])


@router.post("/upload")
async def upload_video(
    exercise_name: str = Form(...),
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Accept a lifting video (MP4 or MOV), extract frames, analyse form via Claude vision,
    and persist the result in form_analyses."""
    try:
        form_service.check_supported(exercise_name)  # before reading the upload
    except form_service.UnsupportedExercise as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    content = await file.read()
    try:
        # Claude vision call + DB: keep it off the event loop.
        return await run_in_threadpool(form_service.analyze_and_save, user_id, exercise_name, content)
    except form_service.AnalysisServiceBusy:
        raise HTTPException(
            status_code=503,
            detail="The AI service is temporarily overloaded. Please try again in a moment.",
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/")
def list_form_analyses(user_id: int = Depends(get_current_user_id)) -> list[dict]:
    """Return the 20 most recent form analyses for the current user."""
    return form_service.list_form_analyses(user_id)
