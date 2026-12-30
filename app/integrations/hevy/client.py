"""Hevy API client.

Docs: https://developers.hevy.com/docs (spec: https://developers.hevy.com/openapi.json)
Auth: Authorization: Bearer (OAuth only)
Workouts are returned newest-first by default.
"""

import os
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Iterator

import httpx

from db.connection import get_connection
from services.encryption import decrypt_token, encrypt_token

_BASE_URL = "https://api.hevyapp.com"
_PAGE_SIZE = 10

# Seven Hevy circumference fields that lack a _cm suffix in the API.
# Our DB uses *_cm for all length fields; convert back when writing to Hevy.
_TO_HEVY_NAMES: dict[str, str] = {
    "abdomen_cm": "abdomen",
    "waist_cm": "waist",
    "hips_cm": "hips",
    "left_thigh_cm": "left_thigh",
    "right_thigh_cm": "right_thigh",
    "left_calf_cm": "left_calf",
    "right_calf_cm": "right_calf",
}

# Fields that exist in our DB but must be omitted from POST/PUT payloads.
_SKIP_ON_WRITE: frozenset[str] = frozenset({"id", "user_id", "synced_at", "picture_url"})


def _to_hevy_body(fields: dict) -> dict:
    """Convert our column names to Hevy API field names for POST/PUT request bodies."""
    return {_TO_HEVY_NAMES.get(k, k): v for k, v in fields.items() if k not in _SKIP_ON_WRITE}


class HevyReauthRequired(Exception):
    """Raised when a Hevy OAuth token cannot be refreshed and the user must reconnect."""


