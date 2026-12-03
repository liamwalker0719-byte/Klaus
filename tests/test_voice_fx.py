import numpy as np

from audio import voice_fx


def _tone(rate=24000, seconds=1.0):
    t = np.arange(int(rate * seconds)) / rate
    return (np.sin(2 * np.pi * 200 * t) * 12000).astype(np.int16)


def test_ultron_lowers_pitch_keeps_rate_and_loudness(monkeypatch):
    monkeypatch.setattr(voice_fx.config, "VOICE_FX", "ultron", raising=False)
    audio = _tone()
    out, rate = voice_fx.apply(audio, 24000)
    assert rate == 24000 and out.dtype == np.int16
    assert len(out) > len(audio) / voice_fx.PRESETS["ultron"]["pitch"]   # stretched (lower) plus the echo tail
    assert abs(int(np.max(np.abs(out))) - int(np.max(np.abs(audio)))) < 400   # no louder, no clipping
    assert abs(voice_fx.speed_boost() - 1 / 0.9) < 1e-6


def test_no_effect_leaves_the_voice_alone(monkeypatch):
    monkeypatch.setattr(voice_fx.config, "VOICE_FX", "", raising=False)
    audio = _tone()
    out, rate = voice_fx.apply(audio, 24000)
    assert out is audio and rate == 24000 and voice_fx.speed_boost() == 1.0
