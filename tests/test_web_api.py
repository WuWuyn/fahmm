import io

import pytest

pytest.importorskip("flask")

from fahmm.web.api import create_app


class FakeInference:
    def transcribe(self, audio, *, cancelled=lambda: False):
        assert audio.read_bytes() == b"synthetic audio"
        return {
            "segments": [{"id": 3, "start": 2.0, "end": 3.0, "text": "Nội dung mẫu"}],
            "duration": 3.0,
            "language": "vi",
        }

    def summarize(self, segments, *, cancelled=lambda: False):
        assert segments[0]["text"] == "Nội dung mẫu"
        return "Bản nháp thử nghiệm [00:02]"


def test_anonymous_sessions_transcribe_and_create_source_linked_draft(tmp_path):
    app = create_app(tmp_path, FakeInference(), minimum_free_bytes=0)
    app.testing = True
    client, other = app.test_client(), app.test_client()
    session_response = client.get("/api/session")
    assert session_response.status_code == 200
    assert session_response.json["apiVersion"] == 3
    assert other.get("/api/session").status_code == 200
    response = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert response.status_code == 202
    job_id = response.json["jobId"]
    assert other.get(f"/api/jobs/{job_id}").status_code == 404
    assert app.extensions["fahmm_worker"].run_once()
    assert client.get(f"/api/jobs/{job_id}").json["result"]["segments"][0]["text"] == "Nội dung mẫu"
    response = client.post(
        "/api/minutes",
        json={"transcriptionJobId": job_id},
        headers={"X-Fahmm-Request": "1"},
    )
    assert response.status_code == 202
    minutes_id = response.json["jobId"]
    assert app.extensions["fahmm_worker"].run_once()
    result = client.get(f"/api/jobs/{minutes_id}")
    assert result.json["state"] == "completed"
    assert result.json["result"]["draft"].endswith("[00:02]")
    assert result.headers["Cache-Control"] == "no-store"


def test_mutations_require_session_and_same_origin_custom_header(tmp_path):
    app = create_app(tmp_path, FakeInference())
    client = app.test_client()
    assert client.post("/api/minutes", json={}).status_code == 403
    assert client.post("/api/minutes", json={}, headers={"X-Fahmm-Request": "1"}).status_code == 401
    client.get("/api/session")
    assert (
        client.post(
            "/api/minutes",
            json={},
            headers={"X-Fahmm-Request": "1", "Origin": "https://other.example"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/minutes",
            json={"transcriptionJobId": "../../data"},
            headers={"X-Fahmm-Request": "1"},
        ).status_code
        == 400
    )


def test_local_dev_proxy_allows_only_the_configured_origin(tmp_path):
    app = create_app(tmp_path, FakeInference(), allowed_origin="http://127.0.0.1:1438")
    client = app.test_client()
    client.get("/api/session")
    headers = {"X-Fahmm-Request": "1", "Origin": "http://127.0.0.1:1438"}
    allowed = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers=headers,
    )
    assert allowed.status_code == 202
    headers["Origin"] = "http://127.0.0.1:9999"
    assert client.delete("/api/jobs/" + allowed.json["jobId"], headers=headers).status_code == 403


def test_rejects_unsupported_file_and_a_second_job_in_same_session(tmp_path):
    app = create_app(tmp_path, FakeInference())
    client = app.test_client()
    client.get("/api/session")

    def upload(name):
        return client.post(
            "/api/transcriptions",
            data={"audio": (io.BytesIO(b"synthetic audio"), name)},
            headers={"X-Fahmm-Request": "1"},
        )

    assert upload("script.exe").status_code == 400
    assert upload("meeting.mp3").status_code == 202
    assert upload("second.wav").status_code == 429


