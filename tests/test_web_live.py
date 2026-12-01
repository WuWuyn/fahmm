import numpy as np
import pytest

pytest.importorskip("flask")

from fahmm.web.api import create_app

HEAD = {"X-Fahmm-Request": "1"}
PCM = {"X-Fahmm-Request": "1", "Content-Type": "application/octet-stream"}


class TwoVoices:
    def live_chunk(self, audio, roster, minimum_free_bytes):
        embedding = np.array((1, 0) if audio[0] > 0 else (0, 1), dtype="f")
        return [
            {
                "start": 0,
                "end": len(audio) / 16000,
                "speaker": roster.identify(embedding),
                "text": "Lời thoại",
            }
        ]

    def summarize(self, rows, **_):
        assert [entry["speaker"] for entry in rows] == ["A", "B", "A"]
        return "Biên bản"


def begin(client):
    assert client.get("/api/session").status_code == 200
    response = client.post("/api/live", headers=HEAD)
    assert response.status_code == 201
    return "/api/live/" + response.json["runId"]


def test_live_labels_before_finish_retry_and_normal_minutes_flow(tmp_path):
    app = create_app(tmp_path, TwoVoices(), minimum_free_bytes=0)
    client, other = app.test_client(), app.test_client()
    live = begin(client)
    begin(other)
    a = np.ones(16000, dtype="<i2")
    posted = []
    for seq, turn in enumerate([a, -a, a]):
        url = f"{live}/chunks/{seq}"
        data = turn.tobytes()
        assert other.post(url, data=data, headers=PCM).status_code == 404
        reply = client.post(url, data=data, headers=PCM)
        assert reply.status_code == 200
        posted += reply.json["segments"]
        assert client.post(url, data=data, headers=PCM).json == reply.json
        assert client.post(url, data=(-turn).tobytes(), headers=PCM).status_code == 409
    assert [(r["id"], r["start"], r["speaker"]) for r in posted] == [
        (1, 0, "A"),
        (2, 1, "B"),
        (3, 2, "A"),
    ]
    assert client.post(live + "/finish", json={"chunks": 4}, headers=HEAD).status_code == 409
    job = client.post(live + "/finish", json={"chunks": 3}, headers=HEAD).json["jobId"]
    assert client.post(live + "/finish", json={"chunks": 3}, headers=HEAD).json["jobId"] == job
    assert len(list(tmp_path.rglob("live.sqlite3"))) == 1  # The other owner is still recording.
    assert client.get("/api/jobs/" + job).json["result"]["segments"] == posted
    minutes = client.post("/api/minutes", json={"transcriptionJobId": job}, headers=HEAD)
    assert minutes.status_code == 202
    assert app.extensions["fahmm_worker"].run_once()
    assert client.get("/api/jobs/" + minutes.json["jobId"]).json["result"]["draft"] == "Biên bản"


def test_four_streams_clear_slot_and_silence(tmp_path):
    app = create_app(tmp_path, TwoVoices(), minimum_free_bytes=0)
    client = app.test_client()
    assert client.post("/api/live", headers=HEAD).status_code == 401
    streams = [begin(client) for _ in range(4)]
    assert client.post("/api/live", headers=HEAD).status_code == 429
    live = streams[0]
    assert client.post(live + "/chunks/0", data=b"x", headers=PCM).status_code == 400
    assert client.post(live + "/chunks/1", data=b"00", headers=PCM).status_code == 409
    assert client.post(live + "/chunks/0", data=bytes(32000), headers=PCM).json == {"segments": []}
    assert client.post(live + "/finish", json={"chunks": 1}, headers=HEAD).status_code == 422
    assert client.delete(live, headers=HEAD).status_code == 204
    assert client.post("/api/live", headers=HEAD).status_code == 201
