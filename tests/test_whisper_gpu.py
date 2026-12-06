"""The PC hears with a big Whisper model on the graphics card once it's checked to work there."""
import subprocess

import config


def test_no_card_stays_on_the_cpu(monkeypatch):
    from audio import stt
    monkeypatch.setattr(config, "WHISPER_GPU", "auto")
    monkeypatch.setattr(stt, "gpus", lambda: 0)
    monkeypatch.setattr(stt, "gpu_works", lambda: (_ for _ in ()).throw(AssertionError("checked with no card")))
    assert stt._move_to_gpu() is False


def test_turned_off(monkeypatch):
    from audio import stt
    monkeypatch.setattr(config, "WHISPER_GPU", "off")
    monkeypatch.setattr(stt, "gpus", lambda: 1)
    monkeypatch.setattr(stt, "gpu_works", lambda: (_ for _ in ()).throw(AssertionError("checked while off")))
    assert stt._move_to_gpu() is False


def test_missing_cuda_libraries_keep_the_cpu_model(monkeypatch, capsys):
    from audio import stt
    monkeypatch.setattr(config, "WHISPER_GPU", "auto")
    monkeypatch.setattr(stt, "gpus", lambda: 1)
    monkeypatch.setattr(stt, "_model", "cpu model")
    monkeypatch.setattr(stt, "on_gpu", False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 1, "", "Could not locate cudnn_ops64_9.dll"))
    assert stt._move_to_gpu() is False
    assert stt._model == "cpu model" and not stt.on_gpu
    assert "nvidia-cudnn-cu12" in capsys.readouterr().out


def test_card_works_so_its_model_takes_over(monkeypatch):
    from audio import stt
    monkeypatch.setattr(config, "WHISPER_GPU", "auto")
    monkeypatch.setattr(stt, "gpus", lambda: 1)
    monkeypatch.setattr(stt, "_model", "cpu model")
    monkeypatch.setattr(stt, "on_gpu", False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "GPU OK\n", ""))
    made = []

    class Model:
        def __init__(self, name, **opts):
            made.append((name, opts))

        def transcribe(self, audio, **opts):
            return iter([]), None
    monkeypatch.setattr(stt, "WhisperModel", Model)
    assert stt._move_to_gpu() is True
    assert stt.on_gpu and isinstance(stt._model, Model)
    assert made == [(config.WHISPER_GPU_MODEL, {"device": "cuda", "compute_type": config.WHISPER_GPU_COMPUTE})]


def test_more_readings_on_the_card(monkeypatch):
    import numpy as np
    from audio import stt
    seen = {}

    class Model:
        def transcribe(self, audio, **opts):
            seen.update(opts)
            return iter([]), None
    monkeypatch.setattr(stt, "_model", Model())
    monkeypatch.setattr(stt, "on_gpu", True)
    stt._ready.set()
    stt.transcribe(np.zeros(1600, dtype=np.float32), hints=False)
    assert seen["beam_size"] == config.WHISPER_GPU_BEAM_SIZE
    monkeypatch.setattr(stt, "on_gpu", False)
    stt.transcribe(np.zeros(1600, dtype=np.float32), hints=False)
    assert seen["beam_size"] == max(1, config.WHISPER_BEAM_SIZE)
