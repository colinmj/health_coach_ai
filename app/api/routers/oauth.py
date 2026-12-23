"""OAuth2 flow endpoints for Hevy, Whoop and Withings.

Flow:
  1. Frontend calls GET /oauth/{provider}/start (authenticated) → returns { url }
  2. Frontend redirects browser to url
  3. Provider redirects to GET /oauth/{provider}/callback
  4. Tokens are stored in user_integrations; browser is sent to FRONTEND_URL
"""

import os

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse

from api.auth import get_current_user_id
from integrations import oauth as oauth_service

router = APIRouter(prefix="/oauth", tags=["oauth"])


@router.get("/{provider}/start")
def oauth_start(provider: str, user_id: int = Depends(get_current_user_id)) -> dict:
    """Return the provider auth URL. Frontend redirects the browser to it."""
    if not oauth_service.is_known_provider(provider):
        raise HTTPException(status_code=404, detail="Unknown provider")
    return {"url": oauth_service.build_authorize_url(provider, user_id)}


@router.get("/{provider}/callback")
def oauth_callback(provider: str, code: str, state: str):
    """Receive the OAuth callback, store tokens, redirect to frontend."""
    if not oauth_service.is_known_provider(provider):
        raise HTTPException(status_code=404, detail="Unknown provider")

    try:
        user_id = oauth_service.verify_state(state)
    except oauth_service.InvalidOAuthState:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")

    try:
        tokens = oauth_service.exchange_tokens(provider, code)
    except oauth_service.OAuthTokenError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    oauth_service.store_oauth_tokens(user_id, provider, tokens)

    frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:5173")
    return RedirectResponse(f"{frontend_url}/onboarding?connected={provider}")
