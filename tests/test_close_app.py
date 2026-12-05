"""Opening apps finds Store apps too, and "close X" closes an app's windows or a site's tab."""
import pytest

from brain import offline
from skills import pc_control, quick_actions


def W(hwnd, exe, title, cls="Chrome_WidgetWin_1", pid=None):
    return {"hwnd": hwnd, "pid": pid or hwnd + 1000, "exe": exe, "title": title, "class": cls}


DESKTOP = [
    W(1, "spotify", "Spotify Premium"),
    W(2, "brave", "Lo-fi beats to study to - YouTube - Brave"),
    W(3, "winword", "Lab 3 report - Word", cls="OpusApp"),
    W(4, "explorer", "Program Manager", cls="Progman"),
    W(5, "explorer", "Downloads", cls="CabinetWClass"),
    W(6, "applicationframehost", "Calculator", cls="ApplicationFrameWindow"),
    W(7, "discord", "#general | Klaus dev - Discord"),
    W(8, "pythonw", "KLAUS"),
]


@pytest.fixture
def desktop(monkeypatch):
    open_now = list(DESKTOP)
    closed, tabs = [], []
    monkeypatch.setattr(pc_control, "IS_WINDOWS", True)
    monkeypatch.setattr(pc_control, "_windows", lambda: list(open_now))
    monkeypatch.setattr(pc_control.time, "sleep", lambda s: None)

    def close(hwnd):
        closed.append(hwnd)
        open_now[:] = [w for w in open_now if w["hwnd"] != hwnd]

    monkeypatch.setattr(pc_control, "_ask_to_close", close)
    monkeypatch.setattr(pc_control, "_close_tab",
                        lambda site, windows: tabs.append(site) or sum(site in w["title"].lower() and
                                                                       w["exe"] in pc_control.BROWSER_EXES
                                                                       for w in windows))
    return closed, tabs, open_now


@pytest.mark.parametrize("said, hwnds", [
    ("spotify", [1]), ("the Spotify app", [1]), ("word", [3]), ("Microsoft Word", [3]),
    ("calculator", [6]), ("file explorer", [5]), ("discord", [7]), ("brave", [2]),
])
def test_close_an_app(desktop, said, hwnds):
    closed, tabs, _ = desktop
    out = pc_control.close_app({"name": said})
    assert closed == hwnds and out.startswith("Closed ") and not tabs


def test_close_a_website_closes_its_tab_not_the_browser(desktop):
    closed, tabs, _ = desktop
    assert pc_control.close_app({"name": "YouTube"}) == "Closed the youtube tab."
    assert tabs == ["youtube"] and closed == []


def test_not_open(desktop):
    closed, _, _ = desktop
    assert pc_control.close_app({"name": "steam"}) == "Steam isn't open."
    assert "couldn't see netflix open" in pc_control.close_app({"name": "netflix"})
    assert closed == []


def test_never_closes_klaus_or_the_desktop(desktop):
    closed, _, _ = desktop
    assert "shut down" in pc_control.close_app({"name": "klaus"})
    pc_control.close_app({"name": "explorer"})
    assert 4 not in closed and 8 not in closed


def test_still_open_after_asking(desktop, monkeypatch):
    closed, _, _ = desktop
    monkeypatch.setattr(pc_control, "_ask_to_close", lambda hwnd: closed.append(hwnd))   # it asks to save
    assert "still open" in pc_control.close_app({"name": "word"})


def test_open_finds_store_apps_and_near_names(monkeypatch):
    opened = []
    monkeypatch.setattr(pc_control, "IS_WINDOWS", True)
    monkeypatch.setattr(pc_control, "_start_menu_shortcuts",
                        lambda: {"microsoft word": r"C:\word.lnk", "discord": r"C:\discord.lnk"})
    monkeypatch.setattr(pc_control, "_start_apps",
                        lambda: {"spotify": r"shell:AppsFolder\SpotifyAB.Spotify!Spotify",
                                 "whatsapp": r"shell:AppsFolder\WhatsApp!App", "youtube music": "shell:AppsFolder\\ytm"})
    monkeypatch.setattr(pc_control.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(quick_actions, "open_website", lambda a: f"Opened {a['site']} in the browser.")
    assert pc_control.open_app({"name": "Spotify"}) == "Opened spotify."
    assert pc_control.open_app({"name": "the whatsapp app"}) == "Opened whatsapp."
    assert pc_control.open_app({"name": "word"}) == "Opened word."
    assert pc_control.open_app({"name": "discrod"}) == "Opened discrod."          # misheard
    assert opened == [r"shell:AppsFolder\SpotifyAB.Spotify!Spotify", r"shell:AppsFolder\WhatsApp!App",
                      r"C:\word.lnk", r"C:\discord.lnk"]
    assert pc_control.open_app({"name": "youtube"}) == "Opened youtube in the browser."   # a site, not YouTube Music
    assert "don't know an app called flurbo" in pc_control.open_app({"name": "flurbo"})


@pytest.mark.parametrize("said, name", [
    ("close spotify", "spotify"), ("quit discord", "discord"), ("exit out of chrome", "chrome"),
    ("close the youtube tab", "youtube"), ("close down word for me", "word"), ("kill steam", "steam"),
])
def test_close_by_voice(said, name):
    assert offline._command(offline._clean(said)) == ("close_app", {"name": name})


@pytest.mark.parametrize("said", ["close it", "shut down", "close the computer", "close my eyes", "close the blinds",
                                  "close the lights", "close everything"])
def test_not_a_close_app(said):
    found = offline._command(offline._clean(said))
    assert not found or found[0] != "close_app"


def test_sounds_alike_names(monkeypatch):
    names = ["bambu studio", "spotify", "discord", "microsoft word", "steam"]
    assert pc_control._find("bamboo studio", names) == "bambu studio"     # how speech-to-text spells it
    assert pc_control._find("bambu", names) == "bambu studio"
    assert pc_control._find("spot a fly", names) is None                  # not every sound-alike
    assert pc_control._find("stream", names) == "steam"


def test_knows_app(monkeypatch):
    monkeypatch.setattr(pc_control, "IS_WINDOWS", True)
    monkeypatch.setattr(pc_control, "_start_menu_shortcuts", lambda: {"bambu studio": r"C:\b.lnk"})
    monkeypatch.setattr(pc_control, "_start_apps", lambda: {"spotify": "shell:AppsFolder\\s"})
    assert pc_control.knows_app("Bamboo Studio") and pc_control.knows_app("the spotify app")
    assert pc_control.knows_app("youtube") and pc_control.knows_app("brave")
    assert not pc_control.knows_app("the door") and not pc_control.knows_app("")


@pytest.mark.parametrize("said, name", [
    ("pull up bambu studio", "bambu studio"), ("bring up spotify", "spotify"), ("fire up steam", "steam"),
    ("open up bamboo studio", "bamboo studio"),
])
def test_more_ways_to_say_open(said, name):
    assert offline._command(offline._clean(said)) == ("open_app", {"name": name})


def test_apps_renamed_without_their_version_number():
    names = ["autodesk fusion", "autodesk account", "microsoft word"]
    assert pc_control._find("fusion 360", names) == "autodesk fusion"
    assert pc_control._find("word 2016", names) == "microsoft word"
    assert pc_control._find("flurbo 9", names) is None


def test_pc_clock_not_the_time_constant():
    assert offline._command("what's the time constant of an rc circuit") is None
    assert offline._command("what's the time")[0] == "say"
