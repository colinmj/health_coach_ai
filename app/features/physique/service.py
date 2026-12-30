"""Physique feature: logging and photo upload via the Hevy body measurements API."""

import io
import logging

import httpx
from PIL import Image, ImageOps

from analytics.hevy import get_body_measurements as _db_measurements
from db.connection import get_connection
from integrations.hevy.client import get_hevy_client
from integrations.hevy.sync import _normalise_measurement

logger = logging.getLogger(__name__)

_ALLOWED_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_MAX_PHOTO_BYTES = 10 * 1024 * 1024  # 10 MB per Hevy API spec

_MEASUREMENT_FIELDS: tuple[str, ...] = (
    "weight_kg", "lean_mass_kg", "fat_percent",
    "neck_cm", "shoulder_cm", "chest_cm",
    "left_bicep_cm", "right_bicep_cm",
    "left_forearm_cm", "right_forearm_cm",
    "abdomen_cm", "waist_cm", "hips_cm",
    "left_thigh_cm", "right_thigh_cm",
    "left_calf_cm", "right_calf_cm",
)

_WEIGHT_FIELDS = frozenset({"weight_kg", "lean_mass_kg"})
_LENGTH_FIELDS = frozenset(set(_MEASUREMENT_FIELDS) - _WEIGHT_FIELDS - {"fat_percent"})

LBS_TO_KG = 0.453592
IN_TO_CM = 2.54


class PhysiqueServiceError(Exception):
    """Raised for user-facing errors.  ``http_status`` drives the router's response code."""
    http_status = 400


class HevyGatewayError(PhysiqueServiceError):
    """Hevy is not connected or needs re-authentication."""
    http_status = 400


class PhysiqueRateLimitError(PhysiqueServiceError):
    """Hevy's daily photo upload limit (100/day) has been reached."""
    http_status = 429


class PhysiqueNotFoundError(PhysiqueServiceError):
    """The requested physique resource does not exist."""
    http_status = 404


