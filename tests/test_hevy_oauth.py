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

        with patch.dict(os.environ, {**_TOKEN_ENV, "HEVY_CLIENT_ID": "cid", "HEVY_CLIENT_SECRET": "csecret"}), \
             patch("integrations.hevy.client.httpx.post") as mock_post, \
             patch.object(db, "commit"):
            mock_resp = MagicMock()
            mock_resp.json.return_value = new_tokens
            mock_resp.raise_for_status = MagicMock()
            mock_post.return_value = mock_resp

            from integrations.hevy.client import get_hevy_client
            client = get_hevy_client(user_id)

        assert client._client.headers.get("Authorization") == "Bearer new-access"
        client._client.close()

    def test_401_retry_calls_on_unauthorized(self):
        """_request retries once after 401 by calling on_unauthorized with the rejected token."""
        import httpx
        from integrations.hevy.client import HevyClient

        received_failed = []

        def fake_unauth(failed: str) -> str:
            received_failed.append(failed)
            return "new-token"

        client = HevyClient(access_token="old-token", on_unauthorized=fake_unauth)

        resp_401 = MagicMock(spec=httpx.Response)
        resp_401.status_code = 401
        resp_200 = MagicMock(spec=httpx.Response)
        resp_200.status_code = 200
        resp_200.raise_for_status = MagicMock()

        with patch.object(client._client, "request", side_effect=[resp_401, resp_200]):
            result = client._request("GET", "/v1/workouts")

        assert received_failed == ["old-token"]
        assert result is resp_200
        client._client.close()

    def test_second_401_after_refresh_raises_reauth_required(self):
        """If the retry after token refresh also returns 401, raise HevyReauthRequired."""
        import httpx
        from integrations.hevy.client import HevyClient, HevyReauthRequired

        def fake_unauth(failed: str) -> str:
            return "new-token"  # refresh "succeeds" but new token is also invalid

        client = HevyClient(access_token="old-token", on_unauthorized=fake_unauth)

        resp_401 = MagicMock(spec=httpx.Response)
        resp_401.status_code = 401

        with patch.object(client._client, "request", side_effect=[resp_401, resp_401]):
            with pytest.raises(HevyReauthRequired):
                client._request("GET", "/v1/workouts")

        client._client.close()


# ---------------------------------------------------------------------------
# Reconnect over API-key row flips auth_type
# ---------------------------------------------------------------------------

class TestOAuthReconnectFlipsAuthType:
    def test_reconnect_via_oauth_replaces_api_key_row(self, db):
        """oauth_callback ON CONFLICT must update auth_type so api_key row becomes oauth."""
        user_id = db._test_ids["user_id"]

        db.execute(
            "INSERT INTO user_integrations (user_id, source, auth_type, access_token) "
            "VALUES (%s, 'hevy', 'api_key', 'plain-key') "
            "ON CONFLICT (user_id, source) DO UPDATE SET auth_type = 'api_key', access_token = 'plain-key'",
            (user_id,),
        )

        fake_tokens = {
            "access_token": "new-tok",
            "refresh_token": "ref",
            "expires_in": 3600,
            "user_id": "hevy-uid-1",
        }

        from contextlib import contextmanager

        @contextmanager
        def _get_conn():
            yield db

        with patch.dict(os.environ, _TOKEN_ENV), \
             patch("integrations.oauth.get_connection") as mock_gc, \
             patch("integrations.oauth.verify_state", return_value=user_id), \
             patch("integrations.oauth.exchange_tokens", return_value=fake_tokens), \
             patch.object(db, "commit"):
            mock_gc.side_effect = _get_conn

            from api.routers.oauth import oauth_callback
            oauth_callback(provider="hevy", code="code", state="state")

        row = db.execute(
            "SELECT auth_type FROM user_integrations WHERE user_id = %s AND source = 'hevy'",
            (user_id,),
        ).fetchone()
        assert row is not None
        assert row["auth_type"] == "oauth"


# ---------------------------------------------------------------------------
# create_workout retries after 401
# ---------------------------------------------------------------------------

