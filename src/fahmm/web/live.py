"""Incremental 16 kHz PCM. The session lock serializes retries, close and expiry."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing

import numpy as np
from flask import abort, jsonify, request

from fahmm.speakers import RATE, SpeakerRoster

# Covers the bounded transcript, SQLite journal and final JSON. PCM is never written.
RESERVATION = 8 * 1024**2


def register_live(app, directory, owner_id, queue, inference, minimum_free_bytes, metrics):
    def folder_for(run):
        return directory / owner_id() / run.hex

    def release_unused_model():
        release = getattr(inference, "release_idle_whisper", None)
        if release and not next(directory.glob("*/*/live.sqlite3"), None):
            release()

    @app.post("/api/live")
    def open_live():
        owner = owner_id()
        parent = directory / owner
        if sum(1 for _ in parent.glob("*/live.sqlite3")) >= 4:
            return jsonify(error="Phiên này đang có bốn bản ghi trực tiếp."), 429
        run = uuid.uuid4()
        if not queue.reserve_upload(
            owner,
            run.hex,
            RESERVATION,
            per_session=app.config["WEB_SESSION_UPLOAD_LIMIT"],
            total=app.config["WEB_TOTAL_UPLOAD_LIMIT"],
        ):
            return jsonify(error="Hết dung lượng tạm cho phiên âm trực tiếp."), 429
        folder = folder_for(run)
        try:
            folder.mkdir(parents=True)
            with closing(sqlite3.connect(folder / "live.sqlite3")) as db:
                db.executescript("""
                    CREATE TABLE state (seq INTEGER, frames INTEGER, rows INTEGER, voices TEXT);
                    INSERT INTO state VALUES (0,0,0,'[]');
                    CREATE TABLE chunks (seq INTEGER PRIMARY KEY, digest TEXT, segments TEXT);
                """)
        except Exception:
            (folder / "live.sqlite3").unlink(missing_ok=True)
            queue.release_upload(owner, run.hex)
            raise
        return jsonify(runId=str(run)), 201

    @app.post("/api/live/<uuid:run>/chunks/<int:seq>")
    def chunk(run, seq):
        path = folder_for(run) / "live.sqlite3"
        if not path.is_file():
            abort(404)
        size = request.content_length
        if (
            request.mimetype != "application/octet-stream"
            or not size
            or size % 2
            or size > 12 * RATE * 2
        ):
            abort(400)
        raw = request.get_data(cache=False)
        if len(raw) != size:
            abort(400)
        digest = hashlib.sha256(raw).hexdigest()
        with closing(sqlite3.connect(path)) as db:
            expected, frames, count, voices = db.execute("SELECT * FROM state").fetchone()
            if seq != expected:
                old = (
                    db.execute("SELECT digest,segments FROM chunks WHERE seq=?", (seq,)).fetchone()
                    if seq < expected
                    else None
                )
                if old and old[0] == digest:
                    return jsonify(segments=json.loads(old[1]))
                return jsonify(error="Thứ tự hoặc nội dung đoạn âm thanh đã thay đổi."), 409
            if (
                frames + size // 2 > RATE * 4 * 3600
                or path.stat().st_size > RESERVATION // 2
                or seq >= 4000
            ):
                return jsonify(error="Đã đạt giới hạn của bản phiên âm trực tiếp."), 413
            audio = np.frombuffer(raw, dtype="<i2").astype("f") / 32768
            roster = SpeakerRoster(json.loads(voices))
            try:
                rows = (
                    inference.live_chunk(audio, roster, minimum_free_bytes) if np.any(audio) else []
                )
            except MemoryError:
                return jsonify(error="Máy chủ thiếu RAM để phiên âm trực tiếp."), 503
            except BlockingIOError:
                return jsonify(error="Máy chủ đang phiên âm một đoạn khác."), 429
            result = [
                {
                    **row,
                    "id": count + n,
                    "start": frames / RATE + row["start"],
                    "end": frames / RATE + row["end"],
                }
                for n, row in enumerate(rows, 1)
            ]
            with db:
                db.execute(
                    "INSERT INTO chunks VALUES (?,?,?)",
                    (seq, digest, json.dumps(result, ensure_ascii=False)),
                )
                db.execute(
                    "UPDATE state SET seq=?,frames=?,rows=?,voices=?",
                    (
                        seq + 1,
                        frames + len(audio),
                        count + len(result),
                        json.dumps(roster.snapshot()),
                    ),
                )
        return jsonify(segments=result)

    @app.post("/api/live/<uuid:run>/finish")
    def finish(run):
        owner, folder = owner_id(), folder_for(run)
        if queue.get(owner, run.hex):
            return jsonify(jobId=run.hex)
        path = folder / "live.sqlite3"
        if not path.is_file():
            abort(404)
        data = request.get_json(silent=True)
        with closing(sqlite3.connect(path)) as db:
            seq, frames, count = db.execute("SELECT seq,frames,rows FROM state").fetchone()
            if (
                not isinstance(data, dict)
                or type(data.get("chunks")) is not int
                or data["chunks"] != seq
            ):
                abort(409)
            if not count:
                return jsonify(error="Chưa nhận được lời nói trong bản ghi."), 422
            rows = [
                row
                for (payload,) in db.execute("SELECT segments FROM chunks ORDER BY seq")
                for row in json.loads(payload)
            ]
        result = folder / "result.json"
        result.write_text(
            json.dumps(
                {"segments": rows, "duration": frames / RATE, "language": "vi"}, ensure_ascii=False
            ),
            encoding="utf-8",
        )
        try:
            queue.publish_live_transcript(owner, run.hex)
        except ValueError:
            result.unlink(missing_ok=True)
            return jsonify(error="Đã đạt giới hạn số tác vụ trong phiên."), 429
        path.unlink()
        release_unused_model()
        if metrics:
            metrics.increment("transcribe")
            metrics.increment("completed")
        return jsonify(jobId=run.hex)

    @app.delete("/api/live/<uuid:run>")
    def discard(run):
        folder = folder_for(run)
        path = folder / "live.sqlite3"
        if path.exists() and not queue.get(owner_id(), run.hex):
            path.unlink()
            (folder / "result.json").unlink(missing_ok=True)
            folder.rmdir()
            release_unused_model()
            queue.release_upload(owner_id(), run.hex)
        return "", 204
