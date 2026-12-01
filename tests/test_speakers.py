from types import SimpleNamespace

import numpy as np

from fahmm.speakers import RATE, SpeakerRoster, voice_embedding, word_groups


def test_bundled_encoder_processes_generated_audio():
    samples = np.random.default_rng(4).normal(0, 0.03, RATE).astype("f")
    embedding = voice_embedding(samples)
    assert embedding is not None
    np.testing.assert_allclose(np.linalg.norm(embedding), 1.0, atol=1e-6)


def test_roster_recognizes_a_returning_speaker_after_resume():
    a = np.array([1, 0], dtype="f")
    b = np.array([0, 1], dtype="f")
    roster = SpeakerRoster()
    assert roster.identify(a) == "A"
    # Future/overlapping audio must not enroll an unseen participant.
    assert roster.identify(b, learn=False) is None
    assert roster.identify(b) == "B"
    restored = SpeakerRoster(roster.snapshot())
    assert restored.identify(a) == "A"
    assert SpeakerRoster().identify(b) == "A"


def test_silence_short_audio_and_ambiguous_voice_remain_unknown():
    assert voice_embedding(np.zeros(RATE, dtype="f")) is None
    assert voice_embedding(np.ones(500, dtype="f")) is None
    roster = SpeakerRoster([[1, 0], [0, 1]])
    assert roster.identify(np.array([0.707, 0.707])) is None
    assert len(roster.voices) == 2


def test_old_desktop_checkpoint_opens_and_speaker_state_commits_with_text(tmp_path):
    import json
    import uuid

    import pytest

    from fahmm.live_asr import LiveCheckpoint, LiveConfig
    from fahmm.live_asr_view import LiveASRView
    from fahmm.storage import MeetingStore

    store = MeetingStore(tmp_path / "meetings")
    meeting = store.create({})
    config = LiveConfig(meeting, uuid.uuid4().hex, uuid.uuid4().hex, "fixture", "1")
    directory = store._meeting_dir(meeting)
    db = LiveCheckpoint(directory, config)
    db.commit_window(0, 100, [(0, 90, "Câu cũ", "system", "candidate")], {}, [])
    with db.connection:
        db.connection.execute("ALTER TABLE segments DROP COLUMN speaker")
        db.connection.execute("ALTER TABLE hypotheses DROP COLUMN speaker")
        db.connection.execute("DELETE FROM metadata WHERE key='voices'")
    db.close()
    items = LiveASRView(store).read_page(meeting, config.run_id)["items"]
    assert "speaker" not in items[0]
    db = LiveCheckpoint(directory, config, create=False)
    try:
        key = (100, 170, "Câu mới", "system")
        roster = SpeakerRoster()
        roster.identify(np.array([1, 0], dtype="f"))
        db.commit_window(
            100, 200, [(*key, "candidate")], {}, [], speakers={key: "A"}, roster=roster
        )
        assert [row["speaker"] for row in db.segments()] == [None, "A"]
        before = db.get("voices")
        roster.identify(np.array([0, 1], dtype="f"))
        with pytest.raises(ValueError):
            db.commit_window(
                200, 300, [(0, 100, "Out of range", "system", "candidate")], {}, [], roster=roster
            )
        assert db.cursor == 200 and db.get("voices") == before
        assert SpeakerRoster(json.loads(db.get("voices"))).identify(np.array([1, 0])) == "A"
    finally:
        db.close()


def test_word_groups_keep_text_and_split_at_turn_inside_whisper_segment():
    words = [
        SimpleNamespace(start=a, end=b, word=w)
        for a, b, w in [(0, 1, " Xin"), (1, 1.4, " chào."), (2, 3, " Cảm"), (3, 4, " ơn.")]
    ]
    assert list(word_groups([SimpleNamespace(words=words)])) == [
        (0, 1.4, "Xin chào."),
        (2, 4, "Cảm ơn."),
    ]
