"""Physique API: body measurement logging and progress photo upload via Hevy."""

import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, field_validator

from analytics import withings as withings_analytics
from api.auth import get_current_user_id
from features.physique import service as physique_service
from integrations.hevy.client import HevyReauthRequired

router = APIRouter(prefix="/physique", tags=["physique"])

_CHUNK_SIZE = 65_536  # 64 KB — read photo uploads in chunks to enforce the size cap early


def _svc_exc(exc: Exception) -> HTTPException:
    """Convert a service-layer exception to an HTTPException."""
    if isinstance(exc, physique_service.PhysiqueServiceError):
        return HTTPException(status_code=exc.http_status, detail=str(exc))
    # HevyReauthRequired
    return HTTPException(status_code=400, detail=str(exc))


class LogMeasurementRequest(BaseModel):
    date: datetime.date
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

    @field_validator("date")
    @classmethod
    def _not_future(cls, v: datetime.date) -> datetime.date:
        if v > datetime.date.today():
            raise ValueError("Measurement date cannot be in the future.")
        return v


@router.get("/measurements")
def list_measurements(
    start: str | None = Query(None),
    end: str | None = Query(None),
    user_id: int = Depends(get_current_user_id),
) -> list[dict]:
    try:
        physique_service.require_hevy(user_id)
        return physique_service.get_measurements(user_id, start=start, end=end)
    except physique_service.PhysiqueServiceError as exc:
        raise HTTPException(status_code=exc.http_status, detail=str(exc))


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
    raw_fields = body.model_dump(exclude={"date", "units"}, exclude_none=True)
    metric_fields = physique_service.convert_to_metric(raw_fields, body.units)
    try:
        physique_service.require_hevy(user_id)
        return await run_in_threadpool(
            physique_service.log_measurement, user_id, body.date.isoformat(), metric_fields
        )
    except (physique_service.PhysiqueServiceError, HevyReauthRequired) as exc:
        raise _svc_exc(exc)


@router.post("/measurements/{date}/photo")
async def upload_photo(
    date: datetime.date,
    request: Request,
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    if date > datetime.date.today():
        raise HTTPException(status_code=400, detail="Measurement date cannot be in the future.")

    # Fast reject on Content-Length before reading anything
    cl = request.headers.get("content-length")
    if cl is not None and int(cl) > physique_service._MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds the 10 MB limit.")

    # Chunked read — stop as soon as the running total exceeds the cap
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > physique_service._MAX_PHOTO_BYTES:
            raise HTTPException(status_code=413, detail="Image exceeds the 10 MB limit.")
        chunks.append(chunk)
    image_bytes = b"".join(chunks)

    content_type = file.content_type or ""
    try:
        physique_service.require_hevy(user_id)
        return await run_in_threadpool(
            physique_service.upload_photo, user_id, date.isoformat(), image_bytes, content_type
        )
    except (physique_service.PhysiqueServiceError, HevyReauthRequired) as exc:
        raise _svc_exc(exc)


@router.get("/measurements/{date}/photo")
async def refresh_photo_url(
    date: datetime.date,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Re-fetch picture_url from Hevy and update the local cache."""
    if date > datetime.date.today():
        raise HTTPException(status_code=400, detail="Measurement date cannot be in the future.")
    try:
        physique_service.require_hevy(user_id)
        url = await run_in_threadpool(
            physique_service.refresh_photo_url, user_id, date.isoformat()
        )
    except (physique_service.PhysiqueServiceError, HevyReauthRequired) as exc:
        raise _svc_exc(exc)
    return {"picture_url": url}
