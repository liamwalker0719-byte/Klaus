"""Effects for the offline voice, so Kokoro can sound like a synthetic AI
instead of a person reading aloud. VOICE_FX in config.py picks a preset
("" = none). Only numpy, no extra installs, and it runs in a few ms per sentence.

The "ultron" preset: a deep, calm voice made a little lower, with a faint
metallic ring and a short echo, like a smooth-talking machine.
- Lower pitch: the audio is stretched to 1/pitch as long (like playing a
  record slower). That also slows it down, so the voice is made that much
  faster first (speed_boost()); the length comes out the same.
- Ring: a little of the voice multiplied by a low sine wave (ring modulation),
  which gives the metallic, robotic edge.
- Resonance: the voice plus a copy a few milliseconds later (a comb filter),
  which sounds hollow and metallic, like speaking through a helmet.
- Echo: two quiet, fading repeats, so it sounds like a big room.
"""
import numpy as np

import config

PRESETS = {
    "ultron": {
        "pitch": 0.9,           # 0.9 = about 2 semitones lower
        "ring_hz": 70.0,        # ring modulation frequency
        "ring_mix": 0.18,       # share of the ring-modulated voice (0 = none)
        "comb_ms": 7.0,         # delay of the metallic copy
        "comb_mix": 0.35,
        "echo_ms": 90.0,        # echo spacing
        "echo_mix": 0.18,       # loudness of the first echo; the second is half of that
    },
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


def apply(audio, rate):
    """(int16 samples, rate) -> (int16 samples, rate) with the chosen effect."""
    fx = preset()
    if fx is None or audio is None or len(audio) == 0:
        return audio, rate
    x = audio.astype(np.float32) / 32768.0
    peak = float(np.max(np.abs(x))) or 1.0
    t = np.arange(len(x), dtype=np.float32) / rate
    x = (1 - fx["ring_mix"]) * x + fx["ring_mix"] * x * np.sin(2 * np.pi * fx["ring_hz"] * t)
    x = x + fx["comb_mix"] * _delayed(x, int(rate * fx["comb_ms"] / 1000))
    echo = int(rate * fx["echo_ms"] / 1000)
    tail = np.zeros(2 * echo, dtype=np.float32)
    x = np.concatenate([x, tail])
    x = x + fx["echo_mix"] * _delayed(x, echo) + fx["echo_mix"] / 2 * _delayed(x, 2 * echo)
    x *= peak / (float(np.max(np.abs(x))) or 1.0)     # same loudness as before, no clipping
    # Lower the pitch: stretch to 1/pitch as many samples at the same rate (the same as
    # playing it slower; an odd sample rate isn't accepted by every sound card).
    n = int(round(len(x) / fx["pitch"]))
    x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    out = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    return out, rate
