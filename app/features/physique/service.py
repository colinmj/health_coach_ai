"""Physique feature: logging and photo upload via the Hevy body measurements API."""

import io
import logging

from PIL import Image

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
    """Raised for user-facing validation failures (bad content type, oversized image)."""


def convert_to_metric(fields: dict, units: str) -> dict:
    """Convert incoming measurement values from display units to metric (kg, cm).

    Only processes keys that are in _MEASUREMENT_FIELDS; other keys are dropped.
    """
    if units == "metric":
        return {k: v for k, v in fields.items() if k in _MEASUREMENT_FIELDS}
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

    `fields` must already be in metric (kg, cm). Values not supplied remain at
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
            # Start from the full existing row, overlay only the supplied fields
            merged = {k: existing.get(k) for k in _MEASUREMENT_FIELDS}
            for k, v in fields.items():
                if k in _MEASUREMENT_FIELDS:
                    merged[k] = v
            payload = {"date": date, **merged}
            client.update_body_measurement(date, payload)
            local_fields = merged

    with get_connection() as conn:
        _upsert_local(conn, user_id, date, local_fields)
        conn.commit()

    rows = get_measurements(user_id, start=date, end=date)
    return rows[0] if rows else {"date": date, **local_fields}


def _strip_exif(image_bytes: bytes, content_type: str) -> bytes:
    """Re-encode image without EXIF or other metadata."""
    with Image.open(io.BytesIO(image_bytes)) as src:
        # JPEG doesn't support alpha or palette; convert to RGB first so the
        # source mode and the bytes we pass to frombytes are always consistent.
        if content_type == "image/jpeg" and src.mode not in ("RGB", "L", "CMYK"):
            img: Image.Image = src.convert("RGB")
        else:
            img = src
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
        result = client.upload_body_measurement_image(date, cleaned, content_type)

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
