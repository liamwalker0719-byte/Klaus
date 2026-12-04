"""The corner orb drawn as the violet core of ui/klaus.html, and the Rainmeter skin's core pictures."""
import os
import re

import pytest

pytest.importorskip("PIL.ImageDraw")
import numpy as np  # noqa: E402

import core_orb  # noqa: E402
from brain import settings  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_each_state_has_the_page_colours():
    r = core_orb.CoreRenderer(96)
    frames = [np.asarray(r.render(3.0, state), float) for state in range(4)]
    assert all(f.shape == (96, 96, 3) for f in frames)
    cyan = lambda f: ((f[..., 1] > 170) & (f[..., 2] > 170) & (f[..., 0] < 140)).sum()
    orange = lambda f: ((f[..., 0] > 190) & (f[..., 1] > 90) & (f[..., 2] < 110)).sum()
    assert cyan(frames[1]) > 10 * max(1, cyan(frames[0]))        # listening lights the ribs cyan
    assert orange(frames[2]) > 10 * max(1, orange(frames[0]))    # thinking lights them orange
    centre = frames[0][44:52, 44:52].mean((0, 1))
    assert centre[0] > 180 and centre[2] > 220                   # the bright violet heart
    assert tuple(frames[0][2, 48]) != tuple(frames[0][48, 48])   # a dark disc around it


def test_it_moves():
    r = core_orb.CoreRenderer(64)
    assert not np.array_equal(np.asarray(r.render(1.0, 0)), np.asarray(r.render(1.5, 0)))


def test_still_has_see_through_corners():
    img = core_orb.still(48, 2)
    assert img.mode == "RGBA" and img.getpixel((0, 0))[3] == 0 and img.getpixel((24, 24))[3] == 255


def test_rainmeter_has_a_core_picture_for_every_state():
    ini = open(os.path.join(HERE, "rainmeter", "Klaus", "Dashboard", "Dashboard.ini"), encoding="utf-8").read()
    assert "ImageName=#@#core-#State#.png" in ini
    states = set(re.findall(r"!SetVariable State (\w+)", ini))
    assert states == {"standby", "listening", "thinking", "speaking"}
    for state in states:
        assert os.path.isfile(os.path.join(HERE, "rainmeter", "Klaus", "@Resources", f"core-{state}.png"))


def test_orb_look_setting(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    for attr in settings._ATTRS:
        if hasattr(config, attr):
            monkeypatch.setattr(config, attr, getattr(config, attr))
    assert settings.app()["orb_style"] == "violet core"
    settings.save({"orb_style": "classic"})
    assert settings.app()["orb_style"] == "classic"
    settings.save({"orb_style": "sparkly"})
    assert settings.app()["orb_style"] == "violet core"


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a screen")
def test_widget_uses_the_core_and_falls_back(monkeypatch):  # pragma: no cover - only where Tk has a display
    tk = pytest.importorskip("tkinter")
    pytest.importorskip("PIL.ImageTk")
    import gui
    import hotkeys
    monkeypatch.setattr(hotkeys, "start", lambda *a, **k: {})
    root = tk.Tk()
    try:
        w = gui.JarvisWidget(root)
        assert isinstance(w.orb, core_orb.CoreOrb)
        w.orb.frame("thinking", 0.0)
        w.prefs = {**w.prefs, "orb_style": "classic"}
        assert isinstance(w._make_orb(w.orb_canvas, w.size), gui.Orb)
        monkeypatch.setattr(core_orb, "CoreOrb", lambda *a: 1 / 0)   # Pillow broken: the classic orb
        w.prefs = {**w.prefs, "orb_style": "violet core"}
        assert isinstance(w._make_orb(w.orb_canvas, w.size), gui.Orb)
    finally:
        root.destroy()
