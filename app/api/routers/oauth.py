"""OAuth2 flow endpoints for Whoop and Withings.

Flow:
  1. Frontend calls GET /oauth/{provider}/start (authenticated) → returns { url }
  2. Frontend redirects browser to url
  3. Provider redirects to GET /oauth/{provider}/callback
  4. Tokens are stored in user_integrations; browser is sent to FRONTEND_URL
"""

import os
import secrets
import urllib.parse
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from jose import JWTError, jwt

from api.auth import get_current_user_id
from db.connection import get_connection
from services.encryption import encrypt_token

router = APIRouter(prefix="/oauth", tags=["oauth"])

_PROVIDERS: dict[str, dict] = {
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


def _oauth_secret() -> str:
    s = os.environ.get("OAUTH_STATE_SECRET")
    if not s:
        raise RuntimeError("OAUTH_STATE_SECRET is not set in .env")
    return s


_STATE_ALGORITHM = "HS256"


def _make_state(user_id: int) -> str:
    payload = {
        "sub": str(user_id),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        "nonce": secrets.token_hex(8),
    }
    return jwt.encode(payload, _oauth_secret(), algorithm=_STATE_ALGORITHM)


def _verify_state(state: str) -> int:
    try:
        payload = jwt.decode(state, _oauth_secret(), algorithms=[_STATE_ALGORITHM])
        return int(payload["sub"])
    except (JWTError, ValueError, KeyError):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")


def _exchange_tokens(provider: str, code: str) -> dict:
    cfg = _PROVIDERS[provider]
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
            raise HTTPException(status_code=400, detail=f"Withings token error: {body}")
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


@router.get("/{provider}/start")
def oauth_start(provider: str, user_id: int = Depends(get_current_user_id)) -> dict:
    """Return the provider auth URL. Frontend redirects the browser to it."""
    if provider not in _PROVIDERS:
        raise HTTPException(status_code=404, detail="Unknown provider")

    cfg = _PROVIDERS[provider]
    params = {
        "client_id": os.environ[cfg["client_id_env"]],
        "redirect_uri": os.environ[cfg["redirect_uri_env"]],
        "response_type": "code",
        "state": _make_state(user_id),
    }
    if cfg.get("scopes"):
        params["scope"] = cfg["scopes"]
    return {"url": f"{cfg['auth_url']}?{urllib.parse.urlencode(params)}"}


@router.get("/{provider}/callback")
def oauth_callback(provider: str, code: str, state: str):
    """Receive the OAuth callback, store tokens, redirect to frontend."""
    if provider not in _PROVIDERS:
        raise HTTPException(status_code=404, detail="Unknown provider")

    user_id = _verify_state(state)
    tokens = _exchange_tokens(provider, code)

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
        conn.commit()

    frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:5173")
    return RedirectResponse(f"{frontend_url}/onboarding?connected={provider}")
