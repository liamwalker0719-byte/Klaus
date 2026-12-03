"""The corner text panel: looks like the violet core page and stays where he drags it."""
import os

import pytest

import config
import theme
from brain import settings


@pytest.fixture
def mem(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    for attr in settings._ATTRS:  # apply() changes config: put it back after each test
        if hasattr(config, attr):
            monkeypatch.setattr(config, attr, getattr(config, attr))
    return tmp_path


def test_panel_position_is_saved_and_cleaned(mem):
    assert settings.app()["panel_position"] is None            # beside the orb until he moves it
    settings.save({"panel_position": ["-1500", 300.7]})         # a second monitor left of the main one
    assert settings.app()["panel_position"] == [-1500, 300]
    settings.save({"panel_position": "nonsense"})
    assert settings.app()["panel_position"] is None
    settings.save({"panel_position": None})
    assert settings.app()["panel_position"] is None


def test_panel_colours_match_the_core_page():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    page = open(os.path.join(here, "ui", "klaus.html"), encoding="utf-8").read()
    for colour in (theme.CORE_BG, theme.CORE_LINE, theme.CORE_TEXT, theme.CORE_MUTED, theme.CORE_DOT,
                   theme.CORE_FIELD, theme.CORE_FIELD_EDGE, theme.CORE_FOCUS):
        assert colour in page


class _Click:
    def __init__(self, x, y):
        self.x_root, self.y_root = x, y


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a screen")
def test_drag_the_panel_anywhere(mem, monkeypatch):  # pragma: no cover - only where Tk has a display
    tk = pytest.importorskip("tkinter")
    import gui
    import hotkeys
    monkeypatch.setattr(hotkeys, "start", lambda *a, **k: {})
    root = tk.Tk()
    try:
        w = gui.JarvisWidget(root)
        w.set_expanded(True, force=True)
        beside_orb = w._panel_xy()
        # a drag moves it and saves where it ended up
        w._panel_press(_Click(500, 40))
        w._panel_move(_Click(300, 340))
        w._panel_release(_Click(300, 340))
        assert w._panel_xy() == (beside_orb[0] - 200, beside_orb[1] + 300)
        assert settings.app()["panel_position"] == list(w._panel_xy())
        assert not w.typing
        # moving the orb leaves it where he put it
        w.right -= 100
        w._place()
        assert w._panel_xy() == (beside_orb[0] - 200, beside_orb[1] + 300)
        # a click (no drag) opens the text box instead
        w._panel_press(_Click(400, 400))
        w._panel_release(_Click(401, 400))
        assert w.typing
        # dragged off the screen: kept on it
        w._panel_press(_Click(0, 0))
        w._panel_move(_Click(-99999, 99999))
        w._panel_release(_Click(-99999, 99999))
        x, y = w._panel_xy()
        assert x == 0 and y == root.winfo_screenheight() - w.H
        # the right-click menu puts it back beside the orb
        w.panel_by_orb()
        assert w.panel_pos is None and settings.app()["panel_position"] is None
        # a new widget opens it where it was saved
        w._panel_press(_Click(0, 0))
        w._panel_move(_Click(-50, 60))
        w._panel_release(_Click(-50, 60))
        saved = w._panel_xy()
        root.destroy()
        root = tk.Tk()
        w = gui.JarvisWidget(root)
        assert w._panel_xy() == saved
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
