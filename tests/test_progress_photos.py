"""Tests for the progress photo analysis stream."""

import asyncio
import io
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import api.routers.progress_photos as photos
from agent.models import VISION_MODEL


class _FakeStream:
    def __init__(self, chunks, stop_reason):
        self._chunks, self._stop_reason = chunks, stop_reason

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    async def text_stream(self):
        for chunk in self._chunks:
            yield chunk

    async def get_final_message(self):
        return SimpleNamespace(stop_reason=self._stop_reason)


@pytest.fixture
def analyze(db, monkeypatch):
    """Run the analyze route with fake storage and a fake model stream."""
    user_id = db._test_ids["user_id"]
    photo_id = db.execute(
        "INSERT INTO progress_photos (user_id, r2_key, taken_at) VALUES (%s, 'a.jpg', '2024-01-01') RETURNING id",
        (user_id,),
    ).fetchone()["id"]

    @contextmanager
    def _conn():
        yield db

    r2 = MagicMock()
    r2.get_object.side_effect = lambda **_: {"Body": io.BytesIO(b"img")}
    monkeypatch.setenv("R2_BUCKET_NAME", "bucket")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

    def _run(chunks, stop_reason):
        async def go():
            response = await photos.analyze_progress_photos(
                photos.AnalyzeRequest(photo_ids=[photo_id]), user_id=user_id, _=None)
            return "".join([part async for part in response.body_iterator])

        with (
            patch.object(photos, "get_connection", _conn),
            patch.object(photos, "get_r2_client", return_value=r2),
            patch.object(photos.anthropic, "AsyncAnthropic") as client,
        ):
            client.return_value.messages.stream.return_value = _FakeStream(chunks, stop_reason)
            body = asyncio.run(go())
        row = db.execute(
            "SELECT status, analysis_text, model_version FROM physique_analyses WHERE user_id = %s", (user_id,)
        ).fetchone()
        return body, row

    return _run


def test_success_is_saved(analyze):
    body, row = analyze(["Looking ", "leaner."], "end_turn")
    assert '"type": "done"' in body
    assert row["status"] == "completed"
    assert row["analysis_text"] == "Looking leaner."
    assert row["model_version"] == VISION_MODEL


@pytest.mark.parametrize("chunks, stop_reason", [([], "refusal"), (["Partial"], "refusal"), ([], "max_tokens")])
def test_refusal_or_empty_reply_is_marked_failed(analyze, chunks, stop_reason):
    body, row = analyze(chunks, stop_reason)
    assert '"type": "error"' in body
    assert '"type": "done"' not in body
    assert row["status"] == "failed"
