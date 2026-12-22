import io
from unittest.mock import Mock

import pytest
import requests

import bench_voice
from brain import llm
from skills import freefall_screen


def test_freefall_only_on_explicit_screen_command(monkeypatch):
    assert freefall_screen.question("Explain free fall") is None
    assert freefall_screen.question("look at my screen and open settings") is None
    monkeypatch.setattr(freefall_screen, "answer", lambda q: "Textured PEI." if "plate" in q else "wrong")
    monkeypatch.setattr(llm, "_system_prompt", lambda *a: pytest.fail("unnecessary general model call"))
    assert list(llm.think_stream("Use Freefall to look at my screen. Which plate is selected?")) == ["Textured PEI."]


def test_cloud_vision_model_never_captures(monkeypatch):
    monkeypatch.setenv("KLAUS_FREEFALL_MODEL", "vision:cloud")
    monkeypatch.setattr(freefall_screen.screen, "capture", lambda: pytest.fail("unexpected screen capture"))
    assert "local Ollama" in freefall_screen.answer("Which plate?")


def test_local_connection_failure_can_use_next_provider(monkeypatch):
    monkeypatch.setattr(llm.providers, "order", lambda: ["ollama", "groq"])
    monkeypatch.setattr(llm.providers, "free_targets", lambda name: [{"model": name}])
    rest = Mock()
    monkeypatch.setattr(llm.providers, "rest", rest)

    def turn(*args):
        if args[-1]["model"] == "ollama":
            raise requests.ConnectionError("connection refused")
        yield "Backup answered."

    monkeypatch.setattr(llm, "_openai_turn", turn)
    assert list(llm._chain("hi", "sys", [], [])) == ["Backup answered."]
    assert rest.call_args.args[0] == "ollama"


def test_benchmark_times_output_tokens_only(monkeypatch):
    events = b'{"message":{"content":"It works."}}\n{"done":true,"eval_count":60,"eval_duration":1500000000}\n'
    monkeypatch.setattr(bench_voice, "urlopen", lambda *a, **k: io.BytesIO(events))
    monkeypatch.setattr(bench_voice.time, "perf_counter", iter([0.0, 0.5]).__next__)
    assert bench_voice.measure("test", "hello", 8192) == (0.5, 40, "It works.")