def test_worker_refuses_to_start_when_system_memory_is_low(tmp_path, monkeypatch):
    monkeypatch.setattr("fahmm.web.api.available_bytes", lambda **_kwargs: 0)
    app = create_app(tmp_path, FakeInference(), minimum_free_bytes=1024)
    client = app.test_client()
    client.get("/api/session")
    response = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert app.extensions["fahmm_worker"].run_once()
    status = client.get(f"/api/jobs/{response.json['jobId']}").json
    assert status["state"] == "failed"
    assert "RAM" in status["error"]


def test_worker_error_does_not_disclose_internal_exception(tmp_path):
    class FailingInference:
        def transcribe(self, _audio, *, cancelled=lambda: False):
            raise RuntimeError("private path or transcript")

    app = create_app(tmp_path, FailingInference(), minimum_free_bytes=0)
    client = app.test_client()
    client.get("/api/session")
    response = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert app.extensions["fahmm_worker"].run_once()
    status = client.get(f"/api/jobs/{response.json['jobId']}")
    assert status.json["state"] == "failed"
    assert "private" not in status.get_data(as_text=True)


def test_expired_session_cleans_only_after_active_job_finishes(tmp_path):
    now = [100.0]
    app = create_app(
        tmp_path,
        FakeInference(),
        minimum_free_bytes=0,
        session_idle_seconds=10,
        clock=lambda: now[0],
    )
    client = app.test_client()
    client.get("/api/session")
    with client.session_transaction() as cookie:
        owner = cookie["owner"]
    created = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    folder = tmp_path / "sessions" / owner
    assert folder.is_dir()
    now[0] = 111.0
    assert client.get("/api/jobs/" + created.json["jobId"]).status_code == 401
    assert app.extensions["fahmm_sessions"].cleanup() == 0
    assert folder.exists()
    assert app.extensions["fahmm_worker"].run_once()
    assert app.extensions["fahmm_sessions"].cleanup() == 1
    assert not folder.exists()
    assert client.get("/api/session").status_code == 200
    assert client.get("/api/jobs/" + created.json["jobId"]).status_code == 404


def test_cleanup_does_not_delete_a_session_refreshed_after_listing(tmp_path, monkeypatch):
    now = [100.0]
    app = create_app(tmp_path, FakeInference(), session_idle_seconds=10, clock=lambda: now[0])
    client = app.test_client()
    client.get("/api/session")
    with client.session_transaction() as cookie:
        owner = cookie["owner"]
    queue = app.extensions["fahmm_queue"]
    monkeypatch.setattr(queue, "expired_sessions", lambda _: [owner])
    assert app.extensions["fahmm_sessions"].cleanup() == 0
    assert client.get("/api/session").status_code == 200


def test_minutes_accept_transcript_edits_and_reject_changed_identifiers(tmp_path):
    class EditedInference(FakeInference):
        def summarize(self, segments, *, cancelled=lambda: False):
            assert segments[0]["text"] == "Đã sửa sau khi nghe lại"
            assert segments[0]["start"] == 2.0
            return "Tóm tắt đã sửa [00:02]"

    app = create_app(tmp_path, EditedInference(), minimum_free_bytes=0)
    client = app.test_client()
    client.get("/api/session")
    created = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert app.extensions["fahmm_worker"].run_once()
    headers = {"X-Fahmm-Request": "1"}
    previous = created.json["jobId"]
    invalid = client.post(
        "/api/minutes",
        json={"transcriptionJobId": previous, "edits": [{"id": 4, "text": "wrong"}]},
        headers=headers,
    )
    assert invalid.status_code == 400
    response = client.post(
        "/api/minutes",
        json={
            "transcriptionJobId": previous,
            "edits": [{"id": 3, "text": "Đã sửa sau khi nghe lại"}],
        },
        headers=headers,
    )
    assert response.status_code == 202
    assert app.extensions["fahmm_worker"].run_once()
    assert (
        client.get("/api/jobs/" + response.json["jobId"]).json["result"]["draft"]
        == "Tóm tắt đã sửa [00:02]"
    )


