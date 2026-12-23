"""Hevy webhook receiver.

Hevy POSTs JSON to /webhooks/hevy with header:
  Hevy-Signature: sha256=<hex HMAC-SHA256 of raw body, keyed with HEVY_CLIENT_SECRET>

Must return exactly 200 within 5 s; any other status triggers retries and
eventually removes the webhook URL from Hevy's config.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import Response

from integrations.hevy.webhook import handle_workout_created

logger = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"])


def _verify_signature(body: bytes, header: str) -> bool:
    secret = os.environ.get("HEVY_CLIENT_SECRET", "")
    if not secret or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


@router.post("/webhooks/hevy")
async def hevy_webhook(request: Request, background_tasks: BackgroundTasks) -> Response:
    body = await request.body()
    sig = request.headers.get("Hevy-Signature", "")

    if not _verify_signature(body, sig):
        return Response(status_code=401)

    try:
        payload = json.loads(body)
        event_type = payload.get("type")
        workout_id = payload.get("workoutId")
        hevy_user_id = payload.get("userId")
    except Exception:
        logger.warning("hevy_webhook: failed to parse body")
        return Response(status_code=200)

    if event_type == "workout.created":
        async def _run() -> None:
            try:
                handle_workout_created(hevy_user_id, workout_id)
            except Exception:
                logger.exception(
                    "hevy_webhook: handler raised for workout_id=%s", workout_id
                )

        background_tasks.add_task(_run)
    else:
        logger.info("hevy_webhook: unknown event type=%s", event_type)

    return Response(status_code=200)
