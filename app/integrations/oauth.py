"""OAuth2 authorization-code flow for Hevy, Whoop and Withings.

State is a short-lived signed JWT carrying the user id, so the unauthenticated
callback can be tied back to the user who started the flow.
"""

import os
import secrets
import urllib.parse
from datetime import datetime, timedelta, timezone

import httpx
from jose import JWTError, jwt

from db.connection import get_connection
from integrations.credentials import update_workout_source
from services.encryption import encrypt_token


class InvalidOAuthState(Exception):
    """The state parameter is missing, tampered with, or expired."""


class OAuthTokenError(Exception):
    """The provider answered the token exchange with an error body."""


PROVIDERS: dict[str, dict] = {
    # DISABLED: "oura" — uncomment to re-enable
    # "oura": {
    #     "auth_url": "https://cloud.ouraring.com/oauth/authorize",
    #     "token_url": "https://api.ouraring.com/oauth/token",
    #     "scopes": "daily heartrate spo2 personal workout offline_access",
    #     "client_id_env": "OURA_CLIENT_ID",
    #     "client_secret_env": "OURA_CLIENT_SECRET",
    #     "redirect_uri_env": "OURA_REDIRECT_URI",
    # },
    "hevy": {
        "auth_url": "https://hevy.com/oauth/authorize",
        "token_url": "https://hevy.com/api/token",
        # no scopes key — Hevy takes no scope param
        "client_id_env": "HEVY_CLIENT_ID",
        "client_secret_env": "HEVY_CLIENT_SECRET",
        "redirect_uri_env": "HEVY_REDIRECT_URI",
    },
    "whoop": {
        "auth_url": "https://api.prod.whoop.com/oauth/oauth2/auth",
        "token_url": "https://api.prod.whoop.com/oauth/oauth2/token",
        "scopes": "offline read:cycles read:recovery read:sleep read:workout",
        "client_id_env": "WHOOP_CLIENT_ID",
        "client_secret_env": "WHOOP_CLIENT_SECRET",
        "redirect_uri_env": "WHOOP_REDIRECT_URI",
    },
    "withings": {
        "auth_url": "https://account.withings.com/oauth2_user/authorize2",
        "token_url": "https://wbsapi.withings.net/v2/oauth2",
        "scopes": "user.metrics",
        "client_id_env": "WITHINGS_CLIENT_ID",
        "client_secret_env": "WITHINGS_CLIENT_SECRET",
        "redirect_uri_env": "WITHINGS_REDIRECT_URI",
    },
}


def is_known_provider(provider: str) -> bool:
    return provider in PROVIDERS


def _oauth_secret() -> str:
    s = os.environ.get("OAUTH_STATE_SECRET")
    if not s:
        raise RuntimeError("OAUTH_STATE_SECRET is not set in .env")
    return s


_STATE_ALGORITHM = "HS256"


def make_state(user_id: int) -> str:
    payload = {
        "sub": str(user_id),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        "nonce": secrets.token_hex(8),
    }
    return jwt.encode(payload, _oauth_secret(), algorithm=_STATE_ALGORITHM)


def verify_state(state: str) -> int:
    """Return the user id in a valid state token; raise InvalidOAuthState otherwise."""
    try:
        payload = jwt.decode(state, _oauth_secret(), algorithms=[_STATE_ALGORITHM])
        return int(payload["sub"])
    except (JWTError, ValueError, KeyError) as exc:
        raise InvalidOAuthState() from exc


def build_authorize_url(provider: str, user_id: int) -> str:
    """The provider URL the browser should be sent to, with a fresh state for this user."""
    cfg = PROVIDERS[provider]
    params = {
        "client_id": os.environ[cfg["client_id_env"]],
        "redirect_uri": os.environ[cfg["redirect_uri_env"]],
        "response_type": "code",
        "state": make_state(user_id),
    }
    if cfg.get("scopes"):
        params["scope"] = cfg["scopes"]
    return f"{cfg['auth_url']}?{urllib.parse.urlencode(params)}"


def exchange_tokens(provider: str, code: str) -> dict:
    """Swap an authorization code for tokens. Raises OAuthTokenError on a Withings error body."""
    cfg = PROVIDERS[provider]
    client_id = os.environ[cfg["client_id_env"]]
    client_secret = os.environ[cfg["client_secret_env"]]
    redirect_uri = os.environ[cfg["redirect_uri_env"]]

    if provider == "withings":
        resp = httpx.post(cfg["token_url"], data={
            "action": "requesttoken",
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
        })
        resp.raise_for_status()
        body = resp.json()
        if body.get("status") != 0:
            raise OAuthTokenError(f"Withings token error: {body}")
        return body["body"]
    else:
        resp = httpx.post(cfg["token_url"], data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
        })
        resp.raise_for_status()
        return resp.json()


def store_oauth_tokens(user_id: int, provider: str, tokens: dict) -> None:
    """Encrypt and upsert the tokens; clears needs_reauth."""
    expires_at = None
    if "expires_in" in tokens:
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(tokens["expires_in"]))
    external_uid = tokens.get("user_id") or tokens.get("athlete_id") or tokens.get("sub")

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO user_integrations
                (user_id, source, auth_type, access_token, refresh_token, token_expires_at, external_user_id)
            VALUES (%s, %s, 'oauth', %s, %s, %s, %s)
            ON CONFLICT (user_id, source) DO UPDATE SET
                auth_type        = EXCLUDED.auth_type,
                access_token     = EXCLUDED.access_token,
                refresh_token    = EXCLUDED.refresh_token,
                token_expires_at = EXCLUDED.token_expires_at,
                external_user_id = EXCLUDED.external_user_id,
                needs_reauth     = FALSE
            """,
            (
                user_id, provider,
                encrypt_token(tokens["access_token"]),
                encrypt_token(tokens.get("refresh_token")),
                expires_at,
                str(external_uid) if external_uid is not None else None,
            ),
        )
        update_workout_source(conn, user_id)
        conn.commit()
