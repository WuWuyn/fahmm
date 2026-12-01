import sqlite3
from io import BytesIO

import pytest

pytest.importorskip("flask")

from fahmm.web.admin import create_admin_app
from fahmm.web.api import create_app
from fahmm.web.metrics import Metrics


class FakeInference:
    def transcribe(self, audio, *, cancelled=lambda: False):
        return {"segments": [{"id": 0, "start": 0, "end": 1, "text": "Nội dung riêng tư"}]}


def test_admin_metrics_are_aggregate_protected_and_persistent(tmp_path):
    metrics = Metrics(tmp_path / "stats" / "daily.db")
    app = create_app(tmp_path / "data", FakeInference(), minimum_free_bytes=0, metrics=metrics)
    client = app.test_client()
    assert client.get("/api/session").status_code == 200
    assert client.get("/api/session").status_code == 200
    assert app.test_client().get("/api/session").status_code == 200
    response = client.post(
        "/api/transcriptions",
        data={"audio": (BytesIO(b"fake"), "private.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert response.status_code == 202
    admin = create_admin_app(metrics, app.extensions["fahmm_queue"], "a" * 32).test_client()
    assert admin.get("/").status_code == 200
    assert admin.get("/admin.js").status_code == 200
    assert admin.get("/api/metrics").status_code == 401
    assert (
        admin.get("/api/metrics", headers={"Authorization": "Bearer incorrect"}).status_code == 401
    )
    headers = {"Authorization": "Bearer " + "a" * 32}
    snapshot = admin.get("/api/metrics", headers=headers).json
    assert snapshot["activeSessions"] == 2
    assert snapshot["queued"] == 1
    assert snapshot["daily"][0]["visits"] == 2
    assert snapshot["daily"][0]["transcribe"] == 1
    app.extensions["fahmm_worker"].run_once()
    snapshot = admin.get("/api/metrics", headers=headers).json
    assert snapshot["daily"][0]["completed"] == 1
    assert snapshot["queued"] == 0
    assert (
        Metrics(tmp_path / "stats" / "daily.db").snapshot(app.extensions["fahmm_queue"])["daily"]
        == snapshot["daily"]
    )
    with sqlite3.connect(metrics.path) as db:
        assert [column[1] for column in db.execute("PRAGMA table_info(daily)")] == [
            "day",
            "event",
            "count",
        ]
        assert b"private" not in metrics.path.read_bytes()
    assert b"private" not in admin.get("/api/metrics", headers=headers).data


def test_admin_disabled_if_token_missing_or_too_short(tmp_path):
    metrics = Metrics(tmp_path / "stats.db")
    app = create_app(tmp_path / "data", FakeInference())
    for token in ("", "short"):
        admin = create_admin_app(metrics, app.extensions["fahmm_queue"], token).test_client()
        assert (
            admin.get("/api/metrics", headers={"Authorization": f"Bearer {token}"}).status_code
            == 503
        )