def test_cancel_queued_job_is_scoped_to_its_session(tmp_path):
    app = create_app(tmp_path, FakeInference(), minimum_free_bytes=0)
    owner, other = app.test_client(), app.test_client()
    owner.get("/api/session")
    other.get("/api/session")
    headers = {"X-Fahmm-Request": "1"}
    created = owner.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers=headers,
    )
    job_url = "/api/jobs/" + created.json["jobId"]
    assert other.delete(job_url, headers=headers).status_code == 404
    assert owner.delete(job_url, headers=headers).status_code == 200
    assert owner.get(job_url).json["state"] == "cancelled"
    assert not app.extensions["fahmm_worker"].run_once()


def test_explicit_session_end_refuses_active_work_then_removes_its_data(tmp_path):
    app = create_app(tmp_path, FakeInference(), minimum_free_bytes=0)
    client = app.test_client()
    client.get("/api/session")
    with client.session_transaction() as cookie:
        owner = cookie["owner"]
    headers = {"X-Fahmm-Request": "1"}
    created = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers=headers,
    )
    folder = tmp_path / "sessions" / owner
    assert folder.exists()
    assert client.delete("/api/session", headers=headers).status_code == 409
    assert folder.exists()
    assert client.delete("/api/jobs/" + created.json["jobId"], headers=headers).status_code == 200
    assert client.delete("/api/session", headers=headers).status_code == 200
    assert not folder.exists()
    assert client.get("/api/jobs/" + created.json["jobId"]).status_code == 401


def test_upload_quota_checked_before_accepting_body(tmp_path):
    app = create_app(tmp_path, FakeInference(), minimum_free_bytes=0)
    app.config["WEB_SESSION_UPLOAD_LIMIT"] = 1
    client = app.test_client()
    client.get("/api/session")
    result = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert result.status_code == 429
    assert "dung lượng" in result.json["error"]
    assert list((tmp_path / "upload-spool").iterdir()) == []
    assert list((tmp_path / "sessions").iterdir()) == []


def test_large_multipart_spools_inside_managed_root_and_closes_after_request(tmp_path):
    app = create_app(tmp_path, FakeInference(), minimum_free_bytes=0)
    client = app.test_client()
    client.get("/api/session")
    response = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"x" * 1_100_000), "meeting.wav")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert response.status_code == 202
    assert list((tmp_path / "upload-spool").iterdir()) == []


def test_running_cancellation_waits_for_worker_to_stop(tmp_path):
    import threading

    entered, resume = threading.Event(), threading.Event()

    class WaitingInference:
        def transcribe(self, _audio, *, cancelled=lambda: False):
            entered.set()
            assert resume.wait(5)
            if cancelled():
                raise InterruptedError("cancelled")
            return {"segments": []}

    app = create_app(tmp_path, WaitingInference(), minimum_free_bytes=0)
    client = app.test_client()
    client.get("/api/session")
    headers = {"X-Fahmm-Request": "1"}
    created = client.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "meeting.wav")},
        headers=headers,
    )
    job_url = "/api/jobs/" + created.json["jobId"]
    worker = threading.Thread(target=app.extensions["fahmm_worker"].run_once, daemon=True)
    worker.start()
    try:
        assert entered.wait(5)
        assert client.delete(job_url, headers=headers).status_code == 200
        assert client.get(job_url).json["state"] == "cancelling"
    finally:
        resume.set()
        worker.join(5)
    assert not worker.is_alive()
    assert client.get(job_url).json["state"] == "cancelled"


