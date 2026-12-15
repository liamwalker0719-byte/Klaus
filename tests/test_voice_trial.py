import io
import json
import os
import sys
from types import SimpleNamespace

import voice_trial


def test_comparison_is_local_and_has_no_tools(monkeypatch, capsys):
    calls = []

    def post(url, data, timeout):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert "tools" not in json.loads(data)
        calls.append(url)
        return io.BytesIO(b'{"message":{"content":"32"}}\n{"done":true}\n')

    monkeypatch.setattr(voice_trial.urllib.request, "urlopen", post)
    voice_trial.benchmark("qwen3.5:9b")
    assert len(calls) == 4
    assert "Median first text" in capsys.readouterr().out


def test_profile_launch(monkeypatch):
    calls = []
    monkeypatch.setattr(sys, "argv", ["voice_trial.py", "abliterated"])
    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.setattr(os, "chdir", lambda _: None)
    monkeypatch.setattr(voice_trial.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=1))
    monkeypatch.setattr(voice_trial.subprocess, "call", lambda cmd: calls.append(cmd) or 0)
    assert voice_trial.main() == 0
    tag = "huihui_ai/qwen3.5-abliterated:9b"
    assert os.environ["KLAUS_OLLAMA_MODEL"] == tag
    assert os.environ["KLAUS_NO_UPDATE"] == "1"
    assert calls == [["ollama", "show", tag], ["ollama", "pull", tag], [sys.executable, "gui.py"]]
