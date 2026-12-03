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
    assert abs(voice_fx.speed_boost() - 1 / voice_fx.PRESETS["ultron"]["pitch"]) < 1e-6


def test_pitch_shift_keeps_the_length_and_lowers_the_pitch():
    rate = 24000
    x = _tone(rate).astype(np.float32) / 32768
    y = voice_fx._pitch_shift(x, 0.5, rate)
    assert len(y) == len(x)
    spectrum = np.abs(np.fft.rfft(y))
    assert abs(np.argmax(spectrum) * rate / len(y) - 100) < 10   # 200 Hz tone -> 100 Hz


def test_every_preset_runs(monkeypatch):
    for name in voice_fx.PRESETS:
        monkeypatch.setattr(voice_fx.config, "VOICE_FX", name, raising=False)
        out, rate = voice_fx.apply(_tone(), 24000)
        assert rate == 24000 and len(out) > 0 and np.max(np.abs(out)) <= 32767


def test_no_effect_leaves_the_voice_alone(monkeypatch):
    monkeypatch.setattr(voice_fx.config, "VOICE_FX", "", raising=False)
    audio = _tone()
    out, rate = voice_fx.apply(audio, 24000)
    assert out is audio and rate == 24000 and voice_fx.speed_boost() == 1.0
