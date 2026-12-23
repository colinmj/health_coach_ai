"""Tests for Hevy OAuth token handling, encryption, and client header selection."""

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet

_TEST_TOKEN_KEY = Fernet.generate_key().decode()
_TOKEN_ENV = {"TOKEN_ENCRYPTION_KEY": _TEST_TOKEN_KEY}


# ---------------------------------------------------------------------------
# Encryption round-trip
# ---------------------------------------------------------------------------

class TestEncryptionRoundTrip:
    def test_encrypt_decrypt_token(self):
        from services.encryption import decrypt_token, encrypt_token

        with patch.dict(os.environ, _TOKEN_ENV):
            plaintext = "test-access-token-abc123"
            ciphertext = encrypt_token(plaintext)
            assert ciphertext != plaintext
            assert decrypt_token(ciphertext) == plaintext

    def test_encrypt_none_returns_none(self):
        from services.encryption import encrypt_token

        with patch.dict(os.environ, _TOKEN_ENV):
            assert encrypt_token(None) is None

    def test_decrypt_none_returns_none(self):
        from services.encryption import decrypt_token

        with patch.dict(os.environ, _TOKEN_ENV):
            assert decrypt_token(None) is None


# ---------------------------------------------------------------------------
# HevyClient header selection
# ---------------------------------------------------------------------------

class TestHevyClientHeaders:
    def test_api_key_sets_header(self):
        from integrations.hevy.client import HevyClient

        client = HevyClient(api_key="my-api-key")
        assert client._client.headers.get("api-key") == "my-api-key"
        assert "Authorization" not in client._client.headers
        client._client.close()

    def test_access_token_sets_bearer_header(self):
        from integrations.hevy.client import HevyClient

        client = HevyClient(access_token="my-token")
        assert client._client.headers.get("Authorization") == "Bearer my-token"
        assert "api-key" not in client._client.headers
        client._client.close()

    def test_no_auth_raises(self):
        from integrations.hevy.client import HevyClient

        with pytest.raises(ValueError, match="api_key or access_token"):
            HevyClient()


# ---------------------------------------------------------------------------
# Token refresh on expiry
# ---------------------------------------------------------------------------

class TestTokenRefresh:
    def test_proactive_refresh_called_when_token_near_expiry(self, db):
        """get_hevy_client refreshes when token expires within 5 minutes."""
        from services.encryption import encrypt_token

        user_id = db._test_ids["user_id"]
        soon = datetime.now(timezone.utc) + timedelta(seconds=60)

        with patch.dict(os.environ, _TOKEN_ENV):
            encrypted_access = encrypt_token("old-access")
            encrypted_refresh = encrypt_token("refresh-tok")

        db.execute(
            """
            INSERT INTO user_integrations
                (user_id, source, auth_type, access_token, refresh_token, token_expires_at)
            VALUES (%s, 'hevy', 'oauth', %s, %s, %s)
            ON CONFLICT (user_id, source) DO UPDATE SET
                auth_type        = EXCLUDED.auth_type,
                access_token     = EXCLUDED.access_token,
                refresh_token    = EXCLUDED.refresh_token,
                token_expires_at = EXCLUDED.token_expires_at
            """,
            (user_id, encrypted_access, encrypted_refresh, soon),
        )

        new_tokens = {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 3600,
        }

        with patch.dict(os.environ, _TOKEN_ENV), \
             patch("integrations.hevy.client.httpx.post") as mock_post, \
             patch("integrations.utils.save_integration_tokens") as mock_save:
            mock_resp = MagicMock()
            mock_resp.json.return_value = new_tokens
            mock_resp.raise_for_status = MagicMock()
            mock_post.return_value = mock_resp

            from integrations.hevy.client import get_hevy_client
            client = get_hevy_client(user_id)
            client._client.close()

        mock_save.assert_called_once()
        call_kwargs = mock_save.call_args
        assert call_kwargs[0][2] == "new-access"

    def test_401_retry_calls_on_unauthorized(self):
        """_request retries once after 401 by calling on_unauthorized callback."""
        import httpx
        from integrations.hevy.client import HevyClient

        refresh_called = []

        def fake_unauth():
            refresh_called.append(True)
            return "new-token"

        client = HevyClient(access_token="old-token", on_unauthorized=fake_unauth)

        # First response: 401; second: 200
        resp_401 = MagicMock(spec=httpx.Response)
        resp_401.status_code = 401
        resp_200 = MagicMock(spec=httpx.Response)
        resp_200.status_code = 200
        resp_200.raise_for_status = MagicMock()

        with patch.object(client._client, "request", side_effect=[resp_401, resp_200]):
            result = client._request("GET", "/v1/workouts")

        assert len(refresh_called) == 1
        assert result is resp_200
        client._client.close()


# ---------------------------------------------------------------------------
# external_user_id stored on OAuth callback
# ---------------------------------------------------------------------------

class TestOAuthCallbackStoresExternalUserId:
    def test_external_user_id_saved(self, db):
        """oauth_callback stores the provider's user_id as external_user_id."""
        from contextlib import contextmanager

        user_id = db._test_ids["user_id"]

        fake_tokens = {
            "access_token": "tok",
            "refresh_token": "ref",
            "expires_in": 3600,
            "user_id": "hevy-uid-999",
        }

        @contextmanager
        def _get_conn():
            yield db

        # Patch commit to a no-op so the INSERT stays in the test transaction
        # (allowing ROLLBACK TO SAVEPOINT in the fixture to undo it cleanly).
        with patch.dict(os.environ, _TOKEN_ENV), \
             patch("api.routers.oauth.get_connection") as mock_gc, \
             patch("api.routers.oauth._verify_state", return_value=user_id), \
             patch("api.routers.oauth._exchange_tokens", return_value=fake_tokens), \
             patch.object(db, "commit"):
            mock_gc.side_effect = _get_conn

            from api.routers.oauth import oauth_callback
            oauth_callback(provider="hevy", code="code", state="state")

        row = db.execute(
            "SELECT external_user_id FROM user_integrations WHERE user_id = %s AND source = 'hevy'",
            (user_id,),
        ).fetchone()
        assert row is not None
        assert row["external_user_id"] == "hevy-uid-999"
