"""Hevy workout logging service (features/workout_logging/service.py). Hevy and DB are mocked."""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx
import pytest

from features.workout_logging import service

_P = "features.workout_logging.service."


@pytest.fixture
def conn():
    c = MagicMock()

    @contextmanager
    def _get_conn():
        yield c

    with patch(_P + "get_connection", _get_conn):
        yield c


def test_catalog_refresh_failure_uses_cache(conn):
    conn.execute.return_value.fetchone.return_value = {"?column?": 1}
    with patch(_P + "ensure_templates", side_effect=httpx.ConnectError("down")), \
         patch(_P + "search_templates", return_value=[{"id": "t"}]):
        assert service.search_hevy_templates(1, "bench", 5) == [{"id": "t"}]


def test_catalog_refresh_failure_without_cache_raises(conn):
    conn.execute.return_value.fetchone.return_value = None
    with patch(_P + "ensure_templates", side_effect=httpx.ConnectError("down")):
        with pytest.raises(service.HevyCatalogUnavailable):
            service.search_hevy_templates(1, "bench", 5)


def test_parse_uses_user_units(conn):
    with patch(_P + "get_units", return_value="imperial"), \
         patch(_P + "ensure_templates"), \
         patch(_P + "parse_workout_input", return_value={"exercises": []}) as parse, \
         patch(_P + "match_exercises") as match:
        assert service.parse_for_hevy(1, "bench 3x5 135", None) == {"exercises": []}
    assert parse.call_args.kwargs["user_units"] == "imperial"
    match.assert_called_once()


def _save(conn, create_side_effect=None, store_side_effect=None):
    with patch(_P + "build_hevy_workout", return_value=({"title": "t"}, ["note"])), \
         patch(_P + "create_on_hevy", return_value={"id": "hevy-1"}, side_effect=create_side_effect), \
         patch(_P + "store_hevy_workout", return_value=42, side_effect=store_side_effect):
        return service.save_to_hevy(1, {"exercises": []})


def test_save_success(conn):
    assert _save(conn) == {"workout_id": 42, "hevy_id": "hevy-1", "warnings": ["note"]}


def test_save_local_failure_still_succeeds(conn):
    result = _save(conn, store_side_effect=RuntimeError("db"))
    assert result["workout_id"] is None and result["hevy_id"] == "hevy-1"
    assert result["warnings"][-1].startswith("Saved to Hevy.")


def test_save_hevy_errors():
    resp = httpx.Response(400, request=httpx.Request("POST", "https://x"))
    with patch(_P + "get_connection", MagicMock()):
        with pytest.raises(service.HevyRejected):
            _save(None, create_side_effect=httpx.HTTPStatusError("bad", request=resp.request, response=resp))
        with pytest.raises(service.HevyUnconfirmed, match="Check Hevy before retrying"):
            _save(None, create_side_effect=ValueError("shape"))


def test_parse_match_build_pipeline(conn):
    """parse_workout_input → match_exercises → build_hevy_workout with Hevy client mocked."""
    # DB: match_template (fetchone) returns a valid template row
    conn.execute.return_value.fetchone.return_value = {
        "template_id": "tid-bench", "title": "Bench Press", "score": 0.95,
    }
    # DB: get_templates_by_id (fetchall) returns that same template
    conn.execute.return_value.fetchall.return_value = [
        {"template_id": "tid-bench", "title": "Bench Press", "exercise_type": "weight_reps"},
    ]

    parsed_input = {
        "title": "Push Day",
        "date": "2024-01-10",
        "exercises": [{
            "name": "Bench Press",
            "sets": [{"weight_kg": 100.0, "reps": 5, "rpe": None, "set_type": "normal"}],
            "weight_unit": "kg",
        }],
        "warnings": [],
    }
    with patch(_P + "get_units", return_value="metric"), \
         patch(_P + "ensure_templates"), \
         patch(_P + "parse_workout_input", return_value=parsed_input):
        parsed = service.parse_for_hevy(1, "Bench 5x100kg", None)

    ex = parsed["exercises"][0]
    assert ex["matched_template_id"] == "tid-bench"
    assert ex["matched_title"] == "Bench Press"

    hevy_response = {
        "id": "hevy-abc", "title": "Push Day",
        "exercises": [], "start_time": "2024-01-10T12:00:00Z", "end_time": "2024-01-10T13:00:00Z",
    }
    with patch(_P + "create_on_hevy", return_value=hevy_response), \
         patch(_P + "store_hevy_workout", return_value=10):
        result = service.save_to_hevy(1, parsed)

    assert result["hevy_id"] == "hevy-abc"
    assert result["workout_id"] == 10
    assert result["warnings"] == []
