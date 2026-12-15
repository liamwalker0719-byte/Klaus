"""Voice ID: Klaus answers only his owner's voice.

Say "Klaus, learn my voice" and read three sentences: Klaus keeps a voiceprint (the average
speaker embedding of those clips). After that every request is compared with it, and other
voices (the TV, a video, a guest, Klaus's own speaker) are ignored. "Forget my voice" turns
it off. The PC and the Pi hub each learn it with their own mic (the same voice sounds
different through different mics), and the voiceprint never leaves the machine.

Model: WeSpeaker ResNet34 trained on VoxCeleb (CC BY 4.0, by the WeSpeaker authors,
https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM), downloaded once (26 MB,
hash-checked) and run with onnxruntime. Input is 80-band Kaldi-style log-mel filterbanks,
computed here with numpy. Without the model or a voiceprint everyone is heard (it's off),
and a broken model never makes Klaus deaf.

Adapted from Open Ultron's voice_id.py (https://github.com/codeWithNitish01/OpenUltron),
Copyright 2026 Nitish, Apache License 2.0; Open Ultron is built on OpenJarvis (Stanford).
Standard library + numpy (+ onnxruntime, requests); Python 3.8 syntax (the Pi runs it too).
"""
import hashlib
import os
import threading

import numpy as np

SR = 16000
MIN_SECONDS = 0.8   # shorter clips ("yes", "stop") can't be judged: let them through
# Open Ultron measured the owner at 0.36-0.54 and other voices around 0.1.
THRESHOLD = float(os.getenv("KLAUS_VOICE_ID", "0.3"))
LINES = [
    "Klaus, what's the weather like today?",
    "Klaus, open my email and read the latest message.",
    "Klaus, set a timer for ten minutes and remind me to stretch.",
]
URL = ("https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM"
       "/resolve/main/voxceleb_resnet34_LM.onnx")
SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"

_dir = None
_session = None
_owner = None          # (path, voiceprint) once loaded
_lock = threading.Lock()


def use_dir(path):
    """Where the model and the voiceprint live (the PC: memory/voiceid, the Pi: ~/.jarvis-hub/voiceid)."""
    global _dir, _owner
    _dir, _owner = path, None


def folder():
    if _dir:
        return _dir
    try:
        import config
        return os.path.join(config.MEMORY_DIR, "voiceid")
    except Exception:
        return os.path.join(os.path.expanduser("~"), ".jarvis-hub", "voiceid")


def model_path():
    return os.path.join(folder(), "voxceleb_resnet34_LM.onnx")


def print_path():
    return os.path.join(folder(), "owner.npy")


_mel = None


def _mel_bank():
    """Kaldi's 80 triangular mel filters over 256 FFT bins (20 Hz to 8 kHz)."""
    global _mel
    if _mel is None:
        def mel(f):
            return 1127.0 * np.log(1.0 + np.asarray(f) / 700.0)
        edges = np.linspace(mel(20.0), mel(SR / 2), 82)
        bins = mel(np.arange(256) * SR / 512)
        lo, mid, hi = edges[:-2, None], edges[1:-1, None], edges[2:, None]
        _mel = np.maximum(0.0, np.minimum((bins - lo) / (mid - lo), (hi - bins) / (hi - mid)))   # (80, 256)
    return _mel


def as_float(audio):
    """16 kHz audio as float in [-1, 1] (the Pi records int16, the PC float32)."""
    a = np.asarray(audio)
    if a.dtype.kind in "iu":
        return a.astype(np.float32) / 32768.0
    return a.astype(np.float32)


def fbank(audio):
    """(frames, 80) log-mel features, mean-normalized, like Kaldi/WeSpeaker."""
    x = as_float(audio).astype(np.float64) * 32768.0
    n = 1 + (len(x) - 400) // 160
    frames = x[np.arange(400)[None, :] + 160 * np.arange(n)[:, None]]
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1].copy()
    frames[:, 0] *= 0.03
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
    power = np.abs(np.fft.rfft(frames * window, 512)) ** 2
    feats = np.log(np.maximum(power[:, :256] @ _mel_bank().T, 1.19e-7))
    return (feats - feats.mean(axis=0)).astype(np.float32)


