"""Orchestrates per-user syncs and imports, and reports their status."""

from db.connection import get_connection
from db.context import set_current_user_id
from integrations.catalog import SOURCE_META
from integrations.credentials import mark_synced, needs_sync
from integrations.cronometer.sync import auto_sync_csv
from integrations.hevy.sync import sync_workouts
from integrations.whoop.sync import sync_whoop
from integrations.withings.sync import sync_withings
# DISABLED: from integrations.oura.sync import sync_oura

# Sources pulled from provider APIs. Cronometer is upload-only.
_SYNC_HANDLERS = {
    "hevy":     sync_workouts,
    "whoop":    sync_whoop,
    "withings": sync_withings,
    # DISABLED: "oura": sync_oura,
}


def run_pending_syncs(user_id: int) -> None:
    """Sync every connected API source that is past its throttle window.

    The sync handlers read the user from the request ContextVar, so set it here
    (this runs as a background task, outside the request's context).
    """
    set_current_user_id(user_id)

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT source FROM user_integrations
            WHERE user_id = %s AND auth_type IN ('oauth', 'api_key') AND is_active = TRUE
            """,
            (user_id,),
        ).fetchall()

    connected = {row["source"] for row in rows}

    for source, handler in _SYNC_HANDLERS.items():
        if source in connected and needs_sync(user_id, source):
            try:
                handler()
            except Exception as e:
                print(f"[sync] {source} failed: {e}")


def import_cronometer_csv(user_id: int, content: bytes) -> dict:
    """Import a Cronometer CSV (format auto-detected). Raises ValueError on bad input."""
    with get_connection() as conn:
        result = auto_sync_csv(content, user_id, conn)
        mark_synced(conn, user_id, "cronometer")
        conn.commit()
    return result


def get_sync_status(user_id: int) -> list[dict]:
    """Each of the user's integrations with sync state, label and data types."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT source, auth_type, last_synced_at, is_active,
                   (access_token IS NOT NULL) AS authorized,
                   needs_reauth
            FROM user_integrations
            WHERE user_id = %s
            ORDER BY source
            """,
            (user_id,),
        ).fetchall()

    result = []
    for row in rows:
        meta = SOURCE_META.get(row["source"], {})
        result.append({
            **dict(row),
            "data_types": meta.get("data_types", []),
            "label": meta.get("label", row["source"]),
        })
    return result
