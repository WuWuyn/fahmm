"""Local inference adapters for the web prototype.

The model paths and Ollama endpoint are chosen by the server, never by a
browser request. This adapter produces source-linked draft summaries, not an
approved or complete meeting record.
"""

from __future__ import annotations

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

    def transcribe(self, audio_path: Path, *, cancelled=lambda: False) -> dict:
        if cancelled():
            raise InterruptedError("Cancelled")
        if self._asr is None:
            from fahmm.asr import WhisperASRBackend

            self._asr = WhisperASRBackend()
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
