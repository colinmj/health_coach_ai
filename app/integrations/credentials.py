"""user_integrations / user_data_imports management: tokens, connect/disconnect,
data-source assignments, last_synced_at tracking and sync throttling."""

from datetime import datetime, timedelta, timezone

from db.connection import get_connection
from integrations.catalog import SOURCE_META
from services.encryption import decrypt_token, encrypt_token

SYNC_THROTTLE_MINUTES = 5


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def get_integration_tokens(user_id: int, source: str) -> tuple[str, str]:
    """Fetch and decrypt access_token and refresh_token from user_integrations."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT access_token, refresh_token FROM user_integrations WHERE user_id = %s AND source = %s",
            (user_id, source),
        ).fetchone()
    if not row or not row["access_token"]:
        raise RuntimeError(f"No credentials found for {source}. Connect via Settings.")
    return decrypt_token(row["access_token"]), decrypt_token(row["refresh_token"]) or ""


def save_integration_tokens(
    user_id: int,
    source: str,
    access_token: str,
    refresh_token: str,
    token_expires_at: datetime | None = None,
    external_user_id: str | None = None,
) -> None:
    """Encrypt and persist tokens back to user_integrations."""
    sets = ["access_token = %s", "refresh_token = %s"]
    params: list = [encrypt_token(access_token), encrypt_token(refresh_token)]
    if token_expires_at is not None:
        sets.append("token_expires_at = %s")
        params.append(token_expires_at)
    if external_user_id is not None:
        sets.append("external_user_id = %s")
        params.append(external_user_id)
    params.extend([user_id, source])
    with get_connection() as conn:
        conn.execute(
            f"UPDATE user_integrations SET {', '.join(sets)} WHERE user_id = %s AND source = %s",  # noqa: S608
            params,
        )
        conn.commit()


def get_active_source(user_id: int, data_type: str) -> str | None:
    """Return which source the user has selected for a data type, or None if unset."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT source FROM user_data_imports WHERE user_id = %s AND data_type = %s",
            (user_id, data_type),
        ).fetchone()
    return row["source"] if row else None


def get_last_synced_at(user_id: int, source: str) -> datetime | None:
    """Return the last successful sync time for a source, or None if never synced."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT last_synced_at FROM user_integrations WHERE user_id = %s AND source = %s",
            (user_id, source),
        ).fetchone()
    return _parse_dt(row["last_synced_at"]) if row else None


def update_last_synced_at(user_id: int, source: str) -> None:
    """Record a successful sync for a source."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE user_integrations SET last_synced_at = NOW() WHERE user_id = %s AND source = %s",
            (user_id, source),
        )
        conn.commit()


def needs_sync(user_id: int, source: str) -> bool:
    """Return True if this source has never synced or was last synced more than SYNC_THROTTLE_MINUTES ago."""
    last = get_last_synced_at(user_id, source)
    if last is None:
        return True
    return datetime.now(timezone.utc) - last > timedelta(minutes=SYNC_THROTTLE_MINUTES)


def mark_synced(conn, user_id: int, source: str) -> None:
    """Set last_synced_at on the caller's connection, so it commits with the import itself."""
    conn.execute(
        "UPDATE user_integrations SET last_synced_at=NOW() WHERE user_id=%s AND source=%s",
        (user_id, source),
    )


# ─── Connect / disconnect (the /integrations API) ─────────────────────────────

def update_workout_source(conn, user_id: int) -> None:
    """Recompute and persist workout_source from active workout integrations."""
    row = conn.execute(
        """
        SELECT source FROM user_integrations
        WHERE user_id = %s AND source IN ('hevy', 'strong') AND is_active = TRUE
        ORDER BY CASE source WHEN 'hevy' THEN 1 WHEN 'strong' THEN 2 END
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    source = row["source"] if row else "manual"
    conn.execute("UPDATE users SET workout_source = %s WHERE id = %s", (source, user_id))


def activate_integrations(user_id: int, sources: list[str], credentials: dict[str, str]) -> int:
    """Upsert a user_integrations row per known source. Unknown sources are ignored.

    Returns how many were created or updated.
    """
    valid = [s for s in sources if s in SOURCE_META]
    if not valid:
        return 0

    with get_connection() as conn:
        for source in valid:
            conn.execute(
                """
                INSERT INTO user_integrations (user_id, source, auth_type, access_token)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (user_id, source) DO UPDATE SET
                    auth_type    = EXCLUDED.auth_type,
                    access_token = COALESCE(EXCLUDED.access_token, user_integrations.access_token)
                """,
                (user_id, source, SOURCE_META[source]["auth_type"], credentials.get(source)),
            )
        update_workout_source(conn, user_id)
        conn.commit()
    return len(valid)


def delete_integration(user_id: int, source: str) -> None:
    """Disconnect a source and drop any data-type assignments pointing at it."""
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM user_integrations WHERE user_id = %s AND source = %s",
            (user_id, source),
        )
        conn.execute(
            "DELETE FROM user_data_imports WHERE user_id = %s AND source = %s",
            (user_id, source),
        )
        update_workout_source(conn, user_id)
        conn.commit()


def save_data_imports(user_id: int, assignments: dict[str, str]) -> int:
    """Upsert {data_type: source} choices. Returns how many were saved."""
    if not assignments:
        return 0
    with get_connection() as conn:
        for data_type, source in assignments.items():
            conn.execute(
                """
                INSERT INTO user_data_imports (user_id, data_type, source)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id, data_type) DO UPDATE SET
                    source     = EXCLUDED.source,
                    updated_at = NOW()
                """,
                (user_id, data_type, source),
            )
        conn.commit()
    return len(assignments)


def get_data_imports(user_id: int) -> dict[str, str]:
    """{data_type: source} for the user."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT data_type, source FROM user_data_imports WHERE user_id = %s",
            (user_id,),
        ).fetchall()
    return {row["data_type"]: row["source"] for row in rows}
