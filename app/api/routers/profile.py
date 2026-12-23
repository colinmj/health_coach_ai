from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator

from api.auth import get_current_user_id
from db.connection import get_connection

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("/")
def get_profile(user_id: int = Depends(get_current_user_id)) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT email, name, date_of_birth, sex, height_cm, units, training_iq, injuries, health_conditions, workout_source FROM users WHERE id = %s",
            (user_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    return dict(row)


_VALID_TRAINING_IQ = {"beginner", "novice", "intermediate", "advanced", "elite"}
_MIN_HEIGHT_CM = 100.0
_MAX_HEIGHT_CM = 250.0


class ProfileUpdate(BaseModel):
    name: str | None = None
    date_of_birth: str | None = None
    sex: str | None = None
    height_cm: float | None = None
    units: str | None = None
    training_iq: str | None = None
    injuries: str | None = None
    health_conditions: str | None = None

    @field_validator("training_iq")
    @classmethod
    def validate_training_iq(cls, v: str | None) -> str | None:
        if v is not None and v not in _VALID_TRAINING_IQ:
            raise ValueError(f"training_iq must be one of {sorted(_VALID_TRAINING_IQ)}")
        return v

    @field_validator("height_cm")
    @classmethod
    def validate_height_cm(cls, v: float | None) -> float | None:
        # Height is always stored in cm; the UI converts ft/in. A value under 100 is
        # almost certainly inches sent as cm, which is how bad data got in before.
        if v is not None and not (_MIN_HEIGHT_CM <= v <= _MAX_HEIGHT_CM):
            raise ValueError(
                f"height_cm must be between {_MIN_HEIGHT_CM:g} and {_MAX_HEIGHT_CM:g} cm "
                "(convert feet/inches to cm before sending)"
            )
        return v


@router.patch("/")
def update_profile(
    body: ProfileUpdate,
    user_id: int = Depends(get_current_user_id),
) -> dict:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        return {"updated": False}

    set_clause = ", ".join(f"{k} = %s" for k in updates)
    values = list(updates.values()) + [user_id]

    with get_connection() as conn:
        conn.execute(
            f"UPDATE users SET {set_clause}, updated_at = NOW() WHERE id = %s",  # noqa: S608
            values,
        )
        conn.commit()
    return {"updated": True}
