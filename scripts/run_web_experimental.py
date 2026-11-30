"""Run the unfinished web API locally for synthetic-data development only."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from fahmm.web.api import create_app
from fahmm.web.engine import WebInference


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--whisper-dir", type=Path, required=True)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    parser.add_argument("--port", type=int, default=1427)
    parser.add_argument("--allowed-origin", default="http://127.0.0.1:1428")
    args = parser.parse_args()
    if not args.whisper_dir.is_dir():
        parser.error("--whisper-dir must be an existing local model directory")
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    origin = urlsplit(args.allowed_origin)
    if (
        origin.scheme != "http"
        or origin.hostname != "127.0.0.1"
        or origin.port is None
        or origin.path
        or origin.query
        or origin.fragment
        or origin.username
        or origin.password
    ):
        parser.error("--allowed-origin must be an explicit http://127.0.0.1:PORT origin")
    # TemporaryDirectory is not RAM-only on Windows and can remain after a crash.
    with tempfile.TemporaryDirectory(prefix="fahmm-web-experimental-") as directory:
        app = create_app(
            Path(directory),
            WebInference(args.whisper_dir, args.ollama_url, args.model),
            start_worker=True,
            allowed_origin=args.allowed_origin,
        )
        print(f"Development API: http://127.0.0.1:{args.port} (synthetic data only)", flush=True)
        app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
