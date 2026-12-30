"""Tests for features/physique/service.py and api/routers/physique.py."""

import io
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from db.context import set_current_user_id
from features.physique.service import (
    PhysiqueServiceError,
    PhysiqueRateLimitError,
    _strip_exif,
    convert_to_metric,
    get_measurements,
    log_measurement,
    upload_photo,
)


# ---------------------------------------------------------------------------
# Unit conversion
# ---------------------------------------------------------------------------

class TestConvertToMetric:
    def test_metric_passthrough(self):
        fields = {"weight_kg": 80.0, "waist_cm": 85.0}
        assert convert_to_metric(fields, "metric") == fields

    def test_imperial_weight_conversion(self):
        result = convert_to_metric({"weight_kg": 176.37}, "imperial")
        assert abs(result["weight_kg"] - 79.998) < 0.01

    def test_imperial_length_conversion(self):
        result = convert_to_metric({"waist_cm": 32.0}, "imperial")
        assert abs(result["waist_cm"] - 81.28) < 0.01

    def test_fat_percent_no_conversion(self):
        result = convert_to_metric({"fat_percent": 15.0}, "imperial")
        assert result["fat_percent"] == 15.0

    def test_unknown_keys_stripped(self):
        result = convert_to_metric({"weight_kg": 80.0, "date": "2024-01-01"}, "metric")
        assert "date" not in result

    def test_none_values_excluded_metric(self):
        # None = "leave unchanged" — dropped in both unit systems
        result = convert_to_metric({"weight_kg": None, "waist_cm": 80.0}, "metric")
        assert "weight_kg" not in result
        assert result["waist_cm"] == 80.0

    def test_none_values_excluded_imperial(self):
        result = convert_to_metric({"weight_kg": None, "waist_cm": 32.0}, "imperial")
        assert "weight_kg" not in result
        assert "waist_cm" in result  # 32 in → converted


# ---------------------------------------------------------------------------
# get_measurements — reads from local DB
# ---------------------------------------------------------------------------

class TestGetMeasurements:
    def test_returns_empty_when_no_rows(self, db):
        user_id = db._test_ids["user_id"]
        assert get_measurements(user_id) == []

    def test_returns_rows_for_user(self, db):
        user_id = db._test_ids["user_id"]
        db.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, weight_kg) VALUES (%s, '2024-03-01', 80.0)",
            (user_id,),
        )
        rows = get_measurements(user_id)
        assert len(rows) == 1
        assert rows[0]["weight_kg"] == 80.0

    def test_start_end_filter(self, db):
        user_id = db._test_ids["user_id"]
        db.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, weight_kg) VALUES "
            "(%s, '2024-01-01', 81.0), (%s, '2024-02-01', 80.0), (%s, '2024-03-01', 79.0)",
            (user_id, user_id, user_id),
        )
        rows = get_measurements(user_id, start="2024-02-01", end="2024-02-28")
        assert len(rows) == 1
        assert rows[0]["weight_kg"] == 80.0

    def test_tenant_isolation(self, db):
        user_a = db._test_ids["user_id"]
        user_b = db.execute(
            "INSERT INTO users (email, name) VALUES ('b@test.com', 'B') RETURNING id"
        ).fetchone()["id"]
        db.execute(
            "INSERT INTO hevy_body_measurements (user_id, date, weight_kg) VALUES (%s, '2024-03-01', 80.0)",
            (user_a,),
        )
        assert get_measurements(user_b) == []


# ---------------------------------------------------------------------------
# log_measurement — POST new / merge+PUT existing
# ---------------------------------------------------------------------------

