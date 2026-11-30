from dataclasses import dataclass
from pathlib import Path

import pytest

from fahmm.web.engine import WebInference


@dataclass
class Segment:
    id: int
    start: float
    end: float
    text: str


@dataclass
class Info:
    duration: float = 5.0
    detected_language: str = "vi"


class FakeASR:
    def transcribe(self, audio, model, language):
        assert (audio, model, language) == (Path("audio.wav"), Path("whisper"), "vi")
        return iter([Segment(7, 2.0, 4.0, "Bàn về kế hoạch triển khai dự án.")]), Info()


class FakeLLM:
    def generate(self, model, prompt, *, form):
        assert model == "qwen3:4b-instruct-2507-q4_K_M"
        assert "[7] Bàn về kế hoạch" in prompt
        assert form is True
        return {
            "summary": "Cuộc họp thảo luận kế hoạch triển khai và những việc tiếp theo.",
            "source_ids": [7],
            "items": [],
        }


def test_transcription_to_cited_draft_uses_selected_engines():
    engine = WebInference(Path("whisper"), "http://localhost", asr=FakeASR(), client=FakeLLM())
    transcript = engine.transcribe(Path("audio.wav"))
    draft = engine.summarize(transcript["segments"])
    assert transcript["segments"][0]["id"] == 7
    assert "MEETING MINUTES" in draft
    assert "Nguồn: 00:02" not in draft
    assert "Cuộc họp thảo luận" in draft


def test_empty_transcript_rejected():
    engine = WebInference(Path("whisper"), "http://localhost", asr=FakeASR(), client=FakeLLM())
    with pytest.raises(ValueError, match="empty"):
        engine.summarize([])


def test_report_reuses_pipeline_with_an_explicit_ollama_endpoint(tmp_path, monkeypatch):
    observed = {}

    def fake_pipeline(paths, model, **kwargs):
        observed["paths"], observed["model"], observed["extractor"] = (
            paths,
            model,
            kwargs["extract_fn"],
        )
        return {"model": model, "fields": {}, "facts": [], "warnings": []}

    monkeypatch.setattr("fahmm.reports.pipeline.run_pipeline", fake_pipeline)
    engine = WebInference(tmp_path / "whisper", "http://localhost:12345")
    document = tmp_path / "report.txt"
    result = engine.report([document], [{"start": 4.0, "text": "Nội dung phiên âm"}])
    assert observed["paths"][0] == document
    assert observed["paths"][1].text.startswith("[4.0s]")
    assert observed["extractor"].keywords == {
        "base_url": "http://localhost:12345",
        "unload_others": False,
    }
    assert "Báo cáo tổng hợp" in result["report"]


def test_web_report_does_not_unload_an_unrelated_ollama_model(monkeypatch):
    from fahmm.reports import llm

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"models": [{"name": "other:model"}]}

    post = lambda *args, **kwargs: pytest.fail("Must not unload another model")
    monkeypatch.setattr(llm.HTTP, "get", lambda *args, **kwargs: Response())
    monkeypatch.setattr(llm.HTTP, "post", post)
    with pytest.raises(RuntimeError, match="different model"):
        llm.extract(
            "qwen3:4b-instruct", "text", base_url="http://localhost:12345", unload_others=False
        )
