"""OAuth helpers (integrations/oauth.py) and the router's error mapping."""

import os
import urllib.parse
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from api.routers.oauth import oauth_callback
from integrations import oauth

_ENV = {
    "OAUTH_STATE_SECRET": "test-secret",
    "WITHINGS_CLIENT_ID": "cid", "WITHINGS_CLIENT_SECRET": "cs", "WITHINGS_REDIRECT_URI": "http://cb",
}


def test_state_round_trip_and_tampering():
    with patch.dict(os.environ, _ENV):
        assert oauth.verify_state(oauth.make_state(42)) == 42
        with pytest.raises(oauth.InvalidOAuthState):
            oauth.verify_state(oauth.make_state(42) + "x")


def test_build_authorize_url_includes_scope_and_state():
    with patch.dict(os.environ, _ENV):
        url = oauth.build_authorize_url("withings", 7)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert query["scope"] == ["user.metrics"]
        assert oauth.verify_state(query["state"][0]) == 7


def test_withings_error_body_raises_token_error():
    resp = MagicMock()
    resp.json.return_value = {"status": 503, "error": "nope"}
    with patch.dict(os.environ, _ENV), patch("integrations.oauth.httpx.post", return_value=resp):
        with pytest.raises(oauth.OAuthTokenError, match="Withings token error"):
            oauth.exchange_tokens("withings", "code")


def test_callback_maps_errors_to_400():
    with patch.dict(os.environ, _ENV):
        with pytest.raises(HTTPException) as ei:
            oauth_callback(provider="withings", code="c", state="garbage")
        assert ei.value.status_code == 400
        assert ei.value.detail == "Invalid or expired OAuth state"

        with patch("integrations.oauth.exchange_tokens", side_effect=oauth.OAuthTokenError("Withings token error: {}")):
            with pytest.raises(HTTPException) as ei:
                oauth_callback(provider="withings", code="c", state=oauth.make_state(1))
        assert ei.value.status_code == 400
        assert ei.value.detail == "Withings token error: {}"
