"""User profile reads and writes for the /profile API."""

from db.connection import get_connection

_PROFILE_COLUMNS = (
    "email, name, date_of_birth, sex, height_cm, units, training_iq, "
    "injuries, health_conditions, workout_source"
)
# Columns a client may change. Keys outside this set are rejected, which is what
# keeps the f-string SET clause below safe.
UPDATABLE_FIELDS = frozenset({
    "name", "date_of_birth", "sex", "height_cm", "units",
    "training_iq", "injuries", "health_conditions",
})


def get_profile(user_id: int) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            f"SELECT {_PROFILE_COLUMNS} FROM users WHERE id = %s",
            (user_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def get_units(user_id: int) -> str:
    """The user's units preference ('metric' if unset or unknown user)."""
    with get_connection() as conn:
        row = conn.execute("SELECT units FROM users WHERE id = %s", (user_id,)).fetchone()
    return row["units"] if row else "metric"


def update_profile(user_id: int, updates: dict) -> bool:
    """Write the given fields (None values skipped; '' is written, so text can be cleared).

    Returns False if there was nothing to write.
    """
    unknown = set(updates) - UPDATABLE_FIELDS
    if unknown:
        raise ValueError(f"Not updatable: {sorted(unknown)}")
    fields = {k: v for k, v in updates.items() if v is not None}
    if not fields:
        return False

    set_clause = ", ".join(f"{k} = %s" for k in fields)
    values = list(fields.values()) + [user_id]
    with get_connection() as conn:
        conn.execute(
            f"UPDATE users SET {set_clause}, updated_at = NOW() WHERE id = %s",  # noqa: S608
            values,
        )
        conn.commit()
    return True