class TestLogMeasurement:
    def _make_client(self, existing: dict | None, *, post_called: list, put_called: list):
        """Return a mock HevyClient context manager."""
        client = MagicMock()
        client.__enter__ = lambda s: s
        client.__exit__ = MagicMock(return_value=False)
        client.get_body_measurement.return_value = existing
        client.create_body_measurement.side_effect = lambda payload: post_called.append(payload)
        client.update_body_measurement.side_effect = lambda date, payload: put_called.append(payload)
        return client

    def test_post_when_no_existing(self, db):
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        post_called: list = []
        put_called: list = []
        client = self._make_client(None, post_called=post_called, put_called=put_called)
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                result = log_measurement(user_id, "2024-04-01", {"weight_kg": 80.0})
        finally:
            db.commit = orig_commit

        assert len(post_called) == 1
        assert len(put_called) == 0
        assert post_called[0]["weight_kg"] == 80.0
        assert result["weight_kg"] == 80.0

    def test_merge_and_put_when_existing(self, db):
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        existing = {"date": "2024-04-01", "weight_kg": 80.0, "waist": 85.0, "fat_percent": 15.0}
        post_called: list = []
        put_called: list = []
        client = self._make_client(existing, post_called=post_called, put_called=put_called)
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                result = log_measurement(user_id, "2024-04-01", {"weight_kg": 79.0})
        finally:
            db.commit = orig_commit

        assert len(post_called) == 0
        assert len(put_called) == 1
        # New weight applied; existing fat_percent preserved; waist normalised to cm
        assert put_called[0]["weight_kg"] == 79.0
        assert put_called[0]["fat_percent"] == 15.0
        assert put_called[0]["waist_cm"] == 85.0

    def test_upserts_locally_after_post(self, db):
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        client = self._make_client(None, post_called=[], put_called=[])
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                log_measurement(user_id, "2024-04-02", {"weight_kg": 78.0})
        finally:
            db.commit = orig_commit

        row = db.execute(
            "SELECT weight_kg FROM hevy_body_measurements WHERE user_id = %s AND date = '2024-04-02'",
            (user_id,),
        ).fetchone()
        assert row is not None
        assert row["weight_kg"] == 78.0

    def test_put_preserves_existing_field_not_in_incoming(self, db):
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        # Existing has neck_cm = 38.0; incoming only updates weight
        existing = {"date": "2024-04-01", "weight_kg": 80.0, "neck_cm": 38.0}
        put_called: list = []
        client = self._make_client(existing, post_called=[], put_called=put_called)
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                log_measurement(user_id, "2024-04-01", {"weight_kg": 79.0})
        finally:
            db.commit = orig_commit

        assert put_called[0]["neck_cm"] == 38.0

    def test_put_payload_excludes_picture_url(self, db):
        """PUT to Hevy must never include picture_url — it is read-only on the Hevy API.

        picture_url is excluded from _MEASUREMENT_FIELDS (so it doesn't enter merged)
        and also from _SKIP_ON_WRITE in _to_hevy_body() as a belt-and-suspenders guard.
        PENDING: verify manually against Hevy whether a PUT with picture_url omitted
        preserves or deletes the existing photo; update this comment once confirmed.
        """
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        existing = {
            "date": "2024-04-01",
            "weight_kg": 80.0,
            "picture_url": "https://cdn.example.com/photo.jpg",
        }
        put_called: list = []
        client = self._make_client(existing, post_called=[], put_called=put_called)
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                log_measurement(user_id, "2024-04-01", {"weight_kg": 79.0})
        finally:
            db.commit = orig_commit

        assert len(put_called) == 1
        assert "picture_url" not in put_called[0]


# ---------------------------------------------------------------------------
# EXIF stripping
# ---------------------------------------------------------------------------

class TestStripExif:
    def _make_jpeg(self) -> bytes:
        buf = io.BytesIO()
        img = Image.new("RGB", (10, 10), color=(128, 0, 0))
        img.save(buf, format="JPEG", quality=90)
        return buf.getvalue()

    def _make_png(self) -> bytes:
        buf = io.BytesIO()
        img = Image.new("RGB", (10, 10), color=(0, 128, 0))
        img.save(buf, format="PNG")
        return buf.getvalue()

    def _make_oriented_jpeg(self, orientation: int, width: int = 100, height: int = 50) -> bytes:
        """Return a JPEG of the given size with an EXIF Orientation tag."""
        img = Image.new("RGB", (width, height), color=(255, 128, 0))
        exif = img.getexif()
        exif[0x0112] = orientation  # 0x0112 = Orientation IFD tag
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif.tobytes())
        return buf.getvalue()

    def _make_palette_png(self) -> bytes:
        buf = io.BytesIO()
        img = Image.new("P", (10, 10))
        img.save(buf, format="PNG")
        return buf.getvalue()

    def test_jpeg_roundtrip(self):
        result = _strip_exif(self._make_jpeg(), "image/jpeg")
        assert len(result) > 0
        with Image.open(io.BytesIO(result)) as img:
            assert img.format == "JPEG"

    def test_png_roundtrip(self):
        result = _strip_exif(self._make_png(), "image/png")
        with Image.open(io.BytesIO(result)) as img:
            assert img.format == "PNG"

    def test_orientation_6_swaps_dimensions_and_clears_tag(self):
        # Orientation=6 (Rotate 90° CW): a 100×50 source becomes 50×100 after transpose.
        jpeg = self._make_oriented_jpeg(6, width=100, height=50)
        result = _strip_exif(jpeg, "image/jpeg")
        with Image.open(io.BytesIO(result)) as out:
            assert out.width == 50
            assert out.height == 100
            # Orientation tag must be absent (stripped via frombytes)
            assert out.getexif().get(0x0112) is None

    def test_palette_png_converts_to_rgb(self):
        # Palette mode must be converted before re-encoding
        result = _strip_exif(self._make_palette_png(), "image/png")
        with Image.open(io.BytesIO(result)) as out:
            assert out.format == "PNG"
            assert out.mode == "RGB"


# ---------------------------------------------------------------------------
# upload_photo — validation, EXIF strip, Hevy upload
# ---------------------------------------------------------------------------