def test_full_http_roundtrip_with_simulated_whisper_and_qwen(tmp_path):
    import threading
    from dataclasses import dataclass

    import requests
    from werkzeug.serving import make_server

    from fahmm.web.engine import WebInference

    @dataclass
    class Row:
        id: int = 1
        start: float = 4.0
        end: float = 5.0
        text: str = "Các thành viên thảo luận kế hoạch triển khai."

    @dataclass
    class Info:
        duration: float = 5.0
        detected_language: str = "vi"

    class StubASR:
        def transcribe(self, audio, model, language):
            assert audio.read_bytes() == b"audio gia lap"
            return iter([Row()]), Info()

    class StubLLM:
        def generate(self, model, prompt, *, form):
            assert "[1]" in prompt
            assert form is True
            return {
                "summary": "Mọi người đã trao đổi về kế hoạch triển khai công việc tiếp theo.",
                "source_ids": [1],
                "items": [],
            }

    inference = WebInference(
        tmp_path / "model", "http://localhost", asr=StubASR(), client=StubLLM()
    )
    app = create_app(tmp_path / "data", inference, minimum_free_bytes=0)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    client = requests.Session()
    client.trust_env = False
    try:
        assert client.get(base + "/api/session", timeout=5).status_code == 200
        created = client.post(
            base + "/api/transcriptions",
            files={"audio": ("sample.wav", b"audio gia lap")},
            headers={"X-Fahmm-Request": "1"},
            timeout=5,
        )
        assert created.status_code == 202
        assert app.extensions["fahmm_worker"].run_once()
        assert (
            client.get(base + "/api/jobs/" + created.json()["jobId"], timeout=5).json()["state"]
            == "completed"
        )
        minutes = client.post(
            base + "/api/minutes",
            json={"transcriptionJobId": created.json()["jobId"]},
            headers={"X-Fahmm-Request": "1"},
            timeout=5,
        )
        assert minutes.status_code == 202
        assert app.extensions["fahmm_worker"].run_once()
        output = client.get(base + "/api/jobs/" + minutes.json()["jobId"], timeout=5).json()
        assert "MEETING MINUTES" in output["result"]["draft"]
        assert "Nguồn: 00:04" not in output["result"]["draft"]
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=5)


def test_report_uses_session_documents_and_edited_transcript(tmp_path):
    class ReportInference(FakeInference):
        def report(self, documents, transcript, *, cancelled=lambda: False):
            assert len(documents) == 1
            assert documents[0].read_text(encoding="utf-8") == "Tài liệu thử"
            assert transcript[0]["text"] == "Phiên âm đã sửa"
            return {"report": "# Báo cáo thử", "factCount": 1, "warningCount": 0}

    app = create_app(tmp_path, ReportInference(), minimum_free_bytes=0)
    owner, other = app.test_client(), app.test_client()
    owner.get("/api/session")
    other.get("/api/session")
    headers = {"X-Fahmm-Request": "1"}
    transcription = owner.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "audio.wav")},
        headers=headers,
    )
    assert app.extensions["fahmm_worker"].run_once()
    response = owner.post(
        "/api/reports",
        data={
            "documents": (io.BytesIO("Tài liệu thử".encode()), "report.txt"),
            "transcriptionJobId": transcription.json["jobId"],
            "transcriptEdits": '[{"id":3,"text":"Phiên âm đã sửa"}]',
        },
        headers=headers,
    )
    assert response.status_code == 202
    assert other.get("/api/jobs/" + response.json["jobId"]).status_code == 404
    assert app.extensions["fahmm_worker"].run_once()
    status = owner.get("/api/jobs/" + response.json["jobId"]).json
    assert status["state"] == "completed"
    assert status["result"]["report"] == "# Báo cáo thử"


def test_report_rejects_unsupported_documents_and_foreign_transcripts(tmp_path):
    app = create_app(tmp_path, FakeInference(), minimum_free_bytes=0)
    owner, other = app.test_client(), app.test_client()
    owner.get("/api/session")
    other.get("/api/session")
    headers = {"X-Fahmm-Request": "1"}
    bad = owner.post(
        "/api/reports", data={"documents": (io.BytesIO(b"bad"), "file.exe")}, headers=headers
    )
    assert bad.status_code == 400
    transcription = owner.post(
        "/api/transcriptions",
        data={"audio": (io.BytesIO(b"synthetic audio"), "audio.wav")},
        headers=headers,
    )
    assert app.extensions["fahmm_worker"].run_once()
    foreign = other.post(
        "/api/reports", data={"transcriptionJobId": transcription.json["jobId"]}, headers=headers
    )
    assert foreign.status_code == 404


