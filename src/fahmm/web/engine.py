"""Local inference adapters for the web prototype.

The model paths and Ollama endpoint are chosen by the server, never by a
browser request. This adapter produces source-linked draft summaries, not an
approved or complete meeting record.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Any


class WebInference:
    def __init__(
        self,
        whisper_directory: Path,
        ollama_url: str,
        model: str = "qwen3:4b-instruct-2507-q4_K_M",
        *,
        asr: Any = None,
        client: Any = None,
    ) -> None:
        self.whisper_directory = Path(whisper_directory)
        self.ollama_url = ollama_url
        self.model = model
        self._asr = asr
        self._client = client
        self._whisper = None
        self.asr_lock = threading.Lock()
        self._resident_bytes = 0
        self._last_live = 0.0

    def _recognize(self, audio, roster, cancelled=lambda: False):
        from fahmm.asr import _runtime_settings
        from fahmm.speakers import RATE, voice_embedding, word_groups

        device, compute_type, beam = _runtime_settings()
        if self._whisper is None:
            from faster_whisper import WhisperModel

            from fahmm.models import validate_model_dir

            validate_model_dir(self.whisper_directory)
            self._whisper = WhisperModel(
                str(self.whisper_directory),
                device=device,
                compute_type=compute_type,
                cpu_threads=4,
                num_workers=1,
                local_files_only=True,
            )
        rows, info = self._whisper.transcribe(
            audio,
            language="vi",
            word_timestamps=True,
            vad_filter=True,
            beam_size=beam,
            condition_on_previous_text=False,
        )
        output = []
        for start, end, text in word_groups(rows):
            if cancelled():
                raise InterruptedError("Cancelled")
            start, end = max(0.0, start), min(len(audio) / RATE, end)
            if not text or end <= start:
                continue
            voice = roster.identify(voice_embedding(audio[round(start * RATE) : round(end * RATE)]))
            if (
                output
                and voice
                and output[-1]["speaker"] == voice
                and start - output[-1]["end"] < 0.5
                and end - output[-1]["start"] < 12
            ):
                output[-1]["text"] += " " + text
                output[-1]["end"] = end
            else:
                output.append(
                    {
                        "id": len(output) + 1,
                        "start": start,
                        "end": end,
                        "text": text,
                        "speaker": voice,
                    }
                )
        return {"segments": output, "duration": len(audio) / RATE, "language": info.language}

    def _unload_whisper(self):
        if self._whisper is None:
            return
        import gc
        import sys

        self._whisper.model.unload_model()
        self._whisper = None
        self._resident_bytes = 0
        gc.collect()
        if sys.platform.startswith("linux"):
            # Return freed native inference arenas to the container's memory budget.
            import ctypes

            trim = getattr(ctypes.CDLL(None), "malloc_trim", None)
            if trim is not None:
                trim(0)

    def release_idle_whisper(self, idle_seconds=0):
        if self.asr_lock.acquire(blocking=False):
            try:
                if time.monotonic() - self._last_live >= idle_seconds:
                    self._unload_whisper()
            finally:
                self.asr_lock.release()

    def live_chunk(self, audio, roster, minimum_free_bytes):
        import psutil

        from fahmm.web.memory import available_bytes

        if not self.asr_lock.acquire(blocking=False):
            raise BlockingIOError("ASR busy")
        try:
            # Credit only resident memory measured when this model was loaded.
            # Each new chunk still needs headroom for native inference buffers.
            reserve = max(
                min(minimum_free_bytes, 1024**3), minimum_free_bytes - self._resident_bytes
            )
            if (
                available_bytes(require_cgroup=os.environ.get("FAHMM_WEB_REQUIRE_CGROUP") == "1")
                < reserve
            ):
                raise MemoryError
            cold = self._whisper is None
            process = psutil.Process()
            before = process.memory_info().rss
            rows = self._recognize(audio, roster)["segments"]
            if cold:
                self._resident_bytes = max(0, process.memory_info().rss - before)
            self._last_live = time.monotonic()
            return rows
        finally:
            self.asr_lock.release()

    def transcribe(self, audio_path: Path, *, cancelled=lambda: False) -> dict:
        if cancelled():
            raise InterruptedError("Cancelled")
        if self._asr is None:
            from faster_whisper.audio import decode_audio

            from fahmm.speakers import SpeakerRoster

            with self.asr_lock:
                try:
                    result = self._recognize(
                        decode_audio(str(audio_path)), SpeakerRoster(), cancelled
                    )
                finally:
                    self._unload_whisper()
            if not result["segments"]:
                raise ValueError("No speech was detected")
            return result
        rows, info = self._asr.transcribe(audio_path, self.whisper_directory, "vi")
        segments = []
        for row in rows:
            if cancelled():
                raise InterruptedError("Cancelled")
            segments.append(asdict(row))
        if cancelled():
            raise InterruptedError("Cancelled")
        if not segments:
            raise ValueError("No speech was detected")
        return {"segments": segments, "duration": info.duration, "language": info.detected_language}

    def summarize(self, segments: list[dict], *, cancelled=lambda: False) -> str:
        from fahmm.local_llm import OllamaClient, _chunks, _form_items, _prompt, _summary
        from fahmm.meeting_export import render_minutes
        from fahmm.minutes_domain import new_claim, new_domain_content

        if not segments:
            raise ValueError("Transcript is empty")
        if self._client is None:
            self._client = OllamaClient(self.ollama_url)
        chunks = _chunks(segments)
        if len(chunks) > 80:
            raise ValueError("Transcript exceeds the supported limit")
        by_id = {int(row["id"]): row for row in segments}
        content = new_domain_content()
        content["format"] = "denso_warehouse"
        sections = content["domain"]["sections"]
        for chunk in chunks:
            if cancelled():
                raise InterruptedError("Cancelled")
            source = "\n".join(f"[{row['id']}] {row['text']}" for row in chunk)
            response = self._client.generate(
                self.model, _prompt(chunk, "general", form=True), form=True
            )
            if cancelled():
                raise InterruptedError("Cancelled")
            summary = _summary(response, {row["id"] for row in chunk}, source)
            sections.setdefault("summary", []).append(new_claim(summary["text"], "local_llm"))
            for section, items in _form_items(
                response, {row["id"] for row in chunk}, by_id, "web"
            ).items():
                sections.setdefault(section, []).extend(items)
        return render_minutes(content)

    def report(
        self,
        documents: list[Path],
        transcript: list[dict] | None = None,
        *,
        cancelled=lambda: False,
    ) -> dict:
        from fahmm.reports.documents import Passage
        from fahmm.reports.export import report_text
        from fahmm.reports.llm import extract
        from fahmm.reports.pipeline import run_pipeline

        sources: list = list(documents)
        if transcript:
            lines = [f"[{row['start']:.1f}s] {row['text']}" for row in transcript]
            sources.append(Passage("Phiên âm cuộc họp", "Mốc thời gian", "\n".join(lines)))
        if not sources:
            raise ValueError("No report sources")

        class Cancellation:
            def is_set(self):
                return cancelled()

        result = run_pipeline(
            sources,
            self.model,
            cancel=Cancellation(),
            extract_fn=partial(extract, base_url=self.ollama_url, unload_others=False),
        )
        if cancelled():
            raise InterruptedError("Cancelled")
        return {
            "report": report_text(result),
            "factCount": len(result["facts"]),
            "warningCount": len(result["warnings"]),
            "_reportData": result,
        }
