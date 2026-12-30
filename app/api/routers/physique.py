"""Physique API: body measurement logging and progress photo upload via Hevy."""

from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from analytics import withings as withings_analytics
from api.auth import get_current_user_id
from db.connection import get_connection
from features.physique import service as physique_service
from integrations.hevy.client import HevyReauthRequired, get_hevy_client

router = APIRouter(prefix="/physique", tags=["physique"])


def _require_hevy(user_id: int) -> None:
    """Raise HTTP 400 if the user hasn't connected or needs to reconnect Hevy."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT is_active, needs_reauth, (access_token IS NOT NULL) AS has_token "
            "FROM user_integrations WHERE user_id = %s AND source = 'hevy'",
            (user_id,),
        ).fetchone()
    if not row or not row["has_token"] or not row["is_active"]:
        raise HTTPException(status_code=400, detail="Connect Hevy to track physique.")
    if row["needs_reauth"]:
        raise HTTPException(status_code=400, detail="Reconnect Hevy to continue tracking physique.")


class LogMeasurementRequest(BaseModel):
    date: str
    units: Literal["metric", "imperial"] = "metric"
    weight_kg: float | None = None
    lean_mass_kg: float | None = None
    fat_percent: float | None = None
    neck_cm: float | None = None
    shoulder_cm: float | None = None
    chest_cm: float | None = None
    left_bicep_cm: float | None = None
    right_bicep_cm: float | None = None
    left_forearm_cm: float | None = None
    right_forearm_cm: float | None = None
    abdomen_cm: float | None = None
    waist_cm: float | None = None
    hips_cm: float | None = None
    left_thigh_cm: float | None = None
    right_thigh_cm: float | None = None
    left_calf_cm: float | None = None
    right_calf_cm: float | None = None


@router.get("/measurements")
def list_measurements(
    start: str | None = Query(None),
    end: str | None = Query(None),
    user_id: int = Depends(get_current_user_id),
) -> list[dict]:
    _require_hevy(user_id)
    return physique_service.get_measurements(user_id, start=start, end=end)


@router.get("/body-composition")
def list_body_composition(
    start: str | None = Query(None),
    end: str | None = Query(None),
    user_id: int = Depends(get_current_user_id),
) -> list[dict]:
    """Return Withings body composition rows (weight_kg, fat_ratio, muscle_mass_kg) for charting."""
    return withings_analytics.get_body_composition(user_id, since=start, until=end)


@router.post("/measurements")
async def log_measurement(
    body: LogMeasurementRequest,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    _require_hevy(user_id)
    raw_fields = body.model_dump(exclude={"date", "units"}, exclude_none=True)
    metric_fields = physique_service.convert_to_metric(raw_fields, body.units)
    try:
        return await run_in_threadpool(physique_service.log_measurement, user_id, body.date, metric_fields)
    except HevyReauthRequired:
        raise HTTPException(status_code=400, detail="Reconnect Hevy to continue tracking physique.")


@router.post("/measurements/{date}/photo")
async def upload_photo(
    date: str,
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    _require_hevy(user_id)
    image_bytes = await file.read()
    content_type = file.content_type or ""
    try:
        return await run_in_threadpool(
            physique_service.upload_photo, user_id, date, image_bytes, content_type
        )
    except physique_service.PhysiqueServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HevyReauthRequired:
        raise HTTPException(status_code=400, detail="Reconnect Hevy to continue tracking physique.")


@router.get("/measurements/{date}/photo")
async def refresh_photo_url(
    date: str,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Re-fetch picture_url from Hevy and update the local cache."""
    _require_hevy(user_id)
    try:
        m = await run_in_threadpool(_fetch_hevy_measurement, user_id, date)
    except HevyReauthRequired:
        raise HTTPException(status_code=400, detail="Reconnect Hevy to continue tracking physique.")
    if not m or not m.get("picture_url"):
        raise HTTPException(status_code=404, detail="No photo found for this date.")
    picture_url = m["picture_url"]
    with get_connection() as conn:
        conn.execute(
            "UPDATE hevy_body_measurements SET picture_url = %s, synced_at = NOW() "
            "WHERE user_id = %s AND date = %s",
            (picture_url, user_id, date),
        )
        conn.commit()
    return {"picture_url": picture_url}


def _fetch_hevy_measurement(user_id: int, date: str) -> dict | None:
    with get_hevy_client(user_id) as client:
        return client.get_body_measurement(date)
