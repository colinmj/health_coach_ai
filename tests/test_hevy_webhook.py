"""Tests for the Hevy webhook endpoint and background handler."""

import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

_SECRET = "test-hevy-secret"
_SECRET_ENV = {"HEVY_CLIENT_SECRET": _SECRET}

_HEVY_USER_ID = "hevy-uid-webhook"
_WORKOUT_ID = "wh-001"

_FAKE_WORKOUT = {
    "id": _WORKOUT_ID,
    "title": "Webhook Workout",
    "start_time": "2024-02-01T10:00:00",
    "end_time":   "2024-02-01T11:00:00",
    "exercises": [],
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _signed_body(payload: dict, secret: str = _SECRET) -> tuple[bytes, str]:
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, sig


def _post(client: TestClient, payload: dict, secret: str = _SECRET,
          sig_override: str | None = None) -> ...:
    body, sig = _signed_body(payload, secret)
    headers = {"Content-Type": "application/json", "Hevy-Signature": sig_override or sig}
    return client.post("/webhooks/hevy", content=body, headers=headers)


def _workout_payload(workout_id: str = _WORKOUT_ID, user_id: str = _HEVY_USER_ID) -> dict:
    return {"type": "workout.created", "workoutId": workout_id, "userId": user_id}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def web(db):
    """TestClient backed by the test DB; commits are no-ops so ROLLBACK works."""
    from api.main import app

    # Seed a Hevy integration row for the test user
    db.execute(
        "INSERT INTO user_integrations (user_id, source, auth_type, access_token, external_user_id) "
        "VALUES (%s, 'hevy', 'oauth', 'enc-tok', %s) "
        "ON CONFLICT (user_id, source) DO UPDATE SET "
        "    auth_type = 'oauth', access_token = 'enc-tok', "
        "    external_user_id = EXCLUDED.external_user_id",
        (db._test_ids["user_id"], _HEVY_USER_ID),
    )

    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    # Return a workout whose id matches the requested workout_id
    mock_client.get_workout.side_effect = lambda wid: {**_FAKE_WORKOUT, "id": wid}

    with (
        patch.dict(os.environ, _SECRET_ENV),
        patch("integrations.hevy.webhook.get_hevy_client", return_value=mock_client),
        patch.object(db, "commit"),
        TestClient(app, raise_server_exceptions=False) as client,
    ):
        yield client, db


# ---------------------------------------------------------------------------
# 1. Valid signature → 200, workout upserted
# ---------------------------------------------------------------------------

class TestValidWebhook:
    def test_returns_200_and_upserts_workout(self, web):
        client, db = web
        resp = _post(client, _workout_payload())

        assert resp.status_code == 200

        row = db.execute(
            "SELECT title FROM hevy_workouts WHERE user_id = %s AND hevy_id = %s",
            (db._test_ids["user_id"], _WORKOUT_ID),
        ).fetchone()
        assert row is not None
        assert row["title"] == "Webhook Workout"


# ---------------------------------------------------------------------------
# 2. Bad signature → 401, nothing written
# ---------------------------------------------------------------------------

class TestBadSignature:
    def test_bad_signature_returns_401(self, web):
        client, db = web
        resp = _post(client, _workout_payload(), sig_override="sha256=deadbeef" + "00" * 28)

        assert resp.status_code == 401

        row = db.execute(
            "SELECT id FROM hevy_workouts WHERE user_id = %s AND hevy_id = %s",
            (db._test_ids["user_id"], _WORKOUT_ID),
        ).fetchone()
        assert row is None

    def test_missing_signature_returns_401(self, web):
        client, db = web
        body = json.dumps(_workout_payload()).encode()
        resp = client.post(
            "/webhooks/hevy",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# 3. Same event twice → processed once (idempotency)
# ---------------------------------------------------------------------------

class TestIdempotency:
    def test_same_event_processed_once(self, web):
        client, db = web
        payload = _workout_payload(workout_id="wh-idem")

        _post(client, payload)
        _post(client, payload)

        rows = db.execute(
            "SELECT COUNT(*) AS cnt FROM hevy_workouts "
            "WHERE user_id = %s AND hevy_id = 'wh-idem'",
            (db._test_ids["user_id"],),
        ).fetchone()
        assert rows["cnt"] == 1

        idem_rows = db.execute(
            "SELECT COUNT(*) AS cnt FROM processed_webhooks "
            "WHERE workout_id = 'wh-idem' AND event_type = 'workout.created'"
        ).fetchone()
        assert idem_rows["cnt"] == 1


# ---------------------------------------------------------------------------
# 4. Unknown userId → 200, nothing written
# ---------------------------------------------------------------------------

class TestUnknownUser:
    def test_unknown_user_returns_200(self, web):
        client, db = web
        payload = _workout_payload(user_id="hevy-nobody")
        resp = _post(client, payload)

        assert resp.status_code == 200

        row = db.execute(
            "SELECT id FROM hevy_workouts WHERE user_id = %s AND hevy_id = %s",
            (db._test_ids["user_id"], _WORKOUT_ID),
        ).fetchone()
        assert row is None


# ---------------------------------------------------------------------------
# 5. Unknown event type → 200
# ---------------------------------------------------------------------------

class TestUnknownEventType:
    def test_unknown_event_type_returns_200(self, web):
        client, db = web
        body, sig = _signed_body(
            {"type": "workout.deleted", "workoutId": _WORKOUT_ID, "userId": _HEVY_USER_ID}
        )
        resp = client.post(
            "/webhooks/hevy",
            content=body,
            headers={"Content-Type": "application/json", "Hevy-Signature": sig},
        )
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 6. Handler raises → still 200; claim row deleted so retry can succeed
# ---------------------------------------------------------------------------

class TestHandlerRaises:
    def test_handler_exception_still_returns_200(self, web):
        client, db = web

        with patch(
            "integrations.hevy.webhook.upsert_single_workout",
            side_effect=RuntimeError("DB exploded"),
        ):
            resp = _post(client, _workout_payload(workout_id="wh-err"))

        assert resp.status_code == 200

    def test_exception_after_claim_deletes_claim_row(self, web):
        """If processing fails after claiming, the claim is removed so a retry can proceed."""
        client, db = web

        with patch(
            "integrations.hevy.webhook.upsert_single_workout",
            side_effect=RuntimeError("transient failure"),
        ):
            _post(client, _workout_payload(workout_id="wh-retry"))

        row = db.execute(
            "SELECT workout_id FROM processed_webhooks "
            "WHERE workout_id = 'wh-retry' AND event_type = 'workout.created'"
        ).fetchone()
        assert row is None

    def test_second_delivery_succeeds_after_failed_first(self, web):
        """After the claim is released, a duplicate delivery processes the workout."""
        client, db = web
        user_id = db._test_ids["user_id"]

        with patch(
            "integrations.hevy.webhook.upsert_single_workout",
            side_effect=RuntimeError("first attempt fails"),
        ):
            _post(client, _workout_payload(workout_id="wh-retry2"))

        # Second delivery — upsert now works normally (mock is gone)
        _post(client, _workout_payload(workout_id="wh-retry2"))

        row = db.execute(
            "SELECT title FROM hevy_workouts WHERE user_id = %s AND hevy_id = 'wh-retry2'",
            (user_id,),
        ).fetchone()
        assert row is not None
        assert row["title"] == "Webhook Workout"


# ---------------------------------------------------------------------------
# 7. Concurrent upsert same hevy_id → one row
# ---------------------------------------------------------------------------

class TestConcurrentUpsert:
    def test_double_upsert_produces_one_row(self, db):
        """upsert_single_workout is safe to call twice for the same workout."""
        from integrations.hevy.sync import upsert_single_workout

        user_id = db._test_ids["user_id"]
        workout = {
            "id": "wh-concurrent",
            "title": "Concurrent Workout",
            "start_time": "2024-02-02T09:00:00",
            "end_time":   "2024-02-02T10:00:00",
            "exercises": [],
        }

        with patch.object(db, "commit"):
            upsert_single_workout(user_id, workout)
            upsert_single_workout(user_id, workout)

        rows = db.execute(
            "SELECT COUNT(*) AS cnt FROM hevy_workouts "
            "WHERE user_id = %s AND hevy_id = 'wh-concurrent'",
            (user_id,),
        ).fetchone()
        assert rows["cnt"] == 1


# ---------------------------------------------------------------------------
# 8. last_synced_at unchanged after webhook
# ---------------------------------------------------------------------------

class TestLastSyncedAtPreserved:
    def test_last_synced_at_unchanged_after_webhook(self, web):
        """Webhook handler must not advance the incremental sync cursor."""
        client, db = web
        user_id = db._test_ids["user_id"]
        sentinel = datetime(2024, 1, 15, tzinfo=timezone.utc)

        db.execute(
            "UPDATE user_integrations SET last_synced_at = %s "
            "WHERE user_id = %s AND source = 'hevy'",
            (sentinel, user_id),
        )

        _post(client, _workout_payload(workout_id="wh-ts"))

        row = db.execute(
            "SELECT last_synced_at FROM user_integrations "
            "WHERE user_id = %s AND source = 'hevy'",
            (user_id,),
        ).fetchone()
        assert row is not None
        # Row factory serialises datetimes to ISO strings
        ts_raw = row["last_synced_at"]
        ts = datetime.fromisoformat(ts_raw) if isinstance(ts_raw, str) else ts_raw
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        assert ts == sentinel