class TestCreateWorkoutRetries:
    def test_create_workout_retries_on_401(self):
        """create_workout goes through _request so a 401 triggers refresh-and-retry."""
        import httpx
        from integrations.hevy.client import HevyClient

        refresh_called = []

        def fake_unauth(failed: str) -> str:
            refresh_called.append(failed)
            return "new-token"

        client = HevyClient(access_token="old-token", on_unauthorized=fake_unauth)

        resp_401 = MagicMock(spec=httpx.Response)
        resp_401.status_code = 401

        created_workout = {"id": "w1", "title": "Test"}
        resp_200 = MagicMock(spec=httpx.Response)
        resp_200.status_code = 200
        resp_200.raise_for_status = MagicMock()
        resp_200.json.return_value = {"workout": created_workout}

        with patch.object(client._client, "request", side_effect=[resp_401, resp_200]):
            result = client.create_workout({"title": "Test"})

        assert len(refresh_called) == 1
        assert result == created_workout
        client._client.close()


# ---------------------------------------------------------------------------
# Concurrent refresh — FOR UPDATE prevents double-refresh
# ---------------------------------------------------------------------------

class TestConcurrentRefreshNoop:
    def test_proactive_skips_when_token_already_refreshed(self, db):
        """Proactive path: skip refresh if another process already refreshed (expiry receded)."""
        from services.encryption import encrypt_token
        from integrations.hevy.client import _refresh_hevy_token

        user_id = db._test_ids["user_id"]
        far_future = datetime.now(timezone.utc) + timedelta(hours=10)

        with patch.dict(os.environ, _TOKEN_ENV):
            enc = encrypt_token("already-fresh")

        db.execute(
            "INSERT INTO user_integrations (user_id, source, auth_type, access_token, refresh_token, token_expires_at) "
            "VALUES (%s, 'hevy', 'oauth', %s, %s, %s) "
            "ON CONFLICT (user_id, source) DO UPDATE SET "
            "   access_token = EXCLUDED.access_token, "
            "   refresh_token = EXCLUDED.refresh_token, "
            "   token_expires_at = EXCLUDED.token_expires_at",
            (user_id, enc, enc, far_future),
        )

        with patch.dict(os.environ, _TOKEN_ENV), \
             patch("integrations.hevy.client.httpx.post") as mock_post:
            result = _refresh_hevy_token(user_id, "stale-hint")

        mock_post.assert_not_called()
        assert result == "already-fresh"

    def test_401_path_refreshes_with_far_future_expiry(self, db):
        """401 path: refresh even if token_expires_at is far in the future."""
        from services.encryption import encrypt_token
        from integrations.hevy.client import _refresh_hevy_token

        user_id = db._test_ids["user_id"]
        far_future = datetime.now(timezone.utc) + timedelta(hours=10)

        with patch.dict(os.environ, _TOKEN_ENV):
            enc_access = encrypt_token("current-token")
            enc_refresh = encrypt_token("refresh-tok")

        db.execute(
            "INSERT INTO user_integrations (user_id, source, auth_type, access_token, refresh_token, token_expires_at) "
            "VALUES (%s, 'hevy', 'oauth', %s, %s, %s) "
            "ON CONFLICT (user_id, source) DO UPDATE SET "
            "   access_token = EXCLUDED.access_token, "
            "   refresh_token = EXCLUDED.refresh_token, "
            "   token_expires_at = EXCLUDED.token_expires_at",
            (user_id, enc_access, enc_refresh, far_future),
        )

        new_tokens = {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600}

        with patch.dict(os.environ, {**_TOKEN_ENV, "HEVY_CLIENT_ID": "cid", "HEVY_CLIENT_SECRET": "csecret"}), \
             patch("integrations.hevy.client.httpx.post") as mock_post, \
             patch.object(db, "commit"):
            mock_resp = MagicMock()
            mock_resp.json.return_value = new_tokens
            mock_resp.raise_for_status = MagicMock()
            mock_post.return_value = mock_resp

            result = _refresh_hevy_token(user_id, "refresh-tok", failed_token="current-token")

        mock_post.assert_called_once()
        assert result == "new-access"

    def test_401_path_skips_when_token_already_changed(self, db):
        """401 path: skip refresh if DB already has a different token (concurrent refresh won)."""
        from services.encryption import encrypt_token
        from integrations.hevy.client import _refresh_hevy_token

        user_id = db._test_ids["user_id"]
        far_future = datetime.now(timezone.utc) + timedelta(hours=10)

        with patch.dict(os.environ, _TOKEN_ENV):
            enc_new = encrypt_token("already-new-token")

        db.execute(
            "INSERT INTO user_integrations (user_id, source, auth_type, access_token, refresh_token, token_expires_at) "
            "VALUES (%s, 'hevy', 'oauth', %s, %s, %s) "
            "ON CONFLICT (user_id, source) DO UPDATE SET "
            "   access_token = EXCLUDED.access_token, "
            "   refresh_token = EXCLUDED.refresh_token, "
            "   token_expires_at = EXCLUDED.token_expires_at",
            (user_id, enc_new, enc_new, far_future),
        )

        with patch.dict(os.environ, _TOKEN_ENV), \
             patch("integrations.hevy.client.httpx.post") as mock_post:
            # Pass the OLD token as failed_token — DB has a different (new) token now
            result = _refresh_hevy_token(user_id, "hint", failed_token="old-stale-token")

        mock_post.assert_not_called()
        assert result == "already-new-token"


