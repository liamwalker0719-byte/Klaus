from pathlib import Path
import subprocess

import pytest

import skills
import config
from brain import paid
from skills import claude_code as cc, think_router as router
from tests.test_cheapest_brain import brain  # noqa: F401


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    monkeypatch.setattr(config, "THINK_PROVIDER", "auto")
    monkeypatch.setattr(cc, "_think", None)
    monkeypatch.setattr(cc, "THINK_MODEL", "auto")
    monkeypatch.setattr(router.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(paid, "ask_first", lambda: True)


@pytest.mark.parametrize("question,provider,model", [
    ("Think hard about my RLC circuit", "openai", config.CODEX_MODEL),
    ("Think hard and derive the transfer function", "openai", config.CODEX_DEEP_MODEL),
    ("Think hard about my cover letter", "claude", "sonnet"),
    ("Think hard, what is the capital of Spain", "claude", "haiku"),
    ("Ask Claude to derive the transfer function", "claude", "opus"),
    ("Ask Haiku about circuits", "claude", "haiku"),
    ("Ask Chat GPT about a cover letter", "openai", config.CODEX_MODEL),
    ("Use Codex to debug my equation", "openai", config.CODEX_DEEP_MODEL),
    ("ask open ai about my essay", "openai", config.CODEX_MODEL),
])
def test_pick(question, provider, model):
    assert skills.route(question)["direct"] == [("think_hard", {"question": question})]
    assert "Not sent yet" in cc.think_hard({"question": question})
    pending = cc._pending()
    assert (pending["provider"], pending["model"]) == (provider, model)


def test_one_provider(monkeypatch):
    monkeypatch.setattr(router.shutil, "which", lambda name: name if name == "codex" else None)
    assert router.choose("Think hard about an essay", "sonnet") == "openai"
    assert "Install Claude" in cc.think_hard({"question": "Ask Claude about math"})
    monkeypatch.setattr(router.shutil, "which", lambda name: name if name == "claude" else None)
    assert router.choose("Think hard about an integral", "opus") == "claude"
    assert "Install Codex" in cc.think_hard({"question": "Ask ChatGPT about math"})


def test_confirmation_is_pinned_and_spoken_directly(brain, monkeypatch):
    sent = []
    monkeypatch.setattr(router, "ask", lambda *args: (sent.append(args) or "42.", ""))
    q = "Ask ChatGPT what six times seven is"
    assert list(brain.llm.think_stream(q)) == ["Shall I ask ChatGPT?"]
    assert not sent
    assert "Wait" in cc.think_hard({"confirmed": True})
    monkeypatch.setattr(config, "THINK_PROVIDER", "claude")
    assert list(brain.llm.think_stream("yes", followup=True)) == ["42."]
    assert sent == [(q, config.CODEX_MODEL, cc.THINK_TIMEOUT)]
    assert not brain.claude and not brain.sent and not cc.think_waiting()


def test_cancel_or_timeout_no_other_provider(brain, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("codex", 3)
    monkeypatch.setattr(subprocess, "run", timeout)
    cc.think_hard({"question": "ask chatgpt why"})
    skills.route("no")
    assert not cc.think_waiting()
    monkeypatch.setattr(paid, "ask_first", lambda: False)
    out = list(brain.llm.think_stream("Ask ChatGPT why"))
    assert "too long" in out[0] and not brain.sent and not brain.claude


def test_codex_uses_stdin_and_last_message(monkeypatch):
    question = "what is 10% & 2 > 1?"
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("CODEX_API_KEY", "fake")
    def run(cmd, **kw):
        assert cmd[1] == "exec" and cmd[-1] == "-"
        assert question not in str(cmd) and question in kw["input"]
        assert not {"OPENAI_API_KEY", "CODEX_API_KEY"} & kw["env"].keys()
        assert "read-only" in cmd and "features.shell_tool=false" in cmd
        assert "--ignore-user-config" in cmd and "--ephemeral" in cmd
        Path(cmd[cmd.index("--output-last-message")+1]).write_text("Answer.", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "noise", "")
    monkeypatch.setattr(subprocess, "run", run)
    assert router.ask(question, "example", 10) == ("Answer.", "")


def test_long_replies_queue_without_losing_text(brain, monkeypatch):
    answer = "Start with Kirchhoff's current law. " + "Then solve the circuit. " * 10
    monkeypatch.setattr(router, "ask", lambda *args: (answer, ""))
    monkeypatch.setattr(paid, "ask_first", lambda: False)
    chunks = list(brain.llm.think_stream("Ask ChatGPT to explain Kirchhoff's law"))
    assert len(chunks) > 1
    assert " ".join(chunks) == answer.strip()
