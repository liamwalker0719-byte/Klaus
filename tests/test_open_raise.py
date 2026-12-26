"""Opening something already running brings it forward; a launch that shows nothing is reported."""
import threading

import pytest

from skills import pc_control, quick_actions, timers
from tests.test_close_app import DESKTOP


@pytest.fixture
def pc(monkeypatch):
    open_now = list(DESKTOP)
    seen = {"raised": [], "started": [], "said": [], "threads": []}
    monkeypatch.setattr(pc_control, "IS_WINDOWS", True)
    monkeypatch.setattr(pc_control, "_windows", lambda: list(open_now))
    monkeypatch.setattr(pc_control.time, "sleep", lambda s: None)
    monkeypatch.setattr(pc_control, "_raise", lambda hwnd: seen["raised"].append(hwnd) or True)
    monkeypatch.setattr(pc_control, "_start_menu_shortcuts",
                        lambda: {"discord": r"C:\discord.lnk", "bambu studio": r"C:\bambu.lnk",
                                 "notepad": r"C:\notepad.lnk"})
    monkeypatch.setattr(pc_control, "_start_apps",
                        lambda: {"spotify": r"shell:AppsFolder\Spotify", "calculator": r"shell:AppsFolder\Calc"})
    monkeypatch.setattr(pc_control.os, "startfile", seen["started"].append, raising=False)
    # Only what this test says: another test's launch check can still be running in the background.
    monkeypatch.setattr(timers, "announce", lambda text: seen["said"].append(text)
                        if threading.current_thread() is threading.main_thread() else None)

    class NoThread:   # run the launch check later, by hand
        def __init__(self, target, args, **k):
            seen["threads"].append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(pc_control.threading, "Thread", NoThread)
    seen["open_now"] = open_now
    return seen


@pytest.mark.parametrize("said, hwnd", [("spotify", 1), ("discord", 7), ("calculator", 6)])
def test_already_open_is_brought_forward_not_reopened(pc, said, hwnd):
    out = pc_control.open_app({"name": said})
    assert "already open" in out and pc["raised"] == [hwnd] and pc["started"] == []


def test_a_site_already_showing_is_brought_forward(pc, monkeypatch):
    monkeypatch.setattr(quick_actions, "open_website", lambda a: "Opened in the browser.")
    assert "already open" in pc_control.open_app({"name": "youtube"}) and pc["raised"] == [2]


def test_cant_raise_it_so_open_it(pc, monkeypatch):   # a tray app: its window won't come forward
    monkeypatch.setattr(pc_control, "_raise", lambda hwnd: False)
    assert pc_control.open_app({"name": "spotify"}) == "Opened spotify."
    assert pc["started"] == [r"shell:AppsFolder\Spotify"]


def test_launch_that_shows_a_window_stays_quiet(pc):
    assert pc_control.open_app({"name": "bambu studio"}) == "Opened bambu studio."
    target, args = pc["threads"][0]
    pc["open_now"].append({"hwnd": 50, "pid": 9, "exe": "bambu-studio", "title": "Bambu Studio", "class": "x"})
    target(*args)
    assert pc["said"] == []


def test_launch_with_no_window_is_reported(pc):
    assert pc_control.open_app({"name": "notepad"}) == "Opened notepad."
    target, args = pc["threads"][0]
    target(*args)
    assert len(pc["said"]) == 1 and "don't see notepad" in pc["said"][0]