class TestUploadPhoto:
    def _jpeg_bytes(self) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (10, 10)).save(buf, format="JPEG")
        return buf.getvalue()

    def _make_client(self, *, existing, picture_url: str):
        client = MagicMock()
        client.__enter__ = lambda s: s
        client.__exit__ = MagicMock(return_value=False)
        client.get_body_measurement.return_value = existing
        client.create_body_measurement.return_value = None
        client.upload_body_measurement_image.return_value = {"picture_url": picture_url, "date": "2024-05-01"}
        return client

    def test_rejects_unsupported_type(self, db):
        user_id = db._test_ids["user_id"]
        with pytest.raises(PhysiqueServiceError, match="Unsupported"):
            upload_photo(user_id, "2024-05-01", b"data", "image/gif")

    def test_rejects_oversized_image(self, db):
        user_id = db._test_ids["user_id"]
        big = b"x" * (10 * 1024 * 1024 + 1)
        with pytest.raises(PhysiqueServiceError, match="10 MB"):
            upload_photo(user_id, "2024-05-01", big, "image/jpeg")

    def test_creates_entry_when_none_exists(self, db):
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        client = self._make_client(existing=None, picture_url="https://cdn.example.com/photo.jpg")
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                result = upload_photo(user_id, "2024-05-01", self._jpeg_bytes(), "image/jpeg")
        finally:
            db.commit = orig_commit

        client.create_body_measurement.assert_called_once()
        assert result.get("picture_url") == "https://cdn.example.com/photo.jpg"

    def test_skips_create_when_entry_exists(self, db):
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        existing = {"date": "2024-05-01", "weight_kg": 80.0}
        client = self._make_client(existing=existing, picture_url="https://cdn.example.com/photo.jpg")
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                upload_photo(user_id, "2024-05-01", self._jpeg_bytes(), "image/jpeg")
        finally:
            db.commit = orig_commit

        client.create_body_measurement.assert_not_called()

    def test_stores_picture_url_locally(self, db):
        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        client = self._make_client(existing=None, picture_url="https://cdn.example.com/photo.jpg")
        orig_commit = db.commit
        db.commit = lambda: None
        try:
            with patch("features.physique.service.get_hevy_client", return_value=client):
                upload_photo(user_id, "2024-05-02", self._jpeg_bytes(), "image/jpeg")
        finally:
            db.commit = orig_commit

        row = db.execute(
            "SELECT picture_url FROM hevy_body_measurements WHERE user_id = %s AND date = '2024-05-02'",
            (user_id,),
        ).fetchone()
        assert row is not None
        assert row["picture_url"] == "https://cdn.example.com/photo.jpg"

    def test_hevy_429_raises_rate_limit_error(self, db):
        """A 429 from Hevy's image upload endpoint maps to PhysiqueRateLimitError."""
        import httpx

        user_id = db._test_ids["user_id"]
        set_current_user_id(user_id)
        client = MagicMock()
        client.__enter__ = lambda s: s
        client.__exit__ = MagicMock(return_value=False)
        client.get_body_measurement.return_value = {"date": "2024-05-01"}
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 429
        client.upload_body_measurement_image.side_effect = httpx.HTTPStatusError(
            "rate limited", request=MagicMock(), response=resp
        )
        with patch("features.physique.service.get_hevy_client", return_value=client):
            with pytest.raises(PhysiqueRateLimitError, match="100/day"):
                upload_photo(user_id, "2024-05-01", self._jpeg_bytes(), "image/jpeg")


# ---------------------------------------------------------------------------
# iter_body_measurements 404 handling (client-level, via HevyClient)
# ---------------------------------------------------------------------------

class TestIterBodyMeasurements404:
    def test_404_on_page_1_treated_as_empty(self):
        import httpx
        from integrations.hevy.client import HevyClient

        client = HevyClient.__new__(HevyClient)
        client._on_unauthorized = None

        def fake_request(method, path, **kwargs):
            resp = MagicMock(spec=httpx.Response)
            resp.status_code = 404
            raise httpx.HTTPStatusError("not found", request=MagicMock(), response=resp)

        client._request = fake_request
        assert list(client.iter_body_measurements()) == []

    def test_404_on_page_2_reraises(self):
        import httpx
        from integrations.hevy.client import HevyClient

        client = HevyClient.__new__(HevyClient)
        client._on_unauthorized = None
        call_count = 0

        def fake_request(method, path, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                resp = MagicMock()
                resp.json.return_value = {"body_measurements": [{"date": "2024-01-01"}], "page_count": 2}
                resp.raise_for_status.return_value = None
                return resp
            resp = MagicMock(spec=httpx.Response)
            resp.status_code = 404
            raise httpx.HTTPStatusError("not found", request=MagicMock(), response=resp)

        client._request = fake_request
        it = client.iter_body_measurements()
        next(it)  # consume page 1
        with pytest.raises(httpx.HTTPStatusError):
            next(it)
