"""The orb's "Listen on this PC's mic" switch: off, only the Pi hub's desk mic hears him."""
import importlib
import sys
import types

import numpy as np
import pytest

import config
from brain import memory, settings


class LoudModel:
    """A wake-word model that hears "Hey Klaus" in every chunk."""
    def __init__(self, **kw):
        self.models = {"hey_jarvis": None}

    def predict(self, chunk):
        return {"hey_jarvis": 1.0}

    def reset(self):
        pass


@pytest.fixture
def ww(monkeypatch):
    oww = types.ModuleType("openwakeword")
    oww.utils = types.SimpleNamespace(download_models=lambda: None)
    model_mod = types.ModuleType("openwakeword.model")
    model_mod.Model = LoudModel
    monkeypatch.setitem(sys.modules, "openwakeword", oww)
    monkeypatch.setitem(sys.modules, "openwakeword.model", model_mod)
    monkeypatch.delitem(sys.modules, "audio.wakeword", raising=False)
    monkeypatch.setattr(config, "WAKE_VERIFIER", None)
    monkeypatch.setattr(config, "ROOM_CONTEXT", False)
    mod = importlib.import_module("audio.wakeword")
    yield mod
    sys.modules.pop("audio.wakeword", None)


def _stream():
    return types.SimpleNamespace(read=lambda n: (np.ones((1280, 1), np.int16), False))


def test_mic_on_hears_the_wake_word(ww, monkeypatch):
    monkeypatch.setattr(config, "PC_MIC", True)
    assert ww.wait_for_wake_word(_stream()) is None   # woken


def test_mic_off_ignores_the_wake_word_but_still_takes_typing(ww, monkeypatch):
    monkeypatch.setattr(config, "PC_MIC", False)
    polls = iter([None] * 50 + [("text", "lights on")])
    assert ww.wait_for_wake_word(_stream(), poll=lambda: next(polls)) == ("text", "lights on")


@pytest.fixture
def mem(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    for attr in settings._ATTRS:
        if hasattr(config, attr):
            monkeypatch.setattr(config, attr, getattr(config, attr))
    return tmp_path


def test_switch_is_saved_and_put_into_config(mem):
    assert settings.app()["pc_mic"] is True
    settings.save({"pc_mic": False})
    assert config.PC_MIC is False and memory._read(settings.FILE, {})["pc_mic"] is False
    settings.save({"pc_mic": True})
    assert config.PC_MIC is True
