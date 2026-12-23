# DISABLED: import io  — restore when Apple Health endpoint is re-enabled
# DISABLED: import zipfile  — restore when Apple Health endpoint is re-enabled

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from api.auth import get_current_user_id
from features.bloodwork.service import import_bloodwork
from integrations.sync_runner import get_sync_status, import_cronometer_csv, run_pending_syncs
# DISABLED: from integrations.strong.sync import sync_strong_csv
# DISABLED: from integrations.apple_health.sync import sync_apple_health_xml

router = APIRouter(prefix="/sync", tags=["sync"])


@router.post("/trigger")
async def trigger_sync(
    background_tasks: BackgroundTasks,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Trigger background syncs for any source past the throttle window.

    Returns immediately — sync runs in the background.
    Cronometer is excluded (manual CSV upload only).
    """
    background_tasks.add_task(run_pending_syncs, user_id)
    return {"status": "sync started"}


@router.post("/upload-csv")
async def upload_csv(
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Accept a Cronometer CSV (Daily Summary or Servings format).

    Auto-detects the format from the first column header:
    - "Date" → Daily Summary → upserts into nutrition_daily
    - "Day"  → Servings     → upserts into nutrition_foods
    """
    content = await file.read()
    try:
        return await run_in_threadpool(import_cronometer_csv, user_id, content)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# DISABLED: Strong upload endpoint — uncomment to re-enable (also restore import above)
# @router.post("/upload-strong")
# async def upload_strong(
#     file: UploadFile = File(...),
#     user_id: int = Depends(get_current_user_id),
# ) -> dict:
#     content = await file.read()
#     try:
#         with get_connection() as conn:
#             count = sync_strong_csv(content, user_id, conn)
#             conn.execute(
#                 "UPDATE user_integrations SET last_synced_at=NOW() WHERE user_id=%s AND source='strong'",
#                 (user_id,),
#             )
#             conn.commit()
#     except ValueError as exc:
#         raise HTTPException(status_code=422, detail=str(exc))
#     return {"workouts_imported": count}


# DISABLED: Apple Health upload endpoint — uncomment to re-enable (also restore import above)
# @router.post("/upload-apple-health")
# async def upload_apple_health(
#     file: UploadFile = File(...),
#     user_id: int = Depends(get_current_user_id),
# ) -> dict:
#     content = await file.read()
#     if content[:2] == b'PK':  # ZIP magic bytes
#         try:
#             with zipfile.ZipFile(io.BytesIO(content)) as zf:
#                 xml_name = next(
#                     (n for n in zf.namelist() if n.endswith('export.xml')), None
#                 )
#                 if xml_name is None:
#                     raise HTTPException(status_code=422, detail="No export.xml found in ZIP")
#                 with zf.open(xml_name) as xml_file:
#                     content = xml_file.read()
#         except zipfile.BadZipFile:
#             raise HTTPException(status_code=422, detail="Invalid ZIP file")
#     try:
#         with get_connection() as conn:
#             counts = sync_apple_health_xml(content, user_id, conn)
#             conn.execute(
#                 "UPDATE user_integrations SET last_synced_at=NOW() WHERE user_id=%s AND source='apple_health'",
#                 (user_id,),
#             )
#             conn.commit()
#     except (ValueError, Exception) as exc:
#         raise HTTPException(status_code=422, detail=str(exc))
#     return {"rows_imported": counts}


@router.post("/upload-bloodwork")
async def upload_bloodwork(
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Accept a bloodwork PDF or image, extract biomarkers via Claude, and upsert into the database."""
    content = await file.read()
    content_type = file.content_type or "application/pdf"
    try:
        count = await run_in_threadpool(import_bloodwork, user_id, content, content_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"biomarkers_imported": count}


@router.get("/status")
def sync_status(user_id: int = Depends(get_current_user_id)) -> list[dict]:
    return get_sync_status(user_id)
