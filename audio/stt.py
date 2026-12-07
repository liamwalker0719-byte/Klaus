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
    # His own words first: Whisper reads only so much of the hint, so the built-in list is what gets cut.
    found = []
    try:
        from brain import memory
        learned = memory._read(VOCAB_FILE, [])
        found += [w for w in reversed(learned) if isinstance(w, str)] if isinstance(learned, list) else []
        canvas = memory._read("canvas.json", {})
        if isinstance(canvas, dict):
            found += [n for n in canvas.get("course_names", []) if isinstance(n, str)]
    except Exception:
        pass
    found += list(getattr(config, "STT_WORDS", []) or [])
    seen, out = set(), []
    for w in found:
        w = " ".join(w.split())[:60]
        if w and w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
    return out


HINT_CHARS = 800   # about 190 tokens: Whisper reads at most ~220 of the prompt


def hint() -> str:
    """Whisper's initial prompt: it reads like earlier text, so the words in it
    come out spelled right instead of as sound-alikes ("bare book" -> breadboard).
    Kept short: Whisper only looks at the last ~220 tokens of it anyway."""
    vocab = words()
    if not vocab:
        return ""
    text = ""
    for w in vocab:
        if len(text) + len(w) > HINT_CHARS:
            break
        text += (", " if text else "") + w
    return f"Talking to {_name()} about {text}."


def _name():
    return getattr(config, "NAME_EN", "Klaus")


_model = None
_ready = threading.Event()
on_gpu = False   # True once the big model on the graphics card took over


def cuda_dirs():
    """Windows: the folders where pip put the CUDA libraries (site-packages/nvidia/*/bin)."""
    import glob
    import os
    import site
    roots = list(getattr(site, "getsitepackages", lambda: [])()) + [site.getusersitepackages(), sys.prefix,
                                                                    os.path.join(sys.prefix, "Lib", "site-packages")]
    found = []
    for root in roots:
        for d in sorted(glob.glob(os.path.join(root, "nvidia", "*", "bin"))):
            if d not in found:
                found.append(d)
    return found


def _use_cuda_dirs():
    import os
    for d in cuda_dirs():
        try:
            os.add_dll_directory(d)
        except (AttributeError, OSError):
            pass
        path = os.environ["PATH"] if "PATH" in os.environ else ""
        if d not in path:
            os.environ["PATH"] = d + os.pathsep + path


def gpus() -> int:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count()
    except Exception:
        return 0


# Run in a separate Python: a missing CUDA library can end the whole process instead of raising,
# so the card is tried there first. It also downloads the model the first time.
_GPU_CHECK = r"""
import os, sys
for d in sys.argv[3:]:
    try: os.add_dll_directory(d)
    except (AttributeError, OSError): pass
    os.environ["PATH"] = d + os.pathsep + (os.environ["PATH"] if "PATH" in os.environ else "")
import numpy as np
from faster_whisper import WhisperModel
m = WhisperModel(sys.argv[1], device="cuda", compute_type=sys.argv[2])
list(m.transcribe(np.random.uniform(-0.01, 0.01, 16000).astype(np.float32), language="en", beam_size=1)[0])
print("GPU OK")
"""


def gpu_works() -> bool:
    """Does the big model run on the graphics card? Checked in a separate Python (downloads it once)."""
    import subprocess
    try:
        r = subprocess.run([sys.executable, "-c", _GPU_CHECK, config.WHISPER_GPU_MODEL,
                            config.WHISPER_GPU_COMPUTE] + cuda_dirs(),
                           capture_output=True, text=True, timeout=1800,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[stt] couldn't check the graphics card: {e}")
        return False
    if "GPU OK" in (r.stdout or ""):
        return True
    why = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()[-1:] or [f"exit code {r.returncode}"]
    print(f"[stt] the graphics card can't run Whisper yet ({why[0][:200]}); hearing on the CPU.\n"
          '      To use it: venv\\Scripts\\pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"  then restart Klaus.')
    return False


def _move_to_gpu():
    """Swap in the big model on the card if it works there; the CPU model keeps hearing until then."""
    global _model, on_gpu
    if getattr(config, "WHISPER_GPU", "off") == "off" or not gpus():
        return False
    t = time.perf_counter()
    if not gpu_works():
        return False
    try:
        _use_cuda_dirs()
        model = WhisperModel(config.WHISPER_GPU_MODEL, device="cuda", compute_type=config.WHISPER_GPU_COMPUTE)
        list(model.transcribe(np.random.uniform(-0.01, 0.01, 16000).astype(np.float32),
                              language="en", beam_size=1)[0])
    except Exception as e:
        print(f"[stt] the graphics card model didn't load ({type(e).__name__}: {e}); hearing on the CPU")
        return False
    _model, on_gpu = model, True
    print(f"[stt] hearing with {config.WHISPER_GPU_MODEL} on the graphics card ({time.perf_counter() - t:.0f}s to set up)")
    return True


def _load_and_warm():
    """In the background, so Klaus is up while the model loads. Warming up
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
    try:
        _move_to_gpu()
    except Exception as e:
        print(f"[stt] graphics card: {type(e).__name__}: {e}")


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
    beam = getattr(config, "WHISPER_GPU_BEAM_SIZE" if on_gpu else "WHISPER_BEAM_SIZE", 1)
    opts = dict(language="en", beam_size=max(1, int(beam or 1)),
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