def test_report_http_adapter_runs_original_pipeline_with_simulated_qwen(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from fahmm.reports import llm
    from fahmm.web.engine import WebInference

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    def get(url, **_kwargs):
        assert url == "http://local-ollama/api/ps"
        return Response({"models": []})

    def post(url, **kwargs):
        assert url == "http://local-ollama/api/chat"
        assert "Người phụ trách: Lan." in kwargs["json"]["messages"][1]["content"]
        content = {
            "facts": [{"field": "phu_trach", "value": "Lan", "quote": "Người phụ trách: Lan."}]
        }
        return Response(
            {
                "message": {"content": json.dumps(content, ensure_ascii=False)},
                "eval_count": 3,
                "eval_duration": 1_000_000_000,
            }
        )

    monkeypatch.setattr(llm.HTTP, "get", get)
    monkeypatch.setattr(llm.HTTP, "post", post)
    monkeypatch.setattr(
        llm.psutil, "virtual_memory", lambda: SimpleNamespace(available=8 * 1024**3)
    )
    engine = WebInference(tmp_path / "whisper", "http://local-ollama")
    app = create_app(tmp_path / "session-data", engine, minimum_free_bytes=0)
    client = app.test_client()
    client.get("/api/session")
    created = client.post(
        "/api/reports",
        data={"documents": (io.BytesIO("Người phụ trách: Lan.".encode()), "report.txt")},
        headers={"X-Fahmm-Request": "1"},
    )
    assert created.status_code == 202
    assert app.extensions["fahmm_worker"].run_once()
    status = client.get("/api/jobs/" + created.json["jobId"]).json
    assert status["state"] == "completed"
    assert status["result"]["factCount"] == 1
    assert "Người phụ trách: Lan." in status["result"]["report"]


def test_exports_are_session_scoped_and_word_contains_edited_text(tmp_path):
    from docx import Document
    from openpyxl import load_workbook

    class ExportInference:
        def report(self, _documents, _transcript, *, cancelled=lambda: False):
            data = {
                "facts": [
                    {
                        "file": "sample.txt",
                        "location": "1",
                        "quote": "=Lan",
                        "field": "phu_trach",
                        "value": "=Lan",
                    }
                ],
                "warnings": [],
            }
            return {"report": "Bản gốc", "factCount": 1, "warningCount": 0, "_reportData": data}

    app = create_app(tmp_path, ExportInference(), minimum_free_bytes=0)
    owner, other = app.test_client(), app.test_client()
    owner.get("/api/session")
    other.get("/api/session")
    headers = {"X-Fahmm-Request": "1"}
    created = owner.post(
        "/api/reports", data={"documents": (io.BytesIO(b"sample"), "sample.txt")}, headers=headers
    )
    assert app.extensions["fahmm_worker"].run_once()
    job_url = "/api/jobs/" + created.json["jobId"]
    status = owner.get(job_url).json
    assert "_reportData" not in status["result"]
    assert other.get(job_url + "/export.xlsx").status_code == 404
    assert (
        other.post(
            job_url + "/export.docx", json={"text": "forbidden"}, headers=headers
        ).status_code
        == 404
    )
    word = owner.post(
        job_url + "/export.docx", json={"text": "Nội dung đã chỉnh sửa"}, headers=headers
    )
    assert word.status_code == 200
    assert "Nội dung đã chỉnh sửa" in "\n".join(
        p.text for p in Document(io.BytesIO(word.data)).paragraphs
    )
    excel = owner.get(job_url + "/export.xlsx")
    assert excel.status_code == 200
    workbook = load_workbook(io.BytesIO(excel.data), data_only=False)
    assert workbook["Chi tiết nguồn"]["E2"].value == "'=Lan"
    assert (
        owner.post(job_url + "/export.docx", json={"text": "\u0000"}, headers=headers).status_code
        == 400
    )
