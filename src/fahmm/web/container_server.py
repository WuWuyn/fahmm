"""Single-process WSGI entry for the local-only experimental container."""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from pathlib import Path

from fahmm.web.admin import create_admin_app
from fahmm.web.api import create_app
from fahmm.web.engine import WebInference
from fahmm.web.metrics import Metrics


def verify_model_hash(model_dir: Path, expected: str) -> None:
    """Refuse to start if the selected Whisper weights do not match."""
    if not expected:
        return
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise SystemExit("Invalid Whisper model SHA-256")
    try:
        with (model_dir / "model.bin").open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
    except OSError as exc:
        raise SystemExit("Cannot read Whisper model.bin") from exc
    if digest != expected:
        raise SystemExit("Whisper model.bin does not match the configured model SHA-256")


def main() -> None:
    from waitress import serve

    whisper = Path(os.environ.get("FAHMM_WHISPER_DIR", "/models/whisper"))
    if not whisper.is_dir():
        raise SystemExit("Whisper model directory is missing")
    verify_model_hash(whisper, os.environ.get("FAHMM_WHISPER_MODEL_SHA256", "").lower())
    ollama = os.environ.get("FAHMM_OLLAMA_URL", "http://ollama:11434")
    model = os.environ.get("FAHMM_QWEN_MODEL", "qwen3:4b-instruct-2507-q4_K_M")
    # The directory is under a bounded tmpfs in the experimental compose file.
    with tempfile.TemporaryDirectory(prefix="fahmm-", dir="/run/fahmm") as data_root:
        metrics = Metrics(
            Path(os.environ.get("FAHMM_STATS_DIR", "/var/lib/fahmm-stats")) / "daily.sqlite3"
        )
        app = create_app(
            Path(data_root),
            WebInference(whisper, ollama, model),
            start_worker=True,
            metrics=metrics,
        )
        admin = create_admin_app(
            metrics,
            app.extensions["fahmm_queue"],
            os.environ.get("FAHMM_ADMIN_TOKEN", ""),
        )
        threading.Thread(
            target=serve,
            args=(admin,),
            kwargs={"host": "0.0.0.0", "port": 8001, "threads": 2},
            daemon=True,
            name="fahmm-admin",
        ).start()
        serve(app, host="0.0.0.0", port=8000, threads=4, connection_limit=50)


if __name__ == "__main__":
    main()