def require_hevy(user_id: int) -> None:
    """Raise HevyGatewayError if Hevy is not connected or needs re-authentication."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT is_active, needs_reauth, (access_token IS NOT NULL) AS has_token "
            "FROM user_integrations WHERE user_id = %s AND source = 'hevy'",
            (user_id,),
        ).fetchone()
    if not row or not row["has_token"] or not row["is_active"]:
        raise HevyGatewayError("Connect Hevy to track physique.")
    if row["needs_reauth"]:
        raise HevyGatewayError("Reconnect Hevy to continue tracking physique.")


def convert_to_metric(fields: dict, units: str) -> dict:
    """Convert incoming measurement values from display units to metric (kg, cm).

    ``None`` values are dropped in both unit systems — None means "leave unchanged".
    Unknown keys are stripped. Only keys in ``_MEASUREMENT_FIELDS`` are retained.
    """
    if units == "metric":
        return {k: v for k, v in fields.items() if k in _MEASUREMENT_FIELDS and v is not None}
    result: dict = {}
    for k, v in fields.items():
        if k not in _MEASUREMENT_FIELDS or v is None:
            continue
        if k in _WEIGHT_FIELDS:
            result[k] = round(v * LBS_TO_KG, 3)
        elif k in _LENGTH_FIELDS:
            result[k] = round(v * IN_TO_CM, 2)
        else:
            result[k] = v  # fat_percent: dimensionless
    return result


def get_measurements(user_id: int, start: str | None = None, end: str | None = None) -> list[dict]:
    """Return measurements from local DB, oldest-first."""
    return _db_measurements(user_id, since=start, until=end)


def _upsert_local(conn, user_id: int, date: str, fields: dict) -> None:
    """INSERT OR UPDATE a measurement row, preserving picture_url unless fields contains one."""
    all_fields = {k: v for k, v in fields.items() if k in _MEASUREMENT_FIELDS or k == "picture_url"}
    cols = ["user_id", "date"] + list(all_fields.keys())
    vals = [user_id, date] + list(all_fields.values())
    placeholders = ", ".join(["%s"] * len(vals))
    update_parts = []
    for k in all_fields:
        if k == "picture_url":
            # Preserve existing picture_url when not explicitly uploading a new one
            update_parts.append("picture_url = COALESCE(EXCLUDED.picture_url, hevy_body_measurements.picture_url)")
        else:
            update_parts.append(f"{k} = EXCLUDED.{k}")
    update_clause = ", ".join(update_parts) + ", synced_at = NOW()"
    conn.execute(
        f"INSERT INTO hevy_body_measurements ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (user_id, date) DO UPDATE SET {update_clause}",
        vals,
    )


def log_measurement(user_id: int, date: str, fields: dict) -> dict:
    """POST a new measurement or merge-and-PUT onto an existing one.

    ``fields`` must already be in metric (kg, cm). Values not supplied remain at
    whatever Hevy currently holds — Hevy's PUT would null them otherwise, so we
    always fetch-merge before updating.

    Returns the measurement as stored locally after the write.
    """
    with get_hevy_client(user_id) as client:
        existing_hevy = client.get_body_measurement(date)

        if existing_hevy is None:
            payload = {"date": date, **fields}
            client.create_body_measurement(payload)
            local_fields = fields
        else:
            existing = _normalise_measurement(existing_hevy)
            # Start from the full existing row, overlay only the supplied fields.
            # picture_url is not in _MEASUREMENT_FIELDS so it never ends up in
            # merged, and _to_hevy_body() additionally excludes it via _SKIP_ON_WRITE.
            merged = {k: existing.get(k) for k in _MEASUREMENT_FIELDS}
            for k, v in fields.items():
                if k in _MEASUREMENT_FIELDS:
                    merged[k] = v
            payload = {"date": date, **merged}
            # PENDING: verify against Hevy API whether PUT /v1/body_measurements/{date}
            # preserves an existing photo when picture_url is omitted from the payload.
            # Until confirmed, picture_url is excluded from PUT payloads via _SKIP_ON_WRITE
            # in _to_hevy_body() so the photo is never accidentally cleared.
            client.update_body_measurement(date, payload)
            local_fields = merged

    with get_connection() as conn:
        _upsert_local(conn, user_id, date, local_fields)
        conn.commit()

    rows = get_measurements(user_id, start=date, end=date)
    return rows[0] if rows else {"date": date, **local_fields}


def _strip_exif(image_bytes: bytes, content_type: str) -> bytes:
    """Re-encode image without EXIF or other metadata.

    Applies EXIF Orientation before stripping so phone photos keep their intended
    orientation — iOS/Android write an Orientation tag rather than rotating pixels.
    Palette ("P") mode images are converted to RGB/RGBA first because JPEG and
    WebP do not support indexed colour.
    """
    with Image.open(io.BytesIO(image_bytes)) as src:
        # Rotate according to EXIF Orientation and clear the tag so the
        # resulting image is in its display orientation.
        transposed = ImageOps.exif_transpose(src)
        # exif_transpose may return the same object (no-op) or a new one;
        # copy either way so we have a fully realised image before src closes.
        if transposed is src:
            transposed = src.copy()

    # Palette images → RGB/RGBA before re-encoding
    if transposed.mode == "P":
        has_transparency = "transparency" in transposed.info
        transposed = transposed.convert("RGBA" if has_transparency else "RGB")

    # JPEG and WebP don't support alpha; convert any remaining alpha to RGB
    if content_type in ("image/jpeg", "image/webp") and transposed.mode not in ("RGB", "L", "CMYK"):
        img = transposed.convert("RGB")
    else:
        img = transposed

    # frombytes creates a fresh pixel-only image with no attached metadata
    clean = Image.frombytes(img.mode, img.size, img.tobytes())
    buf = io.BytesIO()
    fmt = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}[content_type]
    save_kw: dict = {"format": fmt}
    if fmt in ("JPEG", "WEBP"):
        save_kw["quality"] = 90
    clean.save(buf, **save_kw)
    return buf.getvalue()


def upload_photo(user_id: int, date: str, image_bytes: bytes, content_type: str) -> dict:
    """Validate, EXIF-strip, and upload a photo for a measurement date.

    If no Hevy entry exists for the date, creates an empty one first (Hevy
    requires a measurement row before accepting an image). Returns the updated
    measurement dict with picture_url populated.

    Raises:
        PhysiqueServiceError: unsupported content type or image exceeds 10 MB.
        PhysiqueRateLimitError: Hevy returned 429 (100 uploads/day cap reached).
    """
    if content_type not in _ALLOWED_CONTENT_TYPES:
        raise PhysiqueServiceError(
            f"Unsupported image type '{content_type}'. Use JPEG, PNG, or WebP."
        )
    if len(image_bytes) > _MAX_PHOTO_BYTES:
        raise PhysiqueServiceError("Image exceeds the 10 MB limit.")

    cleaned = _strip_exif(image_bytes, content_type)

    with get_hevy_client(user_id) as client:
        if client.get_body_measurement(date) is None:
            client.create_body_measurement({"date": date})
        try:
            result = client.upload_body_measurement_image(date, cleaned, content_type)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                raise PhysiqueRateLimitError(
                    "You've reached Hevy's daily photo upload limit (100/day). Try again tomorrow."
                )
            raise

    picture_url = result.get("picture_url")
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, picture_url) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_id, date) DO UPDATE SET picture_url = EXCLUDED.picture_url, synced_at = NOW()",
            (user_id, date, picture_url),
        )
        conn.commit()

    rows = get_measurements(user_id, start=date, end=date)
    return rows[0] if rows else {"date": date, "picture_url": picture_url}


def refresh_photo_url(user_id: int, date: str) -> str:
    """Re-fetch picture_url from Hevy and update local cache. Returns the URL.

    Raises PhysiqueNotFoundError if no photo exists for the date.
    """
    with get_hevy_client(user_id) as client:
        m = client.get_body_measurement(date)
    if not m or not m.get("picture_url"):
        raise PhysiqueNotFoundError("No photo found for this date.")
    picture_url = m["picture_url"]
    with get_connection() as conn:
        conn.execute(
            "UPDATE hevy_body_measurements SET picture_url = %s, synced_at = NOW() "
            "WHERE user_id = %s AND date = %s",
            (picture_url, user_id, date),
        )
        conn.commit()
    return picture_url
