"""klaus_ui.py: the animated core follows the voice loop's state."""
import json
import urllib.error
import urllib.request

import pytest

import config
import klaus_ui
import ui_events
import ui_status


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
    monkeypatch.setattr(klaus_ui, "_bring_forward", lambda: False)   # not his real windows
    monkeypatch.setattr(klaus_ui, "_opened_at", -1000.0)
    monkeypatch.setattr(klaus_ui, "_open", opened.append)
    monkeypatch.setattr(config, "KLAUS_UI_PORT", 0)   # a free port, not the running Klaus's
    found = offline._command(offline._clean(said))
    assert found and found[0] == "open_app", found
    try:
        assert pc_control.open_app(found[1]) == "Opened the interface."
    finally:
        klaus_ui.stop()
    assert opened and opened[0].startswith("http://localhost:")


def test_does_not_open_a_window_when_klaus_starts(monkeypatch):
    """A new window at every start piled up on his screen: it opens only when he asks."""
    opened = []
    monkeypatch.setattr(klaus_ui, "_open", opened.append)
    try:
        klaus_ui.start(port=0)
    finally:
        klaus_ui.stop()
    assert opened == []


def test_klaus_open_up_opens_one_window_only(monkeypatch):
    from brain import offline
    from skills import pc_control
    windows, opened, raised = [], [], []
    monkeypatch.setattr(klaus_ui.sys, "platform", "win32")
    monkeypatch.setattr(klaus_ui, "_opened_at", -1000.0)
    monkeypatch.setattr(klaus_ui, "_open", opened.append)
    monkeypatch.setattr(config, "KLAUS_UI_PORT", 0)
    monkeypatch.setattr(pc_control, "_windows", lambda: list(windows))
    monkeypatch.setattr(pc_control, "_raise", lambda hwnd: raised.append(hwnd) or True)
    name, args = offline._command(offline._clean("Open up."))
    assert name == "open_app"
    try:
        assert pc_control.open_app(args) == "Opened the interface."
        pc_control.open_app(args)                      # asked again while it's loading
        windows.append({"hwnd": 5, "pid": 1, "exe": "msedge", "title": "KLAUS \u00b7 Home", "class": "x"})
        assert pc_control.open_app(args) == "Here you go, sir."
    finally:
        klaus_ui.stop()
    assert len(opened) == 1 and raised == [5]
    assert offline._command("open up spotify") == ("open_app", {"name": "spotify"})


def test_the_window_is_found_by_the_pages_title():
    with open(klaus_ui.PAGE, encoding="utf-8") as f:
        assert "<title>" + klaus_ui.TITLE in f.read()


def _ask(server, path, body=None, **headers):
    req = urllib.request.Request(server + path, data=body and json.dumps(body).encode(), headers=headers)
    return json.loads(urllib.request.urlopen(req, timeout=5).read())


def test_page_shows_the_day_and_telemetry(server, monkeypatch):
    monkeypatch.setattr(ui_status, "_day", lambda: {"today": [], "due": [], "alerts": []})
    monkeypatch.setattr(ui_status, "_gpu", lambda: {"load": 5, "mem_used_gb": 2, "mem_total_gb": 12, "temp_c": 40})
    monkeypatch.setattr(ui_status, "_cache", {})
    monkeypatch.setattr(ui_status, "_said", type(ui_status._said)(maxlen=8))
    ui_events.emit("you", "what's due?")
    ui_events.emit("jarvis", "One thing.")
    ui_events.emit("jarvis", "Problem set 7.")
    got = _ask(server, "/api/status", **{"X-Klaus": "1"})
    assert got["said"] == [["you", "what's due?"], ["klaus", "One thing. Problem set 7."]]
    assert got["gpu"]["temp_c"] == 40 and got["day"]["due"] == [] and "connected" in got["pi"]


def test_one_broken_reading_does_not_take_the_page_down(monkeypatch):
    monkeypatch.setattr(ui_status, "_cache", {})
    monkeypatch.setattr(ui_status, "_day", lambda: None)

    def broken():
        raise OSError("no nvidia-smi")
    monkeypatch.setattr(ui_status, "_gpu", broken)
    assert ui_status.snapshot()["gpu"] is None


def test_processor_use_from_one_look_to_the_next(monkeypatch):
    from types import SimpleNamespace

    class T(tuple):
        idle = property(lambda self: self[2])
    looks = [T((10, 10, 80)), T((30, 20, 150))]
    monkeypatch.setattr(ui_status, "psutil", SimpleNamespace(cpu_times=lambda: looks.pop(0)))
    monkeypatch.setattr(ui_status, "_cpu_was", None)
    assert ui_status._cpu() == 0 and ui_status._cpu() == 30


def test_buttons_and_typing_go_to_klaus_but_not_from_other_sites(server, monkeypatch):
    import queue
    box = queue.Queue()
    monkeypatch.setattr(ui_events, "inbox", box)
    assert _ask(server, "/api/do", {"say": " turn off the lights "}, **{"X-Klaus": "1"}) == {"ok": True}
    assert box.get_nowait() == ("text", "turn off the lights")
    for path, body, headers in (("/api/do", {"say": "unlock"}, {}), ("/api/status", None, {}),
                                ("/api/do", {"say": "unlock"}, {"X-Klaus": "1", "Host": "evil.test"})):
        with pytest.raises(urllib.error.HTTPError) as e:
            _ask(server, path, body, **headers)
        assert e.value.code == 403
    assert box.empty()


def test_greets_and_waits_as_klaus():
    import config
    from audio import stt
    assert config.GREETING == "Klaus, at your service, sir."
    assert "Hey Klaus" in stt.NAME_PROMPT
