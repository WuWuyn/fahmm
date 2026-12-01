"""Separate, token-protected admin service; bind through a localhost tunnel."""

from __future__ import annotations

import hmac
import threading
import time
from collections import deque
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory


def create_admin_app(metrics, queue, token: str) -> Flask:
    app = Flask(__name__)
    assets = Path(__file__).parent / "admin_assets"
    valid_token = token if len(token.encode("utf-8")) >= 32 else ""
    failed: deque[float] = deque()
    lock = threading.Lock()

    @app.after_request
    def security_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/")
    def page():
        return send_from_directory(assets, "index.html")

    @app.get("/<any(admin.css,admin.js):filename>")
    def asset(filename):
        return send_from_directory(assets, filename)

    @app.get("/api/metrics")
    def dashboard():
        if not valid_token:
            return jsonify({"error": "Chưa cấu hình khóa quản trị trên máy chủ."}), 503
        now = time.monotonic()
        with lock:
            while failed and failed[0] < now - 60:
                failed.popleft()
            if len(failed) >= 15:
                return jsonify({"error": "Thử quá nhiều lần. Vui lòng chờ một phút."}), 429
            supplied = request.headers.get("Authorization", "")
            correct = hmac.compare_digest(
                supplied.encode("utf-8"), ("Bearer " + valid_token).encode("utf-8")
            )
            if not correct:
                failed.append(now)
                abort(401)
        return jsonify(metrics.snapshot(queue))

    return app