def ensure_model():
    """Download the model once (fixed URL, hash-checked). True if it's there."""
    path = model_path()
    if os.path.exists(path):
        return True
    import requests
    try:
        os.makedirs(folder(), exist_ok=True)
        r = requests.get(URL, timeout=(10, 180))
        r.raise_for_status()
        if hashlib.sha256(r.content).hexdigest() != SHA256:
            print("[voice id] the downloaded voice model didn't match its checksum; not used")
            return False
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, path)
        return True
    except Exception as e:
        print("[voice id] couldn't download the voice model: {}".format(e))
        return False


def _model():
    global _session
    with _lock:
        if _session is None:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            _session = ort.InferenceSession(model_path(), sess_options=opts, providers=["CPUExecutionProvider"])
        return _session


def embed(audio):
    """Unit-length voiceprint (256 numbers) of one clip."""
    out = np.asarray(_model().run(None, {"feats": fbank(audio)[None]})[0][0], dtype=np.float32)
    return out / np.linalg.norm(out)


def _voiceprint():
    global _owner
    path = print_path()
    if _owner is None or _owner[0] != path:
        _owner = (path, np.load(path) if os.path.exists(path) else None)
    return _owner[1]


def active():
    """On: the model and his voiceprint are both there."""
    return os.path.exists(model_path()) and _voiceprint() is not None


def enroll(clips):
    """Save his voiceprint: the average of a few clips of him talking. False if they're too short."""
    clips = [c for c in clips if len(c) >= MIN_SECONDS * SR]
    if len(clips) < 2 or not ensure_model():
        return False
    mean = np.mean([embed(c) for c in clips], axis=0)
    os.makedirs(folder(), exist_ok=True)
    np.save(print_path(), mean / np.linalg.norm(mean))
    global _owner
    _owner = None
    return True


def forget():
    """Delete the voiceprint (everyone is heard again). True if there was one."""
    global _owner
    path = print_path()
    had = os.path.exists(path)
    if had:
        os.remove(path)
    _owner = None
    return had


def score(audio):
    """Similarity to him (about -1..1), or None when it can't be judged."""
    if not active() or len(audio) < MIN_SECONDS * SR:
        return None
    return float(embed(audio) @ _voiceprint())


def is_owner(audio):
    """True unless voice ID is on and this clearly isn't him."""
    try:
        s = score(audio)
    except Exception as e:   # a broken model must never make Klaus deaf
        print("[voice id] check failed ({}: {}); letting it through".format(type(e).__name__, e))
        return True
    if s is not None:
        print("[voice id] score {:.2f} (needs {:.2f})".format(s, THRESHOLD))
    return s is None or s >= THRESHOLD


# What he says to set it up or turn it off (on the PC and on the hub).
import re  # noqa: E402

LEARN = re.compile(r"^\W*(?:(?:please|can you|could you)\s+)?(?:learn|remember|register|set up|train)\s+"
                   r"(?:my voice|my voiceprint|voice id)\W*$|^\W*voice id(?: setup)?\W*$", re.I)
FORGET = re.compile(r"^\W*(?:(?:please|can you|could you)\s+)?(?:forget|delete|remove|turn off|reset)\s+"
                    r"(?:my voice|my voiceprint|voice id)\W*$", re.I)


def learn(say, listen):
    """Learn his voice: say(text) speaks, listen() records one sentence (16 kHz audio, may be empty).
    The spoken result."""
    if not ensure_model():
        return "I couldn't download the voice model, sir, so I can't learn your voice right now."
    say("Right, sir. Read each sentence after I say it.")
    clips = []
    for line in LINES:
        say(line)
        audio = listen()
        if audio is not None and len(audio) >= MIN_SECONDS * SR:
            clips.append(as_float(audio))
    if not enroll(clips):
        return "I didn't hear enough of you to learn your voice, sir. Say \"learn my voice\" to try again."
    return "Got it, sir. From now on I'll only answer your voice. Say \"forget my voice\" to undo that."


def forget_reply():
    return ("Done, sir. I'll answer any voice again." if forget()
            else "I haven't learned your voice yet, sir, so there's nothing to forget.")
