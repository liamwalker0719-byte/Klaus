"""Effects for the offline voice, so Kokoro can sound like a synthetic AI
instead of a person reading aloud. VOICE_FX in config.py picks a preset
("" = none). Only numpy, no extra installs, a few ms per sentence.

What each setting does:
- pitch: the whole voice made lower (0.85 = about 3 semitones). Done by
  stretching the audio (like playing a record slower); the voice is made that
  much faster first (speed_boost()), so the length comes out the same.
- sub_mix: a copy one octave lower mixed in, for a deep, layered machine voice.
- double_mix: a copy detuned a little (double_pitch), which makes the voice
  sound doubled and synthetic.
- ring_mix / ring_hz: some of the voice multiplied by a low sine wave (ring
  modulation): the metallic, robotic edge.
- comb_mix / comb_ms: the voice plus a copy a few ms later: hollow and
  metallic, like a voice inside a helmet.
- echo_mix / echo_ms: two quiet, fading repeats, like a big room.
"""
import numpy as np

import config

_PLAIN = {"pitch": 1.0, "sub_mix": 0.0, "double_mix": 0.0, "double_pitch": 0.97, "ring_hz": 70.0,
          "ring_mix": 0.0, "comb_ms": 7.0, "comb_mix": 0.0, "echo_ms": 90.0, "echo_mix": 0.0}

PRESETS = {
    # deep and smooth: the layered low voice, light metal
    "ultron": dict(_PLAIN, pitch=0.86, sub_mix=0.45, double_mix=0.3, ring_mix=0.08, ring_hz=55.0,
                   comb_mix=0.3, comb_ms=6.0, echo_mix=0.16, echo_ms=110.0),
    # more machine: stronger metal and doubling
    "ultron_machine": dict(_PLAIN, pitch=0.84, sub_mix=0.5, double_mix=0.45, double_pitch=0.95,
                           ring_mix=0.2, ring_hz=50.0, comb_mix=0.45, comb_ms=5.0, echo_mix=0.18, echo_ms=110.0),
    # the first, subtle version
    "ultron_light": dict(_PLAIN, pitch=0.9, ring_mix=0.18, comb_mix=0.35, echo_mix=0.18),
    # a calm British AI: the voice as it is, a faint digital sheen and a small room
    "jarvis": dict(_PLAIN, pitch=0.97, double_mix=0.12, double_pitch=1.01, comb_mix=0.12, comb_ms=3.0,
                   echo_mix=0.08, echo_ms=60.0),
}


def preset():
    """The chosen preset's settings, or None for the plain voice."""
    name = str(getattr(config, "VOICE_FX", "") or "").strip().lower()
    return PRESETS.get(name)


def speed_boost() -> float:
    """How much faster to make the voice, so lowering the pitch leaves the speed as it was."""
    fx = preset()
    return 1.0 / fx["pitch"] if fx else 1.0


def _delayed(x, samples):
    out = np.zeros_like(x)
    if 0 < samples < len(x):
        out[samples:] = x[:-samples]
    return out


def _stretch(x, factor):
    """1/factor as many samples (factor < 1: longer and lower when played at the same rate)."""
    n = max(1, int(round(len(x) / factor)))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def _pitch_shift(x, factor, rate):
    """Change the pitch, keep the length: stretch, then squeeze the time back
    with overlapping windowed grains. The grains leave a slight robotic
    texture, which suits a machine voice."""
    y = _stretch(x, factor)
    grain = max(64, int(rate * 0.04))
    hop = grain // 4
    win = np.hanning(grain).astype(np.float32)
    out = np.zeros(len(x) + grain, dtype=np.float32)
    norm = np.zeros_like(out)
    step = len(y) / max(1, len(x))
    for start in range(0, len(x), hop):
        src = int(start * step)
        piece = y[src:src + grain]
        if len(piece) < grain:
            piece = np.pad(piece, (0, grain - len(piece)))
        out[start:start + grain] += piece * win
        norm[start:start + grain] += win
    return (out / np.maximum(norm, 1e-3))[:len(x)]


def apply(audio, rate):
    """(int16 samples, rate) -> (int16 samples, rate) with the chosen effect."""
    fx = preset()
    if fx is None or audio is None or len(audio) == 0:
        return audio, rate
    x = audio.astype(np.float32) / 32768.0
    peak = float(np.max(np.abs(x))) or 1.0
    layers = x.copy()
    if fx["sub_mix"]:
        layers += fx["sub_mix"] * _pitch_shift(x, 0.5, rate)
    if fx["double_mix"]:
        layers += fx["double_mix"] * _pitch_shift(x, fx["double_pitch"], rate)
    x = layers
    t = np.arange(len(x), dtype=np.float32) / rate
    x = (1 - fx["ring_mix"]) * x + fx["ring_mix"] * x * np.sin(2 * np.pi * fx["ring_hz"] * t)
    x = x + fx["comb_mix"] * _delayed(x, int(rate * fx["comb_ms"] / 1000))
    echo = int(rate * fx["echo_ms"] / 1000)
    if fx["echo_mix"]:
        x = np.concatenate([x, np.zeros(2 * echo, dtype=np.float32)])
        x = x + fx["echo_mix"] * _delayed(x, echo) + fx["echo_mix"] / 2 * _delayed(x, 2 * echo)
    x *= peak / (float(np.max(np.abs(x))) or 1.0)     # same loudness as before, no clipping
    if fx["pitch"] != 1.0:
        x = _stretch(x, fx["pitch"])
    return (np.clip(x, -1, 1) * 32767).astype(np.int16), rate