# ---------------------------------------------------------------------------
# Failed refresh sets needs_reauth
# ---------------------------------------------------------------------------

class TestFailedRefreshSetsNeedsReauth:
    def test_400_from_token_endpoint_sets_needs_reauth(self, db):
        """A 400/401 from Hevy's token URL sets needs_reauth=TRUE and raises HevyReauthRequired."""
        import httpx as _httpx
        from services.encryption import encrypt_token
        from integrations.hevy.client import _refresh_hevy_token, HevyReauthRequired

        user_id = db._test_ids["user_id"]
        soon = datetime.now(timezone.utc) + timedelta(seconds=60)

        with patch.dict(os.environ, _TOKEN_ENV):
            enc_access = encrypt_token("stale-access")
            enc_refresh = encrypt_token("stale-refresh")

        db.execute(
            "INSERT INTO user_integrations (user_id, source, auth_type, access_token, refresh_token, token_expires_at) "
            "VALUES (%s, 'hevy', 'oauth', %s, %s, %s) "
            "ON CONFLICT (user_id, source) DO UPDATE SET "
            "   auth_type = 'oauth', access_token = EXCLUDED.access_token, "
            "   refresh_token = EXCLUDED.refresh_token, token_expires_at = EXCLUDED.token_expires_at, "
            "   needs_reauth = FALSE",
            (user_id, enc_access, enc_refresh, soon),
        )

        # Simulate a 400 response from Hevy's token endpoint
        bad_resp = MagicMock(spec=_httpx.Response)
        bad_resp.status_code = 400
        http_err = _httpx.HTTPStatusError("400 Bad Request", request=MagicMock(), response=bad_resp)

        with patch.dict(os.environ, {**_TOKEN_ENV, "HEVY_CLIENT_ID": "cid", "HEVY_CLIENT_SECRET": "csecret"}), \
             patch("integrations.hevy.client.httpx.post") as mock_post, \
             patch.object(db, "commit"):
            mock_post_resp = MagicMock()
            mock_post_resp.raise_for_status.side_effect = http_err
            mock_post.return_value = mock_post_resp

            with pytest.raises(HevyReauthRequired):
                _refresh_hevy_token(user_id, "stale-refresh")

        row = db.execute(
            "SELECT needs_reauth FROM user_integrations WHERE user_id = %s AND source = 'hevy'",
            (user_id,),
        ).fetchone()
        assert row is not None
        assert row["needs_reauth"] is True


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
             patch("integrations.oauth.get_connection") as mock_gc, \
             patch("integrations.oauth.verify_state", return_value=user_id), \
             patch("integrations.oauth.exchange_tokens", return_value=fake_tokens), \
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
