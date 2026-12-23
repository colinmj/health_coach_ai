import base64
import io
import json
import os
from datetime import datetime, timezone
from uuid import uuid4

import anthropic
import pillow_heif
from PIL import Image
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.auth import get_current_user_id
from api.deps import require_feature
from policy.tiers import Feature
from services.storage import get_r2_client
from agent.models import VISION_MODEL
from db.connection import get_connection

pillow_heif.register_heif_opener()

router = APIRouter(prefix="/progress-photos", tags=["progress-photos"])

ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic"}
MIME_TO_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
}


@router.post("/")
async def upload_progress_photo(
    file: UploadFile = File(...),
    taken_at: str | None = Form(None),
    notes: str | None = Form(None),
    user_id: int = Depends(get_current_user_id),
):
    content_type = file.content_type or ""
    if content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{content_type}'. Upload a JPEG, PNG, WebP, or HEIC image.",
        )

    if taken_at:
        try:
            taken_dt = datetime.fromisoformat(taken_at.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid taken_at format. Use ISO 8601.")
    else:
        taken_dt = datetime.now(timezone.utc)

    data = await file.read()

    if content_type == "image/heic":
        img = Image.open(io.BytesIO(data))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        data = buf.getvalue()
        content_type = "image/jpeg"

    ext = MIME_TO_EXT[content_type]
    r2_key = f"{user_id}/{uuid4()}.{ext}"

    bucket = os.environ["R2_BUCKET_NAME"]
    r2 = get_r2_client()
    r2.put_object(
        Bucket=bucket,
        Key=r2_key,
        Body=data,
        ContentType=content_type,
    )

    with get_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO progress_photos (user_id, r2_key, taken_at, notes)
            VALUES (%s, %s, %s, %s)
            RETURNING id, taken_at
            """,
            (user_id, r2_key, taken_dt, notes),
        ).fetchone()
    
    return {"photo_id": row["id"], "taken_at": row["taken_at"]}


@router.delete("/{photo_id}", status_code=204)
def delete_progress_photo(photo_id: int, user_id: int = Depends(get_current_user_id)):
    with get_connection() as conn:
        row = conn.execute(
            "DELETE FROM progress_photos WHERE id = %s AND user_id = %s RETURNING r2_key",
            (photo_id, user_id),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Photo not found")

    bucket = os.environ["R2_BUCKET_NAME"]
    get_r2_client().delete_object(Bucket=bucket, Key=row["r2_key"])


PRESIGNED_URL_TTL = 900  # 15 minutes
PAGE_LIMIT = 10

_PROGRESSION_PROMPT = """You are Coach Donnie, an expert physique and body composition coach. \
The user has shared {n} progress photos ordered from oldest to most recent (each labeled with its date).

IMPORTANT RULES:
- Progress photos must be shirtless and taken from the same angle. If any photo shows the subject \
wearing a shirt or clothing that obscures the physique, flag it and do not attempt to assess body \
composition for that photo.
- Do not sugar-coat. Be direct and honest about what you see — both the positives and the areas \
that need work. The user wants accurate feedback, not flattery.

Analyze the visual progression across these photos. Be specific about what you can see:
- Changes in muscle development, body composition, and overall conditioning
- What is genuinely improving and what is not
- Any notable shifts between specific photos

Reference only what you can actually observe — do not speculate about things that aren't visible."""

EXT_TO_MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


class AnalyzeRequest(BaseModel):
    photo_ids: list[int]


@router.get("/")
def list_progress_photos(
    user_id: int = Depends(get_current_user_id),
    page: int = Query(1, ge=1),
):
    offset = (page - 1) * PAGE_LIMIT

    with get_connection() as conn:
        total = conn.execute(
            "SELECT COUNT(*) FROM progress_photos WHERE user_id = %s",
            (user_id,),
        ).fetchone()["count"]

        rows = conn.execute(
            """
            SELECT id, r2_key, taken_at, notes, created_at
            FROM progress_photos
            WHERE user_id = %s
            ORDER BY taken_at DESC
            LIMIT %s OFFSET %s
            """,
            (user_id, PAGE_LIMIT, offset),
        ).fetchall()

    bucket = os.environ["R2_BUCKET_NAME"]
    r2 = get_r2_client()

    return {
        "total": total,
        "page": page,
        "page_size": PAGE_LIMIT,
        "photos": [
            {
                "id": r["id"],
                "url": r2.generate_presigned_url(
                    "get_object",
                    Params={"Bucket": bucket, "Key": r["r2_key"]},
                    ExpiresIn=PRESIGNED_URL_TTL,
                ),
                "taken_at": r["taken_at"],
                "notes": r["notes"],
                "created_at": r["created_at"],
            }
            for r in rows
        ],
    }


@router.post("/analyze")
async def analyze_progress_photos(
    body: AnalyzeRequest,
    user_id: int = Depends(get_current_user_id),
    _: None = require_feature(Feature.PROGRESS_PHOTOS),
) -> StreamingResponse:
    if not 1 <= len(body.photo_ids) <= 6:
        raise HTTPException(status_code=400, detail="Select between 1 and 6 photos.")

    bucket = os.environ["R2_BUCKET_NAME"]
    r2 = get_r2_client()

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, r2_key, taken_at
            FROM progress_photos
            WHERE id = ANY(%s) AND user_id = %s
            ORDER BY taken_at ASC
            """,
            (body.photo_ids, user_id),
        ).fetchall()

    if len(rows) != len(body.photo_ids):
        raise HTTPException(status_code=404, detail="One or more photos not found.")

    with get_connection() as conn:
        analysis_id = conn.execute(
            """
            INSERT INTO physique_analyses (user_id, photo_ids, model_version, status)
            VALUES (%s, %s, %s, 'pending')
            RETURNING id
            """,
            (user_id, body.photo_ids, VISION_MODEL),
        ).fetchone()["id"]

    async def generate():
        full_text: list[str] = []
        try:
            content: list[dict] = []
            for row in rows:
                img_bytes = r2.get_object(Bucket=bucket, Key=row["r2_key"])["Body"].read()
                ext = row["r2_key"].rsplit(".", 1)[-1].lower()
                media_type = EXT_TO_MIME.get(ext, "image/jpeg")
                b64 = base64.standard_b64encode(img_bytes).decode()
                date_label = row["taken_at"].strftime("%B %-d, %Y") if hasattr(row["taken_at"], "strftime") else str(row["taken_at"])[:10]
                content.append({"type": "text", "text": f"Photo dated {date_label}:"})
                content.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}})

            content.append({"type": "text", "text": _PROGRESSION_PROMPT.format(n=len(rows))})

            client = anthropic.AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
            async with client.messages.stream(
                model=VISION_MODEL,
                max_tokens=8000,
                output_config={"effort": "medium"},
                messages=[{"role": "user", "content": content}],
            ) as stream:
                async for text in stream.text_stream:
                    full_text.append(text)
                    yield f"data: {json.dumps({'type': 'token', 'text': text})}\n\n"
                final = await stream.get_final_message()

            # A refusal is a normal HTTP 200, so it has to be checked explicitly
            if final.stop_reason == "refusal" or not "".join(full_text).strip():
                raise RuntimeError("The AI couldn't analyse these photos. Please try again or choose different photos.")

            with get_connection() as conn:
                conn.execute(
                    "UPDATE physique_analyses SET status='completed', analysis_text=%s WHERE id=%s",
                    ("".join(full_text), analysis_id),
                )
            yield f"data: {json.dumps({'type': 'done', 'analysis_id': analysis_id})}\n\n"

        except Exception as e:
            with get_connection() as conn:
                conn.execute(
                    "UPDATE physique_analyses SET status='failed' WHERE id=%s",
                    (analysis_id,),
                )
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")
