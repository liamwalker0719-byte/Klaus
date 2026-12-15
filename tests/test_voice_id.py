"""Voice ID: once it has learnt his voice, Klaus ignores other voices. A fake model stands in for WeSpeaker."""
import ast
import os

import numpy as np
import pytest

from audio import voice_id

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def fake_embed(audio):
    """Stands in for WeSpeaker: "his" voice is low-pitched, the TV high-pitched (zero crossings tell them apart)."""
    a = voice_id.as_float(audio)
    pitch = np.mean(np.abs(np.diff(np.sign(a)))) * 4000          # roughly the tone's frequency in Hz
    angle = min(pitch / 3000.0, 1.0) * np.pi / 2
    return np.array([np.cos(angle), np.sin(angle)], dtype=np.float32)


def tone(hz, seconds=1.5):
    t = np.arange(int(16000 * seconds)) / 16000
    return (0.3 * np.sin(2 * np.pi * hz * t)).astype(np.float32)


@pytest.fixture
def vid(tmp_path, monkeypatch):
    voice_id.use_dir(str(tmp_path))
    open(voice_id.model_path(), "wb").close()        # "downloaded"
    monkeypatch.setattr(voice_id, "embed", fake_embed)
    yield voice_id
    voice_id.use_dir(None)


def test_is_python_38():
    with open(os.path.join(ROOT, "audio", "voice_id.py")) as f:
        ast.parse(f.read(), feature_version=(3, 8))


def test_features_shape():
    feats = voice_id.fbank(tone(200))
    assert feats.shape == (148, 80) and feats.dtype == np.float32
    assert voice_id.fbank((tone(200) * 32767).astype(np.int16)).shape == (148, 80)   # the Pi's int16 audio


def test_off_until_learnt_everyone_heard(vid):
    assert not vid.active() and vid.is_owner(tone(3000))


def test_learnt_voice_only_his_voice(vid):
    said = []
    clips = iter([tone(150), tone(160), tone(170)])
    reply = vid.learn(said.append, lambda: next(clips))
    assert reply.startswith("Got it") and said[1:] == vid.LINES and vid.active()
    assert vid.is_owner(tone(155))
    assert not vid.is_owner(tone(3500))
    assert vid.is_owner(tone(3500, seconds=0.5))         # too short to judge: let through
    assert vid.forget_reply().startswith("Done") and vid.is_owner(tone(3500))
    assert "nothing to forget" in vid.forget_reply()


def test_too_little_heard_learns_nothing(vid):
    reply = vid.learn(lambda t: None, lambda: np.zeros(100, dtype=np.float32))
    assert "didn't hear enough" in reply and not vid.active()


def test_broken_model_never_makes_him_deaf(vid, monkeypatch):
    vid.enroll([tone(150), tone(160)])

    def broken(audio):
        raise RuntimeError("bad model")
    monkeypatch.setattr(voice_id, "embed", broken)
    assert vid.is_owner(tone(3500))


@pytest.mark.parametrize("said", ["learn my voice", "Klaus learn my voice", "please learn my voice", "voice ID setup"])
def test_learn_phrases(said):
    text = said.replace("Klaus ", "")
    assert voice_id.LEARN.match(text)


@pytest.mark.parametrize("said", ["forget my voice", "turn off voice ID", "delete my voiceprint"])
def test_forget_phrases(said):
    assert voice_id.FORGET.match(said) and not voice_id.LEARN.match(said)


def test_not_voice_commands():
    for said in ("learn the word breadboard", "remember my locker code", "what's my voice like"):
        assert not voice_id.LEARN.match(said) and not voice_id.FORGET.match(said)
