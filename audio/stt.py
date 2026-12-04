"""Speech-to-text with faster-whisper (runs locally)."""
import threading
import time

import sys
import types

import numpy as np

import config
import startup


def _without_blocked_pyav():
    """faster-whisper imports PyAV (av) only to read audio files; Klaus hands it the
    microphone's samples directly. If PyAV can't load (on Windows, Smart App Control:
    "An Application Control policy has blocked this file"), put an empty stand-in in
    its place so speech still works. Only reading audio files (Telegram voice notes)
    is off then, with a clear error saying why."""
    try:
        import av  # noqa: F401
        return None
    except ModuleNotFoundError as e:
        if e.name == "av":   # not installed at all: nothing to stand in for
            return None
        reason = str(e)
    except ImportError as e:   # installed, but its DLL wouldn't load
        reason = str(e)

    def missing(name):
        raise ImportError(f"PyAV couldn't load, so audio files can't be read: {reason}")

    stand_in = types.ModuleType("av")
    stand_in.__getattr__ = missing
    sys.modules["av"] = stand_in
    print(f"[stt] PyAV couldn't load ({reason}).\n"
          "      Speech still works; only reading audio files (Telegram voice notes) is off.")
    return reason


PYAV_BLOCKED = _without_blocked_pyav()
from faster_whisper import WhisperModel  # noqa: E402  (after the PyAV check)


def _load_one(name):
    """Use the copy already on disk first, so starting with no internet doesn't
    wait on a download check; download it only if it isn't there yet."""
    opts = dict(device=config.WHISPER_DEVICE, compute_type=config.WHISPER_COMPUTE)
    threads = int(getattr(config, "WHISPER_THREADS", 0) or 0)
    if threads:
        opts["cpu_threads"] = threads
    try:
        return WhisperModel(name, local_files_only=True, **opts)
    except Exception:
        return WhisperModel(name, **opts)


def _load():
    """The chosen model, else the smaller fallback (say the bigger one can't be
    downloaded right now): hearing a bit worse beats not hearing at all."""
    try:
        return _load_one(config.WHISPER_MODEL)
    except Exception as e:
        backup = getattr(config, "WHISPER_FALLBACK_MODEL", "")
        if not backup or backup == config.WHISPER_MODEL:
            raise
        print(f"[stt] couldn't load {config.WHISPER_MODEL} ({type(e).__name__}); using {backup}")
        return _load_one(backup)


VOCAB_FILE = "vocab.json"


def words() -> list:
    """His words Whisper should expect: config.STT_WORDS, ones he taught
    ("learn the word ..."), and his Canvas class names."""
    found = list(getattr(config, "STT_WORDS", []) or [])
    try:
        from brain import memory
        learned = memory._read(VOCAB_FILE, [])
        found += [w for w in learned if isinstance(w, str)] if isinstance(learned, list) else []
        canvas = memory._read("canvas.json", {})
        if isinstance(canvas, dict):
            found += [n for n in canvas.get("course_names", []) if isinstance(n, str)]
    except Exception:
        pass
    seen, out = set(), []
    for w in found:
        w = " ".join(w.split())[:60]
        if w and w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
    return out


def hint() -> str:
    """Whisper's initial prompt: it reads like earlier text, so the words in it
    come out spelled right instead of as sound-alikes ("bare book" -> breadboard).
    Kept short: Whisper only looks at the last ~220 tokens of it anyway."""
    vocab = words()
    if not vocab:
        return ""
    text = ""
    for w in vocab:
        if len(text) + len(w) > 600:
            break
        text += (", " if text else "") + w
    return f"Talking to {_name()} about {text}."


def _name():
    return getattr(config, "NAME_EN", "Klaus")


_model = None
_ready = threading.Event()


def _load_and_warm():
    """In the background, so Hikari is up while the model loads. Warming up
    once means the first real question isn't slow."""
    global _model
    t = time.perf_counter()
    try:
        _model = _load()
        list(_model.transcribe(np.random.uniform(-0.01, 0.01, 16000).astype(np.float32),
                               language="en", beam_size=1)[0])
    except Exception as e:
        print(f"[stt] {type(e).__name__}: {e}")
    finally:
        _ready.set()
        startup.mark("speech recognition (Whisper) loaded", t)


threading.Thread(target=_load_and_warm, daemon=True, name="whisper-load").start()


def _model_retry():
    global _model
    _model = _load()


NAME_PROMPT = "Klaus? Hey Klaus."


def transcribe(audio, hints: bool = True, name_check: bool = False) -> str:
    """hints=False for the "was that his name?" check, where hinting "Klaus"
    would make other short words sound like it. Always English."""
    if len(audio) == 0:
        return ""
    if not _ready.is_set():
        print("[stt] still loading the speech model, one moment")
        _ready.wait(120)
    if _model is None:
        _model_retry()
    opts = dict(language="en", beam_size=max(1, int(getattr(config, "WHISPER_BEAM_SIZE", 1))),
                vad_filter=True, without_timestamps=True, condition_on_previous_text=False,
                # keep a little sound either side of each stretch of speech, so a
                # quiet last word isn't trimmed off ("...the whiteboard" -> "...the")
                vad_parameters={"speech_pad_ms": 400})
    prompt = hint() if hints else ""
    if name_check:
        # "Was that his name?": one short word, with his name as the hint so it comes out spelled right.
        opts["initial_prompt"] = NAME_PROMPT
    elif prompt:
        opts["initial_prompt"] = prompt
    try:
        segments, _ = _model.transcribe(audio, **opts)
        text = " ".join(s.text.strip() for s in segments).strip()
    except TypeError:   # an older faster-whisper without some option: the plain way
        segments, _ = _model.transcribe(audio, language="en", beam_size=1, vad_filter=True)
        text = " ".join(s.text.strip() for s in segments).strip()
    if name_check:
        return text
    return "" if prompt and _echoes_hint(text, prompt) else text


def _echoes_hint(text: str, prompt: str) -> bool:
    """Whisper sometimes "hears" the hint itself in noise: that's not him."""
    low = text.lower()
    return "talking to jarvis about" in low or f"talking to {_name().lower()} about" in low
