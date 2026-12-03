"""klaus_ui.py: the animated core follows the voice loop's state."""
import urllib.request

import pytest

import klaus_ui
import ui_events


@pytest.fixture
def server():
    srv = klaus_ui.start(port=0, open_window=False)
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    klaus_ui.stop()


def test_states_map_to_the_page_names():
    for voice, page in (("listening", "listening"), ("thinking", "thinking"), ("speaking", "speaking"),
                        ("idle", "standby"), ("off", "standby")):
        ui_events.emit("status", voice)
        assert klaus_ui.state() == page


def test_other_events_and_unknown_states_are_ignored():
    ui_events.emit("status", "thinking")
    ui_events.emit("you", "turn on my desk lights")
    ui_events.emit("status", "dancing")
    assert klaus_ui.state() == "thinking"


def test_serves_the_page_and_state(server):
    page = urllib.request.urlopen(server + "/", timeout=5).read().decode()
    assert "KLAUS" in page and "EventSource('/events')" in page
    ui_events.emit("status", "speaking")
    assert urllib.request.urlopen(server + "/state", timeout=5).read() == b"speaking"


def test_event_stream_sends_the_current_state_then_changes(server):
    ui_events.emit("status", "listening")
    stream = urllib.request.urlopen(server + "/events", timeout=5)
    assert stream.readline() == b"data: listening\n"
    stream.readline()                      # blank line ends the event
    ui_events.emit("status", "thinking")
    assert stream.readline() == b"data: thinking\n"
    stream.close()


def test_only_this_pc_can_connect(server):
    assert klaus_ui._server.server_address[0] == "127.0.0.1"


def test_ollama_answers_without_thinking_by_default(monkeypatch):
    import config
    from brain import offline, providers
    monkeypatch.setattr(config, "OLLAMA_THINK", False)
    assert all(t["extra"] == {"reasoning_effort": "none"} for t in providers.free_targets("ollama"))
    assert offline.target()["extra"] == {"reasoning_effort": "none"}
    monkeypatch.setattr(config, "OLLAMA_THINK", True)
    assert all(t["extra"] == {} for t in providers.free_targets("ollama"))


@pytest.mark.parametrize("said", ["open ui", "Open UI.", "can you open up your UI?", "open the interface"])
def test_open_ui_by_voice_opens_the_window(monkeypatch, said):
    from brain import offline
    from skills import pc_control
    import config
    opened = []
    monkeypatch.setattr(klaus_ui, "_open", opened.append)
    monkeypatch.setattr(config, "KLAUS_UI_PORT", 0)   # a free port, not the running Klaus's
    found = offline._command(offline._clean(said))
    assert found and found[0] == "open_app", found
    try:
        assert pc_control.open_app(found[1]) == "Opened the interface."
    finally:
        klaus_ui.stop()
    assert opened and opened[0].startswith("http://localhost:")


def test_greets_and_waits_as_klaus():
    import config
    from audio import stt
    assert config.GREETING == "Klaus, at your service, sir."
    assert "Hey Klaus" in stt.NAME_PROMPT
