"""Tests for Hevy body measurements: client, sync, analytics, and tool gating."""

import json
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx
import pytest

import analytics.hevy as hevy
from agent.tools import build_tools
from integrations.hevy.sync import (
    _normalise_measurement,
    _NO_CM_FIELDS,
    sync_body_measurements,
)
from integrations.sync_runner import _sync_hevy_all
from db.context import set_current_user_id


# ---------------------------------------------------------------------------
# Client — iter_body_measurements
# ---------------------------------------------------------------------------

class TestClientIterBodyMeasurements:
    def _make_client(self, pages: list[list[dict]]):
        from integrations.hevy.client import HevyClient
        client = HevyClient.__new__(HevyClient)
        client._on_unauthorized = None
        responses = [
            {"body_measurements": page, "page_count": len(pages), "page": i + 1}
            for i, page in enumerate(pages)
        ]
        call_iter = iter(responses)

        def fake_request(method, path, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = next(call_iter)
            resp.raise_for_status.return_value = None
            return resp

        client._request = fake_request
        return client

    def test_two_pages_yields_all(self):
        m1 = {"date": "2024-01-01", "weight_kg": 80.0}
        m2 = {"date": "2024-01-10", "weight_kg": 79.5}
        client = self._make_client([[m1], [m2]])
        assert list(client.iter_body_measurements()) == [m1, m2]

    def test_single_page(self):
        m1 = {"date": "2024-01-01", "weight_kg": 80.0}
        client = self._make_client([[m1]])
        assert list(client.iter_body_measurements()) == [m1]

    def test_empty_response_yields_nothing(self):
        from integrations.hevy.client import HevyClient
        client = HevyClient.__new__(HevyClient)
        client._on_unauthorized = None

        def fake_request(method, path, **kwargs):
            resp = MagicMock()
            resp.json.return_value = {"body_measurements": [], "page_count": 0}
            resp.raise_for_status.return_value = None
            return resp

        client._request = fake_request
        assert list(client.iter_body_measurements()) == []


# ---------------------------------------------------------------------------
# Client — get_body_measurement
# ---------------------------------------------------------------------------

class TestClientGetBodyMeasurement:
    def _make_client_with_status(self, status_code: int, body: dict | None = None):
        from integrations.hevy.client import HevyClient
        client = HevyClient.__new__(HevyClient)
        client._on_unauthorized = None

        def fake_request(method, path, **kwargs):
            resp = MagicMock(spec=httpx.Response)
            resp.status_code = status_code
            resp.json.return_value = body or {}
            if status_code >= 400:
                exc = httpx.HTTPStatusError("error", request=MagicMock(), response=resp)
                raise exc
            resp.raise_for_status.return_value = None
            return resp

        client._request = fake_request
        return client

    def test_returns_dict_on_200(self):
        payload = {"date": "2024-01-01", "weight_kg": 80.0}
        client = self._make_client_with_status(200, payload)
        assert client.get_body_measurement("2024-01-01") == payload

    def test_returns_none_on_404(self):
        client = self._make_client_with_status(404)
        assert client.get_body_measurement("2024-01-01") is None

    def test_reraises_other_http_errors(self):
        client = self._make_client_with_status(500)
        with pytest.raises(httpx.HTTPStatusError):
            client.get_body_measurement("2024-01-01")


# ---------------------------------------------------------------------------
# Field normalisation
# ---------------------------------------------------------------------------

class TestFieldNormalisation:
    def test_no_suffix_fields_are_renamed(self):
        m = {"date": "2024-01-01", "abdomen": 90.0, "waist": 80.0, "hips": 95.0}
        result = _normalise_measurement(m)
        assert "abdomen" not in result
        assert result["abdomen_cm"] == 90.0
        assert result["waist_cm"] == 80.0
        assert result["hips_cm"] == 95.0

    def test_all_seven_no_suffix_fields_renamed(self):
        m = {f: 10.0 for f in _NO_CM_FIELDS}
        result = _normalise_measurement(m)
        for field in _NO_CM_FIELDS:
            assert field not in result
            assert f"{field}_cm" in result

    def test_cm_fields_left_alone(self):
        m = {"date": "2024-01-01", "neck_cm": 38.0, "chest_cm": 100.0}
        result = _normalise_measurement(m)
        assert result["neck_cm"] == 38.0
        assert result["chest_cm"] == 100.0

    def test_absent_no_suffix_fields_not_added(self):
        m = {"date": "2024-01-01", "weight_kg": 80.0}
        result = _normalise_measurement(m)
        assert "abdomen_cm" not in result
        assert result == {"date": "2024-01-01", "weight_kg": 80.0}


# ---------------------------------------------------------------------------
# Sync — upsert + deletion
# The db fixture already patches get_connection in integrations.hevy.sync.
# We suppress conn.commit() to avoid collapsing the test savepoint.
# ---------------------------------------------------------------------------

class TestSyncBodyMeasurements:
    def _run_sync(self, db, user_id: int, measurements: list[dict]) -> None:
        """Call sync_body_measurements with a mocked Hevy client."""
        set_current_user_id(user_id)
        mock_client = MagicMock()
        mock_client.__enter__ = lambda s: s
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.iter_body_measurements.return_value = iter(measurements)
        # Suppress commit so the test transaction's savepoint stays intact.
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("integrations.hevy.sync.get_hevy_client", return_value=mock_client):
                sync_body_measurements()
        finally:
            db.commit = orig_commit

    def test_inserts_new_row(self, db):
        user_id = db._test_ids["user_id"]
        self._run_sync(db, user_id, [{"date": "2024-02-01", "weight_kg": 80.0}])
        rows = db.execute(
            "SELECT date, weight_kg FROM hevy_body_measurements WHERE user_id = %s", (user_id,)
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["weight_kg"] == 80.0

    def test_upsert_updates_changed_value(self, db):
        user_id = db._test_ids["user_id"]
        self._run_sync(db, user_id, [{"date": "2024-02-01", "weight_kg": 80.0}])
        self._run_sync(db, user_id, [{"date": "2024-02-01", "weight_kg": 79.0}])
        rows = db.execute(
            "SELECT weight_kg FROM hevy_body_measurements WHERE user_id = %s", (user_id,)
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["weight_kg"] == 79.0

    def test_deletes_dates_absent_from_api(self, db):
        user_id = db._test_ids["user_id"]
        self._run_sync(db, user_id, [
            {"date": "2024-02-01", "weight_kg": 80.0},
            {"date": "2024-02-08", "weight_kg": 79.5},
        ])
        # Second sync only returns the later date — first should be deleted
        self._run_sync(db, user_id, [{"date": "2024-02-08", "weight_kg": 79.5}])
        rows = db.execute(
            "SELECT date FROM hevy_body_measurements WHERE user_id = %s ORDER BY date", (user_id,)
        ).fetchall()
        assert len(rows) == 1
        assert str(rows[0]["date"]) == "2024-02-08"

    def test_zero_row_response_does_not_delete(self, db):
        user_id = db._test_ids["user_id"]
        self._run_sync(db, user_id, [{"date": "2024-02-01", "weight_kg": 80.0}])
        # Empty API response must not wipe existing rows
        self._run_sync(db, user_id, [])
        rows = db.execute(
            "SELECT date FROM hevy_body_measurements WHERE user_id = %s", (user_id,)
        ).fetchall()
        assert len(rows) == 1

    def test_normalises_no_suffix_fields_on_insert(self, db):
        user_id = db._test_ids["user_id"]
        self._run_sync(db, user_id, [{"date": "2024-02-01", "waist": 80.0, "hips": 95.0}])
        row = db.execute(
            "SELECT waist_cm, hips_cm FROM hevy_body_measurements WHERE user_id = %s", (user_id,)
        ).fetchone()
        assert row["waist_cm"] == 80.0
        assert row["hips_cm"] == 95.0


# ---------------------------------------------------------------------------
# Sync failure isolation
# ---------------------------------------------------------------------------

class TestSyncFailureIsolation:
    def test_body_measurements_failure_does_not_prevent_workout_sync(self):
        workouts_called = []

        def fake_workouts():
            workouts_called.append(True)

        with patch("integrations.sync_runner.sync_workouts", side_effect=fake_workouts), \
             patch("integrations.sync_runner.sync_body_measurements", side_effect=RuntimeError("API down")):
            _sync_hevy_all()

        assert workouts_called == [True]

    def test_workout_failure_propagates(self):
        with patch("integrations.sync_runner.sync_workouts", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError, match="boom"):
                _sync_hevy_all()


# ---------------------------------------------------------------------------
# Analytics — tenant isolation
# ---------------------------------------------------------------------------

class TestTenantIsolation:
    def test_user_b_cannot_see_user_a_measurements(self, db):
        user_a = db._test_ids["user_id"]
        user_b = db.execute(
            "INSERT INTO users (email, name) VALUES ('b@test.com', 'User B') RETURNING id"
        ).fetchone()["id"]

        db.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, weight_kg) VALUES (%s, '2024-02-01', 80.0)",
            (user_a,),
        )

        assert hevy.get_body_measurements(user_b) == []
        assert len(hevy.get_body_measurements(user_a)) == 1


# ---------------------------------------------------------------------------
# Analytics — query correctness
# ---------------------------------------------------------------------------

class TestGetBodyMeasurements:
    def test_returns_oldest_first(self, db):
        user_id = db._test_ids["user_id"]
        db.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, weight_kg) VALUES "
            "(%s, '2024-02-10', 79.0), (%s, '2024-02-01', 80.0)",
            (user_id, user_id),
        )
        rows = hevy.get_body_measurements(user_id)
        assert rows[0]["weight_kg"] == 80.0
        assert rows[1]["weight_kg"] == 79.0

    def test_since_filter(self, db):
        user_id = db._test_ids["user_id"]
        db.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, weight_kg) VALUES "
            "(%s, '2024-01-01', 81.0), (%s, '2024-02-01', 80.0)",
            (user_id, user_id),
        )
        rows = hevy.get_body_measurements(user_id, since="2024-02-01")
        assert len(rows) == 1
        assert rows[0]["weight_kg"] == 80.0

    def test_until_filter(self, db):
        user_id = db._test_ids["user_id"]
        db.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, weight_kg) VALUES "
            "(%s, '2024-01-01', 81.0), (%s, '2024-02-01', 80.0)",
            (user_id, user_id),
        )
        rows = hevy.get_body_measurements(user_id, until="2024-01-31")
        assert len(rows) == 1
        assert rows[0]["weight_kg"] == 81.0

    def test_empty_table_returns_empty_list(self, db):
        user_id = db._test_ids["user_id"]
        assert hevy.get_body_measurements(user_id) == []


# ---------------------------------------------------------------------------
# Tool gating
# ---------------------------------------------------------------------------

class TestToolGating:
    def _tool_names(self, source_map: dict) -> set[str]:
        return {t.name for t in build_tools(source_map)}

    def test_present_when_hevy_connected(self):
        assert "get_hevy_body_measurements" in self._tool_names({"strength": "hevy"})

    def test_absent_when_no_sources(self):
        assert "get_hevy_body_measurements" not in self._tool_names({})

    def test_absent_when_only_body_composition(self):
        assert "get_hevy_body_measurements" not in self._tool_names({"body_composition": "withings"})

    def test_absent_when_strength_not_hevy(self):
        assert "get_hevy_body_measurements" not in self._tool_names({"strength": "strong"})
