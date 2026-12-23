"""/form-analysis endpoints (moved from /sync) and their error mapping."""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.auth import get_current_user_id
from api.main import app
from features.form_analysis import service


@pytest.fixture
def client():
    app.dependency_overrides[get_current_user_id] = lambda: 1
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user_id, None)


def _upload(client, exercise="deadlift"):
    return client.post(
        "/form-analysis/upload",
        data={"exercise_name": exercise},
        files={"file": ("lift.mp4", b"video", "video/mp4")},
    )


def test_old_sync_urls_are_gone(client):
    assert client.get("/sync/form-analyses").status_code == 404


def test_unsupported_exercise_is_400(client):
    with patch("features.form_analysis.service.analyze_video") as analyze:
        resp = _upload(client, "curl")
    assert resp.status_code == 400 and "Unsupported exercise 'curl'" in resp.json()["detail"]
    analyze.assert_not_called()


@pytest.mark.parametrize("exc, status", [
    (service.AnalysisServiceBusy(), 503),
    (ValueError("bad video"), 422),
    (RuntimeError("no frames"), 422),
])
def test_upload_error_mapping(client, exc, status):
    with patch("features.form_analysis.service.analyze_and_save", side_effect=exc):
        assert _upload(client).status_code == status


def test_upload_and_list_success(client):
    with patch("features.form_analysis.service.analyze_and_save", return_value={"overall_rating": "good"}) as run:
        resp = _upload(client)
    assert resp.status_code == 200 and resp.json() == {"overall_rating": "good"}
    run.assert_called_once_with(1, "deadlift", b"video")

    with patch("features.form_analysis.service.list_form_analyses", return_value=[{"id": 3}]):
        assert client.get("/form-analysis/").json() == [{"id": 3}]