class HevyClient:
    def __init__(
        self,
        *,
        access_token: str,
        on_unauthorized: Callable[[str], str] | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=_BASE_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30.0,
        )
        self._on_unauthorized = on_unauthorized

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        resp = self._client.request(method, path, **kwargs)
        if resp.status_code == 401 and self._on_unauthorized is not None:
            failed = self._client.headers.get("Authorization", "").removeprefix("Bearer ")
            new_token = self._on_unauthorized(failed)
            self._client.headers["Authorization"] = f"Bearer {new_token}"
            resp = self._client.request(method, path, **kwargs)
            if resp.status_code == 401:
                raise HevyReauthRequired("Hevy access token is invalid even after refresh — please reconnect.")
        resp.raise_for_status()
        return resp

    def iter_workouts(self, page_size: int = _PAGE_SIZE) -> Iterator[dict]:
        """Yield all workouts, paginating automatically (newest-first)."""
        page = 1
        while True:
            resp = self._request("GET", "/v1/workouts", params={"page": page, "pageSize": page_size})
            data = resp.json()
            yield from data.get("workouts", [])
            if page >= data.get("page_count", 1):
                break
            page += 1

    def iter_exercise_templates(self) -> Iterator[dict]:
        """Yield every exercise template on the account (built-in + custom)."""
        page = 1
        while True:
            resp = self._request("GET", "/v1/exercise_templates", params={"page": page, "pageSize": 100})
            data = resp.json()
            yield from data.get("exercise_templates", [])
            if page >= data.get("page_count", 1):
                break
            page += 1

    def create_workout(self, workout: dict) -> dict:
        """POST a completed workout. Returns the created workout object."""
        resp = self._request("POST", "/v1/workouts", json={"workout": workout})
        created = resp.json().get("workout")
        if isinstance(created, list):
            created = created[0] if created else None
        if not created or "id" not in created:
            raise ValueError(f"Unexpected Hevy create-workout response: {resp.text[:500]}")
        return created

    def get_workout(self, workout_id: str) -> dict:
        """Fetch a single workout by ID."""
        resp = self._request("GET", f"/v1/workouts/{workout_id}")
        return resp.json().get("workout", {})

    def get_routines(self) -> list[dict]:
        """Return all routines for this account, paginated."""
        routines: list[dict] = []
        page = 1
        while True:
            resp = self._request("GET", "/v1/routines", params={"page": page, "pageSize": _PAGE_SIZE})
            data = resp.json()
            routines.extend(data.get("routines", []))
            if page >= data.get("page_count", 1):
                break
            page += 1
        return routines

    def create_routine_folder(self, title: str) -> dict:
        """Create a routine folder. Returns the created folder dict."""
        resp = self._request("POST", "/v1/routine_folders", json={"routine_folder": {"title": title}})
        return resp.json().get("routine_folder", {})

    def create_routine(
        self,
        title: str,
        notes: str = "",
        folder_id: int | None = None,
        exercises: list[dict] | None = None,
    ) -> dict:
        """POST a new routine to Hevy."""
        body = {
            "routine": {
                "title": title,
                "notes": notes,
                "folder_id": folder_id,
                "exercises": exercises or [],
            }
        }
        resp = self._request("POST", "/v1/routines", json=body)
        return resp.json().get("routine", {})

    def iter_body_measurements(self, page_size: int = 10) -> Iterator[dict]:
        """Yield all body measurements, paginating automatically.

        A 404 on page 1 is treated as "no measurements yet" rather than an error.
        """
        page = 1
        while True:
            try:
                resp = self._request(
                    "GET", "/v1/body_measurements", params={"page": page, "pageSize": page_size}
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404 and page == 1:
                    return
                raise
            data = resp.json()
            yield from data.get("body_measurements", [])
            if page >= data.get("page_count", 1):
                break
            page += 1

    def get_body_measurement(self, date: str) -> dict | None:
        """Return a single measurement by date (YYYY-MM-DD), or None if not found."""
        try:
            resp = self._request("GET", f"/v1/body_measurements/{date}")
            return resp.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise

    def create_body_measurement(self, fields: dict) -> None:
        """POST /v1/body_measurements. Returns 201 with empty body."""
        self._request("POST", "/v1/body_measurements", json=_to_hevy_body(fields))

    def update_body_measurement(self, date: str, fields: dict) -> None:
        """PUT /v1/body_measurements/{date}. All fields are overwritten; omitted → null."""
        self._request("PUT", f"/v1/body_measurements/{date}", json=_to_hevy_body(fields))

    def upload_body_measurement_image(
        self, date: str, image_bytes: bytes, content_type: str
    ) -> dict:
        """PUT /v1/body_measurements/{date}/image as raw binary.

        Returns the full updated BodyMeasurement object including picture_url.
        Allowed: image/jpeg, image/png, image/webp. Max 10 MB / 50 MP.
        """
        resp = self._request(
            "PUT",
            f"/v1/body_measurements/{date}/image",
            content=image_bytes,
            headers={"Content-Type": content_type},
        )
        return resp.json()

    def __enter__(self) -> "HevyClient":
        return self

    def __exit__(self, *_) -> None:
        self._client.close()


def _needs_refresh(token_expires_at: "datetime | str | None") -> bool:
    if not token_expires_at:
        return False
    if isinstance(token_expires_at, str):
        token_expires_at = datetime.fromisoformat(token_expires_at)
    if token_expires_at.tzinfo is None:
        token_expires_at = token_expires_at.replace(tzinfo=timezone.utc)
    return (token_expires_at - datetime.now(timezone.utc)).total_seconds() < 300


def _refresh_hevy_token(user_id: int, refresh_token_hint: str, *, failed_token: str | None = None) -> str:
    """Refresh Hevy OAuth token with SELECT FOR UPDATE to prevent concurrent double-refresh.

    failed_token: set on the 401 path — the rejected bearer token. Skip refresh if the DB
    already holds a different token (another process already refreshed). When None (proactive
    path), skip only if the token is no longer near expiry.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT access_token, refresh_token, token_expires_at "
            "FROM user_integrations WHERE user_id = %s AND source = 'hevy' FOR UPDATE",
            (user_id,),
        ).fetchone()

        if not row:
            raise RuntimeError("Hevy integration not found")

        current_access = decrypt_token(row["access_token"])

        if failed_token is None:
            # Proactive path: skip if another process already refreshed (expiry receded)
            if not _needs_refresh(row["token_expires_at"]):
                return current_access
        else:
            # 401 path: skip if the token in DB already differs from what was rejected
            if current_access != failed_token:
                return current_access

        refresh_token = decrypt_token(row["refresh_token"]) or refresh_token_hint

        try:
            token_resp = httpx.post(
                "https://hevy.com/api/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": os.environ["HEVY_CLIENT_ID"],
                    "client_secret": os.environ["HEVY_CLIENT_SECRET"],
                },
            )
            token_resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (400, 401):
                conn.execute(
                    "UPDATE user_integrations SET needs_reauth = TRUE "
                    "WHERE user_id = %s AND source = 'hevy'",
                    (user_id,),
                )
                conn.commit()
                raise HevyReauthRequired(
                    "Hevy token refresh failed — please reconnect your account."
                ) from exc
            raise

        tokens = token_resp.json()
        new_access = tokens["access_token"]
        new_refresh = tokens.get("refresh_token", refresh_token)
        expires_at = None
        if "expires_in" in tokens:
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(tokens["expires_in"]))

        conn.execute(
            "UPDATE user_integrations "
            "SET access_token = %s, refresh_token = %s, token_expires_at = %s, needs_reauth = FALSE "
            "WHERE user_id = %s AND source = 'hevy'",
            (encrypt_token(new_access), encrypt_token(new_refresh), expires_at, user_id),
        )
        conn.commit()

    return new_access


def get_hevy_client(user_id: int) -> HevyClient:
    """Return a HevyClient for user_id, refreshing the OAuth token if it expires within 5 minutes."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT access_token, refresh_token, token_expires_at "
            "FROM user_integrations WHERE user_id = %s AND source = 'hevy'",
            (user_id,),
        ).fetchone()

    if not row or not row["access_token"]:
        raise RuntimeError("No Hevy credentials found. Connect via Settings.")

    access_token = decrypt_token(row["access_token"])
    refresh_token = decrypt_token(row["refresh_token"])

    if _needs_refresh(row["token_expires_at"]):
        access_token = _refresh_hevy_token(user_id, refresh_token)

    def _on_unauth(failed: str) -> str:
        with get_connection() as c:
            r = c.execute(
                "SELECT refresh_token FROM user_integrations WHERE user_id = %s AND source = 'hevy'",
                (user_id,),
            ).fetchone()
        return _refresh_hevy_token(user_id, decrypt_token(r["refresh_token"]), failed_token=failed)

    return HevyClient(access_token=access_token, on_unauthorized=_on_unauth)
