"""Background handler for Hevy webhook events."""

import logging

from db.connection import get_connection
from db.context import set_current_user_id
from integrations.hevy.client import HevyReauthRequired, get_hevy_client
from integrations.hevy.sync import upsert_single_workout

logger = logging.getLogger(__name__)


def _delete_claim(workout_id: str) -> None:
    """Remove an idempotency claim so a retry or duplicate delivery can re-process it."""
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM processed_webhooks WHERE workout_id = %s AND event_type = 'workout.created'",
            (workout_id,),
        )
        conn.commit()


def handle_workout_created(hevy_user_id: str, workout_id: str) -> None:
    # 1. Idempotency: claim this event; skip silently if already processed
    with get_connection() as conn:
        row = conn.execute(
            "INSERT INTO processed_webhooks (workout_id, event_type) "
            "VALUES (%s, 'workout.created') ON CONFLICT DO NOTHING RETURNING workout_id",
            (workout_id,),
        ).fetchone()
        conn.commit()

    if row is None:
        logger.debug("handle_workout_created: already processed workout_id=%s", workout_id)
        return

    # 2. Resolve the app user_id from Hevy's userId
    # Unknown user: keep the claim (there is nothing to retry — the user will never exist)
    with get_connection() as conn:
        user_row = conn.execute(
            "SELECT user_id FROM user_integrations "
            "WHERE source = 'hevy' AND external_user_id = %s",
            (hevy_user_id,),
        ).fetchone()

    if not user_row:
        logger.info("handle_workout_created: no user for hevy_user_id=%s", hevy_user_id)
        return

    user_id: int = user_row["user_id"]

    # 3. Set ContextVar so any tool calls inside this handler are scoped to this user
    set_current_user_id(user_id)

    # 4. Fetch the workout directly from Hevy (never trust payload data)
    # HevyReauthRequired: keep the claim — retrying won't help until the user reconnects
    try:
        with get_hevy_client(user_id) as client:
            workout = client.get_workout(workout_id)
    except HevyReauthRequired:
        with get_connection() as conn:
            conn.execute(
                "UPDATE user_integrations SET needs_reauth = TRUE "
                "WHERE user_id = %s AND source = 'hevy'",
                (user_id,),
            )
            conn.commit()
        logger.warning(
            "handle_workout_created: Hevy reauth required for user_id=%d", user_id
        )
        return
    except Exception:
        _delete_claim(workout_id)
        raise

    # 5. Upsert — do NOT call update_last_synced_at; the webhook must not advance
    #    the incremental sync cursor, or missed webhooks would never be backfilled.
    try:
        upsert_single_workout(user_id, workout)
    except Exception:
        _delete_claim(workout_id)
        raise

    logger.info(
        "handle_workout_created: upserted workout_id=%s for user_id=%d", workout_id, user_id
    )
