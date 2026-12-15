import threading

import numpy as np
import pytest

import config
import main
from audio import recorder, tts
from brain import telemetry
from tests.test_brain import llm  # noqa: F401


@pytest.fixture
def broker(monkeypatch):
    monkeypatch.setenv("KLAUS_MQTT_HOST", "test.invalid")
    monkeypatch.setattr(telemetry, "_snapshots", {})


def test_readings_expire_and_ignore_invalid_updates(broker, monkeypatch):
    monkeypatch.setattr(telemetry, "time", type("Clock", (), {"time": lambda: 1000}))
    payload = b'{"temperature":22.5,"humidity":48}'
    telemetry.ingest("room", payload, retained=True)
    assert "fresh" in telemetry.answer("room temperature")
    telemetry.ingest("room", payload)
    telemetry.ingest("room", b'{"temperature":33,"humidity":102}')
    assert telemetry.answer("what's the temperature in my room") == "22.5 degrees Celsius."
    assert telemetry.answer("room humidity") == "48 percent humidity."
    assert telemetry.answer("temperature outside") is None
    assert telemetry.answer("room humidity and turn off lights") is None
    monkeypatch.setattr(telemetry.time, "time", lambda: 1121)
    assert "fresh" in telemetry.answer("room conditions")


def test_quick_commands_skip_network_and_prompt(llm, broker, monkeypatch):
    monkeypatch.setattr(config, "QUICK_COMMANDS", True)
    monkeypatch.setattr(llm.network, "online", lambda: pytest.fail("network probe"))
    monkeypatch.setattr(llm, "_system_prompt", lambda *_: pytest.fail("prompt"))
    telemetry.ingest("printer", b'{"print":{"gcode_state":"RUNNING","mc_percent":64}}')
    assert list(llm.think_stream("Printer status?")) == ["The printer is printing at 64 percent."]
    assert list(llm.think_stream("what time is it"))[0].startswith("It's")
    calls = []
    monkeypatch.setattr(llm.skills, "run", lambda name, args: calls.append(name) or "Lights off.")
    assert list(llm.think_stream("lights off")) == ["Lights off."]
    assert calls == ["light"]


def test_no_duplicate_on_offline_failure(llm, monkeypatch):
    monkeypatch.setattr(config, "QUICK_COMMANDS", True)
    monkeypatch.setattr(llm.network, "online", lambda: False)
    calls = []
    monkeypatch.setattr(llm.skills, "run", lambda name, args: calls.append(name) or "Couldn't connect.")
    assert list(llm.think_stream("lights off")) == ["Couldn't connect."]
    assert calls == ["light"]


def test_trim_only_old_tool_notes(llm, monkeypatch):
    old = {"role": "assistant", "content": "Done. [tools used: light -> on]"}
    latest = {"role": "assistant", "content": "Set. [tools used: timer -> 12]"}
    monkeypatch.setattr(llm, "_history", [old, {"role": "user", "content": "timer"}, latest])
    assert llm._conversation()[0]["content"] == "Done."
    assert llm._conversation()[-1] == latest
    assert "tools used" in old["content"]
    assert "never call yourself Klaus" not in llm._system_prompt()


@pytest.mark.parametrize("chunks,finished,tail", [(4, True, 3), (3, False, 15), (16, False, 26)])
def test_short_and_long_pauses(monkeypatch, chunks, finished, tail):
    levels = iter([2000]*chunks + [0]*40)
    class Mic:
        def read(self, size):
            return np.full((size, 1), next(levels), dtype=np.int16), False
    monkeypatch.setattr(recorder, "is_speech", lambda chunk: bool(chunk[0]))
    monkeypatch.setattr(recorder.smart_turn, "load", lambda: True)
    monkeypatch.setattr(recorder.smart_turn, "is_finished", lambda _: finished)
    assert len(recorder.record_until_silence(Mic())) == (chunks+tail)*recorder.CHUNK
    assert recorder.last_voice_time() is not None


def test_render_overlaps_generation(monkeypatch):
    ready = threading.Event()
    played, overlap = [], []
    def generate(_):
        yield "First."
        ready.set()
        yield "Second."
    def render(line):
        overlap.append(ready.wait(1))
        return line
    monkeypatch.setattr(main, "think_stream", generate)
    monkeypatch.setattr(tts, "synthesize", render)
    monkeypatch.setattr(tts, "play", played.append)
    main.respond("hello")
    assert played == ["First.", "Second."] and all(overlap)


def test_timing_hook_is_one_shot():
    calls = []
    tts.on_output(lambda: calls.append(True))
    tts._started()
    tts._started()
    assert calls == [True]
