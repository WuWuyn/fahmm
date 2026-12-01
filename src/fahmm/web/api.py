"""Local-only experimental HTTP adapter for an anonymous browser session.

This adapter is not ready for Internet deployment. It does not implement
distributed workers or all user-facing production security controls.
Do not expose it through a public proxy.
"""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Request, abort, g, jsonify, request, send_file, session
from werkzeug.utils import secure_filename

from fahmm.web.jobs import JobQueue
from fahmm.web.lifecycle import Sessions
from fahmm.web.memory import available_bytes

_IDENTIFIER = re.compile(r"^[0-9a-f]{32}$")
_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".webm", ".ogg"}
_REPORT_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".txt", ".md"}


class WebWorker:
    def __init__(
        self,
        root: Path,
        queue: JobQueue,
        inference,
        minimum_free_bytes: int,
        metrics=None,
    ):
        self.root, self.queue, self.inference = root, queue, inference
        self.minimum_free_bytes = minimum_free_bytes
        self.metrics = metrics

    def finish(self, job, state: str) -> None:
        if self.queue.finish(job.id, job.lease_token, state) and self.metrics:
            final = self.queue.get(job.owner_id, job.id)
            if final and final.state in {"completed", "failed", "cancelled"}:
                self.metrics.increment(final.state)

    def run_once(self) -> bool:
        job = self.queue.claim()
        if job is None:
            return False
        assert job.lease_token is not None
        folder = self.root / "sessions" / job.owner_id / job.resource_id
        cancelled = lambda: self.queue.cancellation_requested(job.id, job.lease_token) is not False
        try:
            if (
                available_bytes(require_cgroup=os.environ.get("FAHMM_WEB_REQUIRE_CGROUP") == "1")
                < self.minimum_free_bytes
            ):
                (folder / "error.json").write_text(
                    json.dumps(
                        {"error": "Không đủ RAM trống để bắt đầu xử lý."},
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                self.finish(job, "failed")
                return True
            if job.kind == "transcribe":
                audio = next(folder.glob("audio.*"))
                result = self.inference.transcribe(audio, cancelled=cancelled)
            elif job.kind == "minutes":
                segments = json.loads((folder / "transcript.json").read_text(encoding="utf-8"))
                result = {"draft": self.inference.summarize(segments, cancelled=cancelled)}
            elif job.kind == "report":
                documents = (
                    sorted((folder / "documents").iterdir())
                    if (folder / "documents").exists()
                    else []
                )
                transcript_file = folder / "transcript.json"
                transcript = (
                    json.loads(transcript_file.read_text(encoding="utf-8"))
                    if transcript_file.exists()
                    else None
                )
                result = self.inference.report(documents, transcript, cancelled=cancelled)
            else:
                raise ValueError("Unsupported job")
            if self.queue.cancellation_requested(job.id, job.lease_token):
                self.finish(job, "cancelled")
                return True
            (folder / "result.json").write_text(
                json.dumps(result, ensure_ascii=False), encoding="utf-8"
            )
            self.finish(job, "completed")
        except InterruptedError:
            self.finish(job, "cancelled")
        except Exception:
            # Backend/model errors may include private paths or meeting content.
            self.finish(job, "failed")
        return True


def create_app(
    root: Path,
    inference,
    *,
    start_worker: bool = False,
    minimum_free_bytes: int = 5 * 1024**3,
    session_idle_seconds: int = 2 * 60 * 60,
    clock=time.time,
    allowed_origin: str | None = None,
    metrics=None,
) -> Flask:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    spool_root = root / "upload-spool"
    spool_root.mkdir(exist_ok=True)
    app = Flask(__name__)

    class TemporaryUploadRequest(Request):
        def _get_file_stream(
            self, total_content_length, content_type, filename=None, content_length=None
        ):
            return tempfile.SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b", dir=spool_root)

    app.request_class = TemporaryUploadRequest
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=256 * 1024 * 1024,
        WEB_SESSION_UPLOAD_LIMIT=512 * 1024 * 1024,
        WEB_TOTAL_UPLOAD_LIMIT=2 * 1024 * 1024 * 1024,
    )
    queue = JobQueue(root / "queue.sqlite3", max_running=1)
    sessions = Sessions(root, queue, idle_seconds=session_idle_seconds, clock=clock)
    worker = WebWorker(root, queue, inference, minimum_free_bytes, metrics)
    app.extensions["fahmm_queue"] = queue
    app.extensions["fahmm_worker"] = worker
    app.extensions["fahmm_sessions"] = sessions

    if start_worker:

        def work() -> None:
            while True:
                if not worker.run_once():
                    threading.Event().wait(0.5)

        threading.Thread(target=work, daemon=True, name="fahmm-web-worker").start()

        def sweep() -> None:
            while True:
                threading.Event().wait(60)
                sessions.cleanup()
                release = getattr(inference, "release_idle_whisper", None)
                if release:
                    release(idle_seconds=60)
                if metrics:
                    metrics.prune()

        threading.Thread(target=sweep, daemon=True, name="fahmm-web-cleanup").start()

    @app.before_request
    def protect_request():
        if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
            if request.headers.get("X-Fahmm-Request") != "1":
                abort(403)
            origin = request.headers.get("Origin")
            if origin:
                parsed = urlsplit(origin)
                same_origin = parsed.scheme == request.scheme and parsed.netloc == request.host
                if not same_origin and origin != allowed_origin:
                    abort(403)
        if request.path.startswith("/api/") and request.path != "/api/session":
            owner = session.get("owner")
            if not isinstance(owner, str) or not _IDENTIFIER.fullmatch(owner):
                abort(401)
            lock = sessions.lock_for(owner)
            lock.acquire()
            g.fahmm_session_lock = lock
            if not sessions.touch(owner):
                abort(401)

    @app.teardown_request
    def release_session(_error):
        lock = g.pop("fahmm_session_lock", None)
        if lock is not None:
            lock.release()

    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def owner_id() -> str:
        owner = session.get("owner")
        if not isinstance(owner, str) or not _IDENTIFIER.fullmatch(owner):
            abort(401)
        return owner

    def folder_for(owner: str, resource: str) -> Path:
        if not _IDENTIFIER.fullmatch(owner) or not _IDENTIFIER.fullmatch(resource):
            abort(404)
        return root / "sessions" / owner / resource

    def apply_transcript_edits(segments: list[dict], edits):
        if edits is None:
            return segments
        if not isinstance(edits, list) or len(edits) != len(segments):
            abort(400)
        originals = {row["id"]: row for row in segments}
        revised = {}
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) != {"id", "text"}:
                abort(400)
            identifier, text = edit["id"], edit["text"]
            if (
                type(identifier) is not int
                or identifier not in originals
                or identifier in revised
                or not isinstance(text, str)
                or not text.strip()
                or len(text) > 10000
            ):
                abort(400)
            revised[identifier] = text.strip()
        if sum(len(text) for text in revised.values()) > 2_000_000:
            abort(413)
        return [{**row, "text": revised[row["id"]]} for row in segments]

    @app.get("/api/session")
    def open_session():
        owner = session.get("owner")
        if isinstance(owner, str) and _IDENTIFIER.fullmatch(owner):
            with sessions.lock_for(owner):
                if sessions.touch(owner):
                    return jsonify(
                        {
                            "ready": True,
                            "mode": "local-experimental",
                            "apiVersion": 3,
                            "idleSeconds": session_idle_seconds,
                        }
                    )
        owner = uuid.uuid4().hex
        sessions.create(owner)
        if metrics:
            metrics.increment("visits")
        session["owner"] = owner
        return jsonify(
            {
                "ready": True,
                "mode": "local-experimental",
                "apiVersion": 3,
                "idleSeconds": session_idle_seconds,
            }
        )

    @app.delete("/api/session")
    def end_session():
        owner = owner_id()
        if not sessions.end(owner):
            return jsonify({"error": "Không thể kết thúc phiên khi tác vụ đang xử lý."}), 409
        session.clear()
        return jsonify({"ended": True})

    @app.post("/api/transcriptions")
    def start_transcription():
        owner = owner_id()
        length = request.content_length
        if length is None or length <= 0:
            abort(411)
        if length > app.config["MAX_CONTENT_LENGTH"]:
            abort(413)
        resource = uuid.uuid4().hex
        # Multipart parsing and the owned copy can coexist; reserve both.
        if not queue.reserve_upload(
            owner,
            resource,
            length * 2,
            per_session=app.config["WEB_SESSION_UPLOAD_LIMIT"],
            total=app.config["WEB_TOTAL_UPLOAD_LIMIT"],
        ):
            return jsonify({"error": "Đã đạt giới hạn dung lượng dữ liệu tạm."}), 429
        folder, audio, accepted, folder_created = None, None, False, False
        try:
            upload = request.files.get("audio")
            if upload is None or not upload.filename:
                abort(400)
            suffix = Path(upload.filename).suffix.lower()
            if suffix not in _AUDIO_EXTENSIONS:
                abort(400)
            folder = folder_for(owner, resource)
            folder.mkdir(parents=True, exist_ok=False)
            folder_created = True
            audio = folder / ("audio" + suffix)
            upload.save(audio)
            if not audio.stat().st_size:
                abort(400)
            try:
                job = queue.enqueue_bounded(owner, "transcribe", resource)
            except ValueError:
                return jsonify({"error": "Hàng đợi đang bận. Vui lòng thử lại."}), 429
            accepted = True
            if metrics:
                metrics.increment("transcribe")
            return jsonify({"jobId": job.id}), 202
        finally:
            if not accepted:
                if audio is not None:
                    audio.unlink(missing_ok=True)
                if folder_created and folder is not None and folder.is_dir():
                    folder.rmdir()
                queue.release_upload(owner, resource)

    @app.post("/api/minutes")
    def start_minutes():
        owner = owner_id()
        if request.content_length is not None and request.content_length > 4 * 1024 * 1024:
            abort(413)
        data = request.get_json(silent=True)
        job_id = data.get("transcriptionJobId") if isinstance(data, dict) else None
        if not isinstance(job_id, str) or not _IDENTIFIER.fullmatch(job_id):
            abort(400)
        previous = queue.get(owner, job_id)
        if previous is None or previous.kind != "transcribe" or previous.state != "completed":
            abort(404)
        previous_folder = folder_for(owner, previous.resource_id)
        source = json.loads((previous_folder / "result.json").read_text(encoding="utf-8"))
        source["segments"] = apply_transcript_edits(source["segments"], data.get("edits"))
        resource = uuid.uuid4().hex
        folder = folder_for(owner, resource)
        folder.mkdir(parents=True, exist_ok=False)
        transcript = folder / "transcript.json"
        transcript.write_text(json.dumps(source["segments"], ensure_ascii=False), encoding="utf-8")
        try:
            job = queue.enqueue_bounded(owner, "minutes", resource)
        except ValueError:
            transcript.unlink()
            folder.rmdir()
            return jsonify({"error": "Hàng đợi đang bận. Vui lòng thử lại."}), 429
        if metrics:
            metrics.increment("minutes")
        return jsonify({"jobId": job.id}), 202

    @app.post("/api/reports")
    def start_report():
        owner = owner_id()
        length = request.content_length
        if length is None or length <= 0:
            abort(411)
        if length > app.config["MAX_CONTENT_LENGTH"]:
            abort(413)
        resource = uuid.uuid4().hex
        if not queue.reserve_upload(
            owner,
            resource,
            length * 2,
            per_session=app.config["WEB_SESSION_UPLOAD_LIMIT"],
            total=app.config["WEB_TOTAL_UPLOAD_LIMIT"],
        ):
            return jsonify({"error": "Đã đạt giới hạn dung lượng dữ liệu tạm."}), 429
        folder, document_dir, created, accepted = None, None, [], False
        folder_created = document_dir_created = False
        try:
            files = request.files.getlist("documents")
            previous_id = request.form.get("transcriptionJobId", "")
            if request.form.get("transcriptEdits") and not previous_id:
                abort(400)
            if len(files) > 10 or (not files and not previous_id):
                abort(400)
            previous = None
            if previous_id:
                if not _IDENTIFIER.fullmatch(previous_id):
                    abort(400)
                previous = queue.get(owner, previous_id)
                if (
                    previous is None
                    or previous.kind != "transcribe"
                    or previous.state != "completed"
                ):
                    abort(404)
            for upload in files:
                if (
                    not upload.filename
                    or Path(upload.filename).suffix.lower() not in _REPORT_EXTENSIONS
                ):
                    abort(400)
            folder = folder_for(owner, resource)
            folder.mkdir(parents=True, exist_ok=False)
            folder_created = True
            if files:
                document_dir = folder / "documents"
                document_dir.mkdir()
                document_dir_created = True
                for index, upload in enumerate(files, 1):
                    original = secure_filename(upload.filename or "")
                    suffix = Path(upload.filename or "").suffix.lower()
                    stem = Path(original).stem[:90] or "tai-lieu"
                    path = document_dir / f"{index:02d}-{stem}{suffix}"
                    created.append(path)
                    upload.save(path)
                    if not path.stat().st_size:
                        abort(400)
            if previous is not None:
                source = json.loads(
                    (folder_for(owner, previous.resource_id) / "result.json").read_text(
                        encoding="utf-8"
                    )
                )
                raw_edits = request.form.get("transcriptEdits")
                if raw_edits:
                    if len(raw_edits) > 4_000_000:
                        abort(413)
                    try:
                        edits = json.loads(raw_edits)
                    except (ValueError, TypeError):
                        abort(400)
                    source["segments"] = apply_transcript_edits(source["segments"], edits)
                transcript = folder / "transcript.json"
                created.append(transcript)
                transcript.write_text(
                    json.dumps(source["segments"], ensure_ascii=False), encoding="utf-8"
                )
            try:
                job = queue.enqueue_bounded(owner, "report", resource)
            except ValueError:
                return jsonify({"error": "Hàng đợi đang bận. Vui lòng thử lại."}), 429
            accepted = True
            if metrics:
                metrics.increment("report")
            return jsonify({"jobId": job.id}), 202
        finally:
            if not accepted:
                for path in created:
                    path.unlink(missing_ok=True)
                if document_dir_created and document_dir is not None and document_dir.is_dir():
                    document_dir.rmdir()
                if folder_created and folder is not None and folder.is_dir():
                    folder.rmdir()
                queue.release_upload(owner, resource)

    @app.get("/api/jobs/<job_id>")
    def job_status(job_id: str):
        owner = owner_id()
        if not _IDENTIFIER.fullmatch(job_id):
            abort(404)
        job = queue.get(owner, job_id)
        if job is None:
            abort(404)
        state = "cancelling" if job.state == "running" and job.cancel_requested else job.state
        result = {"state": state, "kind": job.kind}
        if job.state == "completed":
            public_result = json.loads(
                (folder_for(owner, job.resource_id) / "result.json").read_text(encoding="utf-8")
            )
            public_result.pop("_reportData", None)
            result["result"] = public_result
        elif job.state == "failed":
            result["error"] = "Không thể xử lý. Kiểm tra cấu hình model và thử lại."
            error_path = folder_for(owner, job.resource_id) / "error.json"
            if error_path.is_file():
                result["error"] = json.loads(error_path.read_text(encoding="utf-8"))["error"]
        return jsonify(result)

    @app.delete("/api/jobs/<job_id>")
    def cancel_job(job_id: str):
        owner = owner_id()
        if not _IDENTIFIER.fullmatch(job_id) or queue.get(owner, job_id) is None:
            abort(404)
        if not queue.request_cancel(owner, job_id):
            return jsonify({"error": "Tác vụ đã kết thúc."}), 409
        return jsonify({"requested": True})

    def completed_job(job_id: str, kinds: set[str]):
        owner = owner_id()
        if not _IDENTIFIER.fullmatch(job_id):
            abort(404)
        job = queue.get(owner, job_id)
        if job is None or job.kind not in kinds or job.state != "completed":
            abort(404)
        return job, folder_for(owner, job.resource_id)

    @app.post("/api/jobs/<job_id>/export.docx")
    def export_docx(job_id: str):
        job, _folder = completed_job(job_id, {"minutes", "report"})
        if request.content_length is not None and request.content_length > 4 * 1024 * 1024:
            abort(413)
        data = request.get_json(silent=True)
        text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 1_000_000:
            abort(400)
        if any(
            not (
                ord(char) in (9, 10, 13)
                or 0x20 <= ord(char) <= 0xD7FF
                or 0xE000 <= ord(char) <= 0xFFFD
                or 0x10000 <= ord(char) <= 0x10FFFF
            )
            for char in text
        ):
            abort(400)
        lines = text.splitlines()
        if len(lines) > 5000:
            abort(413)
        if job.kind == "minutes":
            from fahmm.docx_export import render_docx

            return send_file(
                io.BytesIO(render_docx(text)),
                mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                as_attachment=True,
                download_name="fahmm-bien-ban.docx",
                etag=False,
            )
        from docx import Document

        document = Document()
        document.add_heading(
            "Biên bản cuộc họp" if job.kind == "minutes" else "Báo cáo tổng hợp", 0
        )
        for line in lines:
            if line.startswith("## "):
                document.add_heading(line[3:], level=1)
            elif line.startswith("# "):
                document.add_heading(line[2:], level=1)
            elif line.strip():
                document.add_paragraph(line)
        output = io.BytesIO()
        document.save(output)
        output.seek(0)
        name = "fahmm-bien-ban.docx" if job.kind == "minutes" else "fahmm-bao-cao.docx"
        return send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            as_attachment=True,
            download_name=name,
            etag=False,
        )

    @app.get("/api/jobs/<job_id>/export.xlsx")
    def export_xlsx(job_id: str):
        _job, folder = completed_job(job_id, {"report"})
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        report_data = result.get("_reportData")
        if not isinstance(report_data, dict):
            abort(409)
        from fahmm.reports.export import make_excel

        output = io.BytesIO()
        make_excel(report_data, output)
        output.seek(0)
        return send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name="fahmm-du-kien-goc.xlsx",
            etag=False,
        )

    from fahmm.web.live import register_live

    register_live(app, sessions.directory, owner_id, queue, inference, minimum_free_bytes, metrics)
    return app
