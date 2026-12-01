from pathlib import Path

import numpy as np
import psutil
import pytest

from fahmm.speakers import SpeakerRoster
from fahmm.web.engine import WebInference


def test_live_memory_counts_model_once_then_reserves_workspace(monkeypatch):
    engine = WebInference(Path("test"), "local")
    available = [6 * 1024**3]
    monkeypatch.setattr("fahmm.web.memory.available_bytes", lambda **_: available[0])

    def recognize(*_):
        engine._whisper = SimpleNamespace(model=SimpleNamespace(unload_model=lambda: None))
        return {"segments": []}

    monkeypatch.setattr(engine, "_recognize", recognize)
    rss = iter([100, 100 + 2 * 1024**3, 100 + 2 * 1024**3])
    from types import SimpleNamespace

    monkeypatch.setattr(psutil.Process, "memory_info", lambda self: SimpleNamespace(rss=next(rss)))
    audio = np.ones(16000, dtype="f")

    def chunk():
        return engine.live_chunk(audio, SpeakerRoster(), 5 * 1024**3)

    assert chunk() == []
    available[0] = 4 * 1024**3
    assert chunk() == []
    available[0] = 500 * 1024**2
    with pytest.raises(MemoryError):
        chunk()
    engine.release_idle_whisper()
    assert engine._whisper is None
    available[0] = 4 * 1024**3
    with pytest.raises(MemoryError):
        chunk()
