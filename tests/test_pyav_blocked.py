"""Windows Smart App Control can block PyAV's DLL: Klaus must still hear."""
import builtins
import importlib
import importlib.machinery
import sys

import pytest

MSG = "DLL load failed while importing _core: An Application Control policy has blocked this file."


def _real_faster_whisper():
    """Installed for real (the test setup may have a stand-in in sys.modules; look past it)."""
    return importlib.machinery.PathFinder.find_spec("faster_whisper") is not None


def _ours(name):
    return name in ("av", "audio.stt") or name.startswith(("av.", "faster_whisper"))


@pytest.mark.skipif(not _real_faster_whisper(), reason="needs faster-whisper installed")
def test_speech_loads_when_pyav_is_blocked(monkeypatch, capsys):
    real = builtins.__import__

    def blocked(name, *a, **k):
        if (name == "av" or name.startswith("av.")) and name not in sys.modules:   # a loaded stand-in is found
            raise ImportError(MSG)
        return real(name, *a, **k)

    saved = {n: m for n, m in sys.modules.items() if _ours(n)}
    for name in saved:
        del sys.modules[name]
    monkeypatch.setattr(builtins, "__import__", blocked)
    try:
        stt = importlib.import_module("audio.stt")
        assert stt.PYAV_BLOCKED == MSG
        assert stt.WhisperModel is not None
        assert "Speech still works" in capsys.readouterr().out
        import av
        with pytest.raises(ImportError, match="audio files can't be read"):
            av.open("note.ogg")
    finally:
        monkeypatch.undo()
        for name in [n for n in sys.modules if _ours(n)]:
            del sys.modules[name]
        sys.modules.update(saved)
