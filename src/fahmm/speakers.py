"""Meeting-local speaker clustering with the bundled 16 kHz CAM++ embedding model."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

RATE = 16_000
MODEL_FILE = Path(__file__).with_name("speaker_model") / "campplus.onnx"


@lru_cache(maxsize=1)
def _encoder():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(MODEL_FILE), options, providers=["CPUExecutionProvider"])
    return session, session.get_inputs()[0].name


@lru_cache(maxsize=1)
def _filters():
    # Kaldi's 80 triangular mel filters, 25 ms Povey window and 512-point FFT.
    edges = np.linspace(np.log1p(20 / 700), np.log1p(8000 / 700), 82)
    bins = np.log1p(np.fft.rfftfreq(512, 1 / RATE) / 700)[:, None]
    up = (bins - edges[:-2]) / (edges[1:-1] - edges[:-2])
    down = (edges[2:] - bins) / (edges[2:] - edges[1:-1])
    return np.maximum(0, np.minimum(up, down)).astype("f"), (np.hanning(400) ** 0.85).astype("f")


def voice_embedding(samples: np.ndarray):
    if len(samples) < RATE * 0.7:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(samples, 400)[::160].copy()
    frames -= frames.mean(axis=1, keepdims=True)
    power = np.mean(frames * frames, axis=1)
    if np.count_nonzero(power > max(1e-7, float(power.max()) * 0.004)) < 45:
        return None
    filters, window = _filters()
    frames[:, 1:] -= 0.97 * frames[:, :-1]
    frames[:, 0] *= 0.03
    spectrum = np.abs(np.fft.rfft(frames * window, n=512, axis=1)).astype("f") ** 2
    features = np.log(np.maximum(spectrum @ filters, np.finfo(np.float32).eps))
    features -= features.mean(axis=0)
    session, name = _encoder()
    embedding = session.run(None, {name: features[None]})[0].reshape(-1)
    norm = np.linalg.norm(embedding)
    return embedding / norm if np.isfinite(norm) and norm > 0 else None


class SpeakerRoster:
    """Centroids belong to one recording. Only confident observations update them."""

    def __init__(self, saved=()):
        self.voices = [np.asarray(vector, dtype="f") for vector in saved]

    def snapshot(self):
        return [vector.tolist() for vector in self.voices]

    def identify(self, embedding, *, learn=True):
        if embedding is None:
            return None
        if self.voices:
            scores = np.asarray(self.voices) @ embedding
            best = int(np.argmax(scores))
            if scores[best] >= 0.40:
                if len(scores) > 1 and scores[best] - np.partition(scores, -2)[-2] < 0.05:
                    return None
                if learn and scores[best] >= 0.55:
                    centroid = self.voices[best] * 0.85 + embedding * 0.15
                    self.voices[best] = centroid / np.linalg.norm(centroid)
                return chr(65 + best)
            if scores[best] >= 0.28:
                return None
        if learn and len(self.voices) < 26:
            self.voices.append(embedding)
            return chr(64 + len(self.voices))
        return None


def word_groups(segments):
    """Split a Whisper segment at word boundaries before attributing its voice."""
    for segment in segments:
        if not segment.words:
            yield segment.start, segment.end, segment.text.strip()
            continue
        group = []
        for word in segment.words:
            if group and (
                word.start - group[-1].end >= 0.42 or group[-1].end - group[0].start >= 2.8
            ):
                yield group[0].start, group[-1].end, "".join(w.word for w in group).strip()
                group = []
            group.append(word)
        if group:
            yield group[0].start, group[-1].end, "".join(w.word for w in group).strip()
