"""The room hub: the PC side (room_hub.py) and the Nano side (hub/nano_hub.py)."""
import ast
import importlib.util
import json
import os
import threading
import urllib.request
from datetime import datetime

import pytest

import config
import room_hub

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REAL_REQUEST = __import__("requests").Session.request   # before the test setup blocks the network


def _nano():
    spec = importlib.util.spec_from_file_location("nano_hub", os.path.join(ROOT, "hub", "nano_hub.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_nano_hub_is_python_38():
    """The Nano runs Ubuntu 18.04: the hub must parse as Python 3.8."""
    with open(os.path.join(ROOT, "hub", "nano_hub.py")) as f:
        ast.parse(f.read(), feature_version=(3, 8))


def test_first_hub_pairs_and_others_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    monkeypatch.setattr(config, "GROQ_API_KEY", "gsk_x", raising=False)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-ant-paid", raising=False)
    got = room_hub.pair("nano-1", "ziad-desktop")
    assert got["token"] and got["keys"]["GROQ_API_KEY"] == "gsk_x"
    assert "ANTHROPIC_API_KEY" not in got["keys"]  # never the paid key
    assert room_hub.pair("nano-1")["token"] == got["token"]
    assert room_hub.pair("someone-else") == {}
    assert room_hub.token_ok(got["token"]) and not room_hub.token_ok("guess")


def test_only_home_addresses():
    assert room_hub.is_home_address("192.168.1.20") and room_hub.is_home_address("10.0.0.5")
    assert not room_hub.is_home_address("8.8.8.8")


def test_ask_over_http(tmp_path, monkeypatch):
    import http.server
    from brain import llm
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    monkeypatch.setattr(llm, "think_stream", lambda text, note="", exclude_tools=(), **k: iter(["Heard:", text]))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), room_hub._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:{}".format(server.server_address[1])

    def post(path, body, token=""):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={"X-Hub-Token": token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None
    try:
        assert post("/ask", {"text": "hi"})[0] == 401
        status, paired = post("/pair", {"id": "nano", "name": "n"})
        assert status == 200
        assert post("/ask", {"text": "lights"}, paired["token"]) == (200, {"reply": "Heard: lights"})
    finally:
        server.shutdown()


def test_fixed_commands_without_a_brain():
    nano = _nano()
    now = datetime(2026, 11, 30, 9, 5)
    assert nano.fixed_command("Hey Jarvis, what time is it?", now=now) == "It's 9:05 AM, sir."
    assert "Monday" in nano.fixed_command("what's the date", now=now)
    assert nano.fixed_command("set a timer for five minutes", now=now) == "Timer set for 5 minutes, sir."
    assert nano.duration("timer for 1 hour and 30 seconds") == 3630
    assert nano.fixed_command("cancel the timer") == "Timer cancelled, sir."
    assert nano.fixed_command("tell me a joke") is None


def test_hub_asks_pc_first_then_free_brains_then_offline(monkeypatch):
    nano = _nano()
    hub = nano.Hub.__new__(nano.Hub)
    hub.voice = type("V", (), {"say": lambda self, t: None})()

    class PC:
        on = True

        def up(self):
            return self.on

        def ask(self, text):
            return "From the PC."

    class Brain:
        def think(self, text):
            return "From the cloud."

        def keys(self):
            return {}
    hub.pc, hub.brain = PC(), Brain()
    monkeypatch.setattr(nano, "online", lambda: True)
    assert hub.answer("open my notes") == "From the PC."
    hub.pc.on = False
    assert hub.answer("tell me a joke") == "From the cloud."
    monkeypatch.setattr(nano, "online", lambda: False)
    assert hub.answer("tell me a joke") == nano.OFFLINE
    assert hub.answer("what time is it").startswith("It's")


def test_free_brain_never_uses_claude():
    nano = _nano()
    assert all("anthropic" not in url for _, url, _ in nano.FREE)


def test_fish_settings_come_from_pc_config():
    key, voice, model = _nano().fish_settings()
    assert key == config.FISH_API_KEY and voice == config.FISH_VOICE_ID and model == config.FISH_MODEL


def test_find_card(tmp_path, monkeypatch):
    nano = _nano()
    cards = (" 0 [tegrahda       ]: tegra-hda - tegra-hda\n"
             " 2 [Speakerphone   ]: USB-Audio - EMEET OfficeCore M0 Plus\n")
    real_open = open
    monkeypatch.setattr("builtins.open", lambda p, *a, **k: __import__("io").StringIO(cards)
                        if p == "/proc/asound/cards" else real_open(p, *a, **k))
    assert nano.find_card() == "Speakerphone"


def test_keys_file_on_the_hub(tmp_path):
    f = tmp_path / "keys.env"
    f.write_text("# my keys\nGROQ_API_KEY=gsk_abc\n")
    assert _nano().env_keys(str(f)) == {"GROQ_API_KEY": "gsk_abc"}


def test_uses_pulseaudio_when_it_holds_the_emeet(monkeypatch):
    nano = _nano()
    out = {"sinks": "0\talsa_output.platform-hda\tmodule\n1\talsa_output.usb-EMEET_M0-00.analog-stereo\tmodule\n",
           "sources": "1\talsa_output.usb-EMEET_M0-00.analog-stereo.monitor\tm\n2\talsa_input.usb-EMEET_M0-00.mono\tm\n"}

    calls = []

    class R:
        def __init__(self, cmd, **k):
            calls.append(cmd[1:])
            self.stdout = out.get(cmd[-1], "").encode()
    monkeypatch.setattr(nano.subprocess, "run", R)
    monkeypatch.delenv("HUB_MIC", raising=False)
    monkeypatch.delenv("HUB_SPEAKER", raising=False)
    assert nano.devices() == ("pulse", "pulse")
    # a muted / 0% speakerphone left by the desktop is turned back on
    assert ["set-sink-mute", "alsa_output.usb-EMEET_M0-00.analog-stereo", "0"] in calls
    assert ["set-source-volume", "alsa_input.usb-EMEET_M0-00.mono", "100%"] in calls
    assert os.environ["PULSE_SINK"] == "alsa_output.usb-EMEET_M0-00.analog-stereo"
    assert os.environ["PULSE_SOURCE"] == "alsa_input.usb-EMEET_M0-00.mono"
    monkeypatch.delenv("PULSE_SINK")
    monkeypatch.delenv("PULSE_SOURCE")


def test_hub_gets_calendar_gmail_and_govee_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CALENDAR_ICS_URLS", ["webcal://a/1", "https://b/2"], raising=False)
    monkeypatch.setattr(config, "GMAIL_ADDRESS", "me@gmail.com", raising=False)
    monkeypatch.setattr(config, "GMAIL_APP_PASSWORD", "abcd efgh", raising=False)
    keys = room_hub.pair("nano-x")["keys"]
    assert keys["CALENDAR_ICS_URLS"] == "webcal://a/1 https://b/2"
    assert keys["GMAIL_ADDRESS"] == "me@gmail.com" and "ANTHROPIC_API_KEY" not in keys


def test_hub_reads_his_calendar_when_asked(monkeypatch):
    pytest.importorskip("recurring_ical_events")
    nano = _nano()
    ics = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Thermo exam\r\n"
           b"DTSTART:20261202T140000\r\nDTEND:20261202T160000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")

    class R:
        content = ics

        def raise_for_status(self):
            pass
    seen = []
    monkeypatch.setattr(nano.requests, "get", lambda url, **k: seen.append(url) or R())
    keys = {"CALENDAR_ICS_URLS": "webcal://cal/x"}
    note = nano.calendar_note("what's on my calendar this week", keys, now=datetime(2026, 12, 1, 9))
    assert "Thermo exam" in note and seen == ["https://cal/x"]
    assert nano.calendar_note("tell me a joke", keys) == ""


def test_no_email_lookup_without_asking_or_a_password():
    nano = _nano()
    assert nano.email_note("tell me a joke", {"GMAIL_ADDRESS": "a", "GMAIL_APP_PASSWORD": "b"}) == ""
    assert nano.email_note("any new email?", {}) == ""


def test_hub_wakes_on_his_names():
    nano = _nano()
    for said in ("Klaus.", "Hey Klaus!", "Klaus?", "hey jarvis", "Hey Klaus."):
        assert nano.is_name(said), said
    for said in ("You too.", "What's the weather like?", "Klaus what time is it", "Nour?"):
        assert not nano.is_name(said), said


def test_name_spotter_finds_a_word_said_alone():
    import numpy as np
    nano = _nano()
    sp = nano.NameSpotter()
    loud, quiet = np.full(1280, 3000, np.int16), np.zeros(1280, np.int16)
    got = [sp.feed(c, s) for c, s in [(quiet, False)] * 6 + [(loud, True)] * 8 + [(quiet, False)] * 6]
    words = [w for w in got if w is not None]
    assert len(words) == 1 and len(words[0]) >= 8 * 1280
    sp = nano.NameSpotter()  # a long sentence (over 8 s) isn't a name
    got = [sp.feed(c, s) for c, s in [(quiet, False)] * 6 + [(loud, True)] * 110 + [(quiet, False)] * 6]
    assert all(w is None for w in got)


def test_keys_file_saved_on_windows(tmp_path):
    f = tmp_path / "keys.env"
    f.write_bytes(b"\xef\xbb\xbfGROQ_API_KEY=gsk_1\r\nGOVEE_API_KEY=\"g2\"\r\n")
    assert _nano().env_keys(str(f)) == {"GROQ_API_KEY": "gsk_1", "GOVEE_API_KEY": "g2"}


def test_hub_falls_back_to_the_calendar_links_in_config():
    assert _nano().config_calendar_urls() == list(config.CALENDAR_ICS_URLS)


def test_more_ways_his_name_is_heard():
    nano = _nano()
    for said in ("Klaws", "Klous?", "Klauss", "Claus."):
        assert nano.is_name(said), said


def test_prayer_times_are_gone():
    nano = _nano()
    assert not hasattr(nano, "prayer_times")
    assert nano.fixed_command("what time is it", now=datetime(2026, 11, 30, 20, 49)) == "It's 8:49 PM, sir."


def test_can_you_turn_my_lights_off():
    import govee
    assert govee.parse("Can you turn my lights off?") == ("off", None)


def test_ignores_noise_and_its_own_voice():
    nano = _nano()
    assert not nano.addressed("Thank you.")
    assert not nano.addressed("you")
    assert not nano.addressed("Light off, sir. Anything else?", "Light off, sir. Anything else I can do?")
    assert nano.addressed("Turn the lights red")


def _talking_hub(nano, monkeypatch, heard, replies):
    hub = nano.Hub.__new__(nano.Hub)
    said = []
    hub.voice = type("V", (), {"say": lambda self, t: said.append(t), "reply": lambda self: None})()
    hub.mic = type("M", (), {"drain": lambda self, s: None})()
    hub.noise, hub.brain = 300.0, type("B", (), {"keys": lambda self: {"GROQ_API_KEY": "k"}})()
    monkeypatch.setattr(nano, "record", lambda *a, **k: object() if heard else None)
    monkeypatch.setattr(nano, "transcribe", lambda s, k: heard.pop(0))
    replies = iter(replies)
    hub.answer = lambda text: next(replies)
    return hub, said


def test_keeps_talking_after_an_answer(monkeypatch):
    nano = _nano()
    heard = ["what time is it", "and the date", "thanks"]
    hub, said = _talking_hub(nano, monkeypatch, heard, ["It's 9 PM, sir.", "The 2nd, sir."])
    hub.converse()
    assert said == ["It's 9 PM, sir.", "The 2nd, sir.", "Very good, sir."] and heard == []


def test_skips_chatter_to_someone_else(monkeypatch):
    nano = _nano()
    monkeypatch.setattr(nano, "_judge", lambda text, last, keys: "dinner" not in text)
    heard = ["what time is it", "mom what's for dinner tonight", "set a timer for ten minutes"]
    hub, said = _talking_hub(nano, monkeypatch, heard, ["It's 9 PM, sir.", "Timer set, sir."])
    hub.converse()
    assert said == ["It's 9 PM, sir.", "Timer set, sir."]


def test_talking_to_me_rules():
    nano = _nano()
    no = lambda *a: False
    assert nano.talking_to_me("Klaus, lights off", "Done, sir.", ask=no)
    assert nano.talking_to_me("yes please", "Shall I play some music?", ask=no)
    assert nano.talking_to_me("and tomorrow?", "It's sunny, sir.", ask=no)
    assert not nano.talking_to_me("you", "Done, sir.", ask=lambda *a: True)
    assert not nano.talking_to_me("I'll be down in a minute", "Done, sir.", ask=no)
    assert nano.talking_to_me("turn it up", "Done, sir.", ask=lambda *a: None)  # no key: short = for him


def test_name_at_the_start_of_a_sentence():
    nano = _nano()
    assert nano.name_then_request("Klaus, turn the lights off.") == "turn the lights off"
    assert nano.name_then_request("Klaus, Klaus won't move.") == "won't move"
    assert nano.name_then_request("I'm Klaus.") == ""
    assert nano.name_then_request("Klaus") == ""
    assert nano.name_then_request("Klaus, lights off") == "lights off"
    assert nano.name_then_request("there are lumber vessels") is None
    assert nano.name_then_request("Corey right") is None


def test_lights_to_max_and_min():
    import govee
    for said in ("Turn my lights to max", "set the lights to maximum", "lights to full brightness",
                 "turn my lights all the way up"):
        assert govee.parse(said) == ("brightness", 100), said
    assert govee.parse("turn the lights to minimum") == ("brightness", 1)


def _music(monkeypatch, tmp_path):
    import importlib
    import subprocess
    import sys
    sys.path.insert(0, os.path.join(ROOT, "hub"))
    m = importlib.import_module("room_music")
    calls = []
    monkeypatch.setattr(m, "SOCK", str(tmp_path / "mpv.sock"))
    monkeypatch.setattr(m.subprocess, "run", lambda args, **k: calls.append(args)
                        or subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr(m, "_proc", None)
    return m, calls


def test_room_music_is_python_38():
    with open(os.path.join(ROOT, "hub", "room_music.py")) as f:
        ast.parse(f.read(), feature_version=(3, 8))


def test_shut_off_music_closes_chromium(monkeypatch, tmp_path):
    m, calls = _music(monkeypatch, tmp_path)
    for said in ("shut off music", "Klaus, stop the music.", "turn off the music please"):
        calls.clear()
        assert m.handle(said)
        assert ["pkill", "-f", "chromium"] in calls


def test_music_commands(monkeypatch, tmp_path):
    m, calls = _music(monkeypatch, tmp_path)
    played = []
    monkeypatch.setattr(m, "play", lambda q: played.append(q) or "Playing")
    monkeypatch.setattr(m, "play_playlist", lambda q, shuffle=False: played.append(("list", q, shuffle)) or "Playing")
    assert m.handle("play Bohemian Rhapsody by Queen") == "Playing"
    assert m.handle("can you play some music") == "Playing"
    assert played == ["bohemian rhapsody by queen", ("list", "top hits", False)]
    # Not music: left for the rest of Klaus.
    for said in ("turn off the lights", "what time is it", "stop", "turn it up", "what is the weather"):
        assert m.handle(said) is None
    monkeypatch.setattr(m, "playing", lambda: True)
    monkeypatch.setattr(m, "_title", "Song A")
    assert m.handle("pause the music") == "Paused, sir."
    assert m.handle("louder").startswith("Volume")
    assert m.handle("what song is this") == "This is Song A, sir."
    assert m.handle("what is the weather") is None
    assert m.handle("stop") and ["pkill", "-f", "chromium"] in calls


def test_hub_routines(monkeypatch):
    nano = _nano()
    lights, songs = [], []
    monkeypatch.setattr(nano.govee, "control", lambda a, v=None, k=None, t=None: lights.append((a, v)))
    monkeypatch.setattr(nano.music, "play", lambda q: songs.append(q))
    monkeypatch.setattr(nano.music, "stop_music", lambda: None)
    monkeypatch.setattr(nano, "online", lambda: False)
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc = type("P", (), {"up": lambda self: False})()
    hub.brain = type("B", (), {"keys": lambda self: {}})()
    assert hub.answer("set the mood") == "Setting the mood, sir."
    assert ("colour", "red") in lights and ("brightness", 15) in lights and songs
    lights.clear()
    assert hub.answer("I'm going to sleep now").startswith("Good night")
    assert lights == [("off", None)] and songs[-1] == nano.SLEEP_VIDEO
    assert hub.answer("Good morning") == "Good morning, sir."
    for said, name in (("focus mode", "focus"), ("I'm home", "home"), ("what time is it", None),
                       ("turn off the lights", None)):
        assert nano.which_macro(said) == name
    assert nano.request_then_name("Good morning, Klaus.") == "good morning"
    assert nano.request_then_name("hey Klaus") is None


def test_pc_status_is_cached(monkeypatch):
    """A request never waits for the PC check: the answer comes from the last check."""
    nano = _nano()
    pc = nano.PC.__new__(nano.PC)
    calls = []
    monkeypatch.setattr(pc, "_up", lambda: calls.append(1) or False)
    assert pc.up() is False and pc.up() is False and pc.up() is False
    assert len(calls) == 1


def test_hub_answers_telegram_only_from_allowed_ids(monkeypatch):
    import importlib
    import sys
    sys.path.insert(0, os.path.join(ROOT, "hub"))
    tg = importlib.import_module("hub_telegram")
    sent = []
    monkeypatch.setattr(tg, "call", lambda token, method, http_timeout=15, **p: sent.append((method, p)))
    keys = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_ALLOWED_IDS": "42, 7"}
    msg = {"message": {"chat": {"id": 42}, "from": {"id": 42}, "text": "set the mood"}}
    assert tg.handle(msg, keys, lambda t: "Setting the mood, sir.", lambda *a: None) == "Setting the mood, sir."
    assert ("sendMessage", {"chat_id": 42, "text": "Setting the mood, sir."}) in sent
    stranger = {"message": {"chat": {"id": 9}, "from": {"id": 9}, "text": "lights off"}}
    assert tg.handle(stranger, keys, lambda t: "x", lambda *a: None) is None


def test_hub_gets_the_telegram_bot_when_pairing():
    assert "TELEGRAM_BOT_TOKEN" in room_hub.FREE_KEYS and "TELEGRAM_ALLOWED_IDS" in room_hub.FREE_KEYS
    assert "ANTHROPIC_API_KEY" not in room_hub.FREE_KEYS


def test_several_commands_at_once(monkeypatch):
    nano = _nano()
    done = []
    monkeypatch.setattr(nano.govee, "control", lambda a, v=None, k=None, t=None: done.append((a, v)) or "ok")
    monkeypatch.setattr(nano, "online", lambda: True)
    hub = nano.Hub.__new__(nano.Hub)
    hub.voice = type("V", (), {"say": lambda self, t: None})()
    hub.pc = type("P", (), {"up": lambda self: False})()
    asked = []
    hub.brain = type("B", (), {"keys": lambda self: {}, "think": lambda self, t: asked.append(t) or "Joke."})()
    hub.answer("turn the lights on and set to 50%")
    assert done == [("on", None), ("brightness", 50)] and not asked
    done.clear()
    assert hub.answer("turn off the lights and tell me a joke") == "ok Joke."
    assert asked == ["tell me a joke"]
    asked.clear()
    hub.answer("what's the difference between salt and pepper")
    assert asked == ["what's the difference between salt and pepper"]  # nothing local: asked as said


def test_misheard_names():
    nano = _nano()
    for heard in ("Klaws", "Kla us.", "Hey Klaas", "Klouse"):
        assert nano.is_name(heard), heard
    for heard in ("Hikari", "Hokari"):   # the old name: not his any more
        assert not nano.is_name(heard), heard
    for heard in ():
        assert nano.is_name(heard), heard
    for heard in ("Harry", "Sorry", "okay", "car", "turn off the lights"):
        assert not nano.is_name(heard), heard
    assert nano.name_then_request("Hey Klaws, turn the lights off") == "turn the lights off"


def test_oled_picture_bytes():
    pytest.importorskip("PIL")
    import importlib
    import sys
    sys.path.insert(0, os.path.join(ROOT, "hub"))
    oled = importlib.import_module("oled")
    from PIL import Image
    img = Image.new("1", (128, 64))
    img.putpixel((0, 0), 1)
    img.putpixel((5, 9), 1)
    rows = oled.pages(img)
    assert rows.shape == (8, 128) and rows[0][0] == 1 and rows[1][5] == 2


def test_mic_restarts_the_hub_when_it_stays_dead(monkeypatch):
    """At boot the card may not be ready: after a few failures the hub exits so systemd starts it fresh."""
    nano = _nano()
    mic = nano.Mic.__new__(nano.Mic)
    mic.device = "plughw:CARD=Gone"
    mic.proc = type("P", (), {"stdout": type("S", (), {"read": lambda self, n: b""})(), "kill": lambda self: None})()
    monkeypatch.setattr(mic, "open", lambda: None)
    monkeypatch.setattr(nano.time, "sleep", lambda s: None)
    exits = []
    monkeypatch.setattr(nano.os, "_exit", lambda code: exits.append(code))
    for _ in range(3):
        mic.read()
    assert exits == [3]


def test_hub_plays_whole_playlists(monkeypatch, tmp_path):
    m, calls = _music(monkeypatch, tmp_path)
    started = []
    monkeypatch.setattr(m.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(m, "ytdlp", lambda: "/usr/bin/yt-dlp")
    monkeypatch.setattr(m, "SAVED", str(tmp_path / "playlists.json"))
    (tmp_path / "playlists.json").write_text('{"Gym": "https://www.youtube.com/playlist?list=PLgym"}')
    ids = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
    monkeypatch.setattr(m, "_flat", lambda url, limit: [{"id": i} for i in ids] if "PLgym" in url else [])
    monkeypatch.setattr(m, "find", lambda q: (q, "Song " + q[-1]))
    monkeypatch.setattr(m, "_start", lambda url, title: started.append(title) or setattr(m, "_title", title))
    monkeypatch.setattr(m.threading, "Thread", lambda **k: type("T", (), {"start": lambda self: None})())
    assert m.handle("Klaus, play my gym playlist") == "Playing the gym playlist, sir. 3 songs, starting with Song a."
    monkeypatch.setattr(m, "playing", lambda: True)
    assert m.handle("skip this song") == "Here's Song b, sir."
    assert m.handle("next") == "Here's Song c, sir."
    assert m.handle("previous song") == "Here's Song b, sir."
    assert "gym playlist" in m.handle("what's playing")
    m.handle("next")
    assert m.handle("skip") == "That was the end of the playlist, sir."
    assert m.handle("skip") is None or "no playlist" in m.handle("skip").lower()
    assert m.handle("shuffle my gym playlist").startswith("Shuffling the gym playlist")
    m.stop_music()
    assert m._queue == []


def test_hub_knows_his_youtube_playlists(monkeypatch, tmp_path):
    m, calls = _music(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "SAVED", str(tmp_path / "none.json"))
    assert m.find_playlist("my nightcore playlist")[0].endswith("PL2AZyrVShtHad6u8iW59F5CVLt2KggJdd")
    assert m.find_playlist("nasheeds")[0].endswith("PL2AZyrVShtHbMlsDixEDaumejWgYePhmM")


def test_short_command_before_his_name_is_caught():
    """ "Good morning, Klaus" (about 1.5-3 s) is heard as one phrase, then run as the request."""
    nano = _nano()
    import numpy as np
    spot = nano.NameSpotter()
    chunk = np.zeros(nano.CHUNK, dtype=np.int16)
    got = None
    for speaking in [False] * 6 + [True] * 35 + [False] * 6:  # 2.8 s of speech between pauses
        got = spot.feed(chunk, speaking) if got is None else got
    assert got is not None
    assert nano.request_then_name("Good morning, Klaus.") == "good morning"
    assert nano.WAKE_REPLIES == ("Sir?", "Yes, sir?")


def test_hub_still_talks_when_fish_audio_fails(monkeypatch):
    """Fish out of credits (402): he speaks with the local voice and stops asking Fish for a while."""
    nano = _nano()

    class R:
        ok, status_code, text = False, 402, "Insufficient balance"
        headers = {"content-type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    posts, ran = [], []
    monkeypatch.setattr(nano.requests, "post", lambda *a, **k: posts.append(1) or R())
    monkeypatch.setattr(nano.subprocess, "run", lambda args, **k: ran.append(args[0])
                        or type("C", (), {"stdout": b"wav"})())
    v = nano.Voice.__new__(nano.Voice)
    v.device, v.key, v.voice, v.model, v.fish_failed_at = "pulse", "k", "v", "s1", 0
    v.say("Sir?")
    v.say("Done, sir.")
    assert posts == [1]                      # Fish asked once, then left alone
    assert ran == ["espeak-ng", "aplay", "espeak-ng", "aplay"]


def test_waits_for_his_answer_after_a_suggestion(monkeypatch):
    nano = _nano()
    monkeypatch.setattr(nano, "_judge", lambda *a: False)  # would ignore him without the rule
    heard = ["set an alarm for 9", "set it for 7", "thanks"]
    hub, said = _talking_hub(nano, monkeypatch, heard,
                             ["You have a lecture at 8, sir; I'd suggest 7 instead.", "Alarm set for 7, sir."])
    hub.converse()
    assert said[1] == "Alarm set for 7, sir."
    assert nano.invites_answer("Shall I dim them instead") and not nano.invites_answer("Done, sir.")
    assert not nano.addressed("you have a lecture at 8 sir", "You have a lecture at 8, sir; I'd suggest 7.")


def test_hub_adds_icloud_event(monkeypatch):
    nano = _nano()
    monkeypatch.setattr(nano, "_icloud", lambda keys: (None, None, [("https://c/rem/", "Reminders"),
                                                                    ("https://c/home/", "Home"),
                                                                    ("https://c/school/", "School")]))
    put = {}

    class R:
        def raise_for_status(self):
            pass
    monkeypatch.setattr(nano.requests, "put", lambda url, data, **k: put.update(url=url, ics=data.decode()) or R())
    keys = {"ICLOUD_USERNAME": "z@icloud.com", "ICLOUD_APP_PASSWORD": "x", "ICLOUD_CALENDAR": "school"}
    assert nano.icloud_add(keys, datetime(2026, 12, 4, 17, 30), 90, "Study: Calc, quiz") == "School"
    assert put["url"].startswith("https://c/school/") and "DTEND:20261204T190000" in put["ics"]
    assert "SUMMARY:Study: Calc\\, quiz" in put["ics"]
    with pytest.raises(LookupError):
        nano.icloud_add({}, datetime(2026, 12, 4), 60, "x")


def test_hub_gets_the_voice_key_from_the_pc(monkeypatch):
    assert "FISH_API_KEY" in room_hub.FREE_KEYS
    nano = _nano()
    monkeypatch.delenv("FISH_API_KEY", raising=False)
    monkeypatch.setattr(nano, "fish_settings", lambda: (None, "voice-id", "s2.1-pro-free"))
    shared = {}
    voice = nano.Voice("default", lambda: shared)
    assert voice.key is None                      # not paired yet: espeak
    shared["FISH_API_KEY"] = "from-the-pc"
    assert voice.key == "from-the-pc"             # paired: his real voice


def test_speech_level_fits_a_quiet_mic():
    nano = _nano()
    assert nano.learn_floor(2000) == nano.FLOOR_MAX   # loud speakerphone: the old bar
    assert nano.learn_floor(300) == 90                # cheap mic: a lower bar
    assert nano.learn_floor(50) == nano.FLOOR_MIN     # never so low that hiss counts


def test_hey_jarvis_fits_the_level_and_saves_it(monkeypatch):
    nano = _nano()
    saved = []
    monkeypatch.setattr(nano, "save_state", saved.append)
    monkeypatch.delenv("HUB_SPEECH_LEVEL", raising=False)
    hub = nano.Hub.__new__(nano.Hub)
    hub.state, hub.noise = {}, 20.0
    hub.fit_floor(300)
    assert nano.SPEECH_FLOOR == 90 and hub.state["speech_floor"] == 90 and saved


@pytest.mark.parametrize("heard, command", [
    ("Hey Klaus.", ""), ("Hi Klaus!", ""), ("Klaus?", ""), ("Hey, Claus.", ""), ("Hey Clause", ""),
    ("hi claws", ""), ("Hey Klaas", ""),
    ("Klaus, what's the weather?", "what's the weather"), ("Hi Klaus, turn off the lights.", "turn off the lights"),
    ("Hey Klaws, lights on", "lights on"), ("Clause, lights off", "lights off"),
    ("Hey Klaus what time is it", "what time is it"),
    ("Hey, close.", ""), ("Hi close", ""), ("Hey close, what time is it?", "what time is it"),
])
def test_klaus_with_or_without_a_command(heard, command):
    assert _nano().name_then_request(heard) == command


@pytest.mark.parametrize("heard", ["close the blinds", "class starts at nine", "hey there", "close", "close it"])
def test_not_his_name(heard):
    nano = _nano()
    assert nano.name_then_request(heard) is None and not nano.is_name(heard)


def test_a_long_command_after_his_name_is_heard():
    nano = _nano()
    import numpy as np
    spot, loud, quiet = nano.NameSpotter(), np.ones(1280, dtype=np.int16), np.zeros(1280, dtype=np.int16)
    for _ in range(6):
        spot.feed(quiet, False)
    for _ in range(75):   # 6 s of talking
        assert spot.feed(loud, True) is None
    got = [spot.feed(quiet, False) for _ in range(6)]
    assert any(g is not None for g in got)


def test_hub_speaks_with_the_pcs_offline_voice(tmp_path, monkeypatch):
    nano = _nano()
    monkeypatch.setattr(config, "OFFLINE_VOICE", "alan")                # a Piper voice isn't made on the Pi
    assert nano.local_voice() is None
    monkeypatch.setattr(config, "OFFLINE_VOICE", "daniel")
    voice, _, effect = nano.local_voice()
    assert voice == config.OFFLINE_VOICES[config.OFFLINE_VOICE]       # "daniel" -> bm_daniel
    assert nano.split_sentences("Yes, sir. It's 12 degrees! Coat? ") == ["Yes, sir.", "It's 12 degrees!", "Coat?"]
    monkeypatch.setattr(nano, "KOKORO_DIR", str(tmp_path))             # not installed: espeak, no crash
    v = nano.Voice("default", lambda: {})
    assert v.kokoro() is None and v._say_kokoro("Hello.") is False


def test_pc_makes_the_hubs_voice(tmp_path, monkeypatch):
    """The Pi 4 takes seconds a sentence; while the PC is on it makes the voice instead."""
    import http.server
    import numpy as np
    from audio import tts
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")        # a proxy in the environment must not catch it
    import requests
    monkeypatch.setattr(requests.Session, "request", _REAL_REQUEST)   # only this local server: let it through
    session = requests.Session()
    monkeypatch.setattr(requests, "post", session.post)
    monkeypatch.setattr(tts, "_synth_local", lambda text: (np.arange(4, dtype=np.int16), 24000))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), room_hub._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    nano = _nano()
    try:
        state = {"id": "pi"}
        pc = nano.PC(state)
        pc.addr, pc.port = "127.0.0.1", server.server_address[1]
        assert pc.speak("Hello.") is None                       # not paired / not known to be on
        monkeypatch.setattr(nano, "save_state", lambda s: None)
        assert pc.paired()
        pc.is_up = True
        assert pc.speak("Hello.") == (np.arange(4, dtype=np.int16).tobytes(), 24000)
        played = []
        v = nano.Voice("default", lambda: {}, pc)
        v.key = None
        monkeypatch.setattr(v, "_play", lambda pcm, rate: played.append(rate))
        monkeypatch.setattr(v, "_say_kokoro", lambda t: played.append("pi") or True)
        v.say("Hello.")
        pc.is_up = False                                        # PC off: the Pi makes it
        v.say("Hello.")
        assert played == [24000, "pi"]
    finally:
        server.shutdown()


def test_wake_on_lan_packet_and_learning_the_mac(tmp_path):
    nano = _nano()
    packet = nano.magic_packet("AA-BB-CC-DD-EE-01")
    assert packet[:6] == b"\xff" * 6 and packet[6:] == bytes.fromhex("aabbccddee01") * 16 and len(packet) == 102
    with pytest.raises(ValueError):
        nano.magic_packet("nonsense")
    arp = tmp_path / "arp"
    arp.write_text("IP address       HW type     Flags       HW address            Mask     Device\n"
                   "10.0.0.1         0x1         0x2         11:22:33:44:55:66     *        wlan0\n"
                   "10.0.0.119       0x1         0x2         AA:BB:CC:DD:EE:01     *        wlan0\n")
    assert nano.arp_mac("10.0.0.119", str(arp)) == "aa:bb:cc:dd:ee:01"
    assert nano.arp_mac("10.0.0.50", str(arp)) is None


@pytest.mark.parametrize("said", ["turn on my PC", "turn my computer on", "wake up the PC", "boot up my desktop",
                                  "Klaus, switch on the computer"])
def test_turn_on_my_pc(said):
    assert _nano().WAKE_PC_ASK.search(said)


def test_not_turn_on_my_pc():
    assert not _nano().WAKE_PC_ASK.search("turn on the lights")


def test_pc_off_so_the_hub_wakes_it_then_asks_it(monkeypatch):
    nano = _nano()
    sent, said = [], []
    monkeypatch.setattr(nano, "send_wake", lambda mac, addr=None: sent.append(mac))
    monkeypatch.setattr(nano.time, "sleep", lambda s: None)
    monkeypatch.setattr(nano, "save_state", lambda s: None)
    pc = nano.PC({"pc_mac": "aa:bb:cc:dd:ee:01"})
    checks = iter([False, False, True])
    monkeypatch.setattr(pc, "check", lambda: next(checks))
    monkeypatch.setattr(pc, "up", lambda: False)
    monkeypatch.setattr(pc, "ask", lambda text: "From the PC: " + text)
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc, hub.via_pc = pc, False
    hub.voice = type("V", (), {"say": lambda self, t: said.append(t)})()
    assert hub._remote("explain transistors") == "From the PC: explain transistors"
    assert sent == ["aa:bb:cc:dd:ee:01"] and said == ["Waking your PC, sir. One moment."] and hub.via_pc


def test_pc_doesnt_wake_so_the_free_brain_answers(monkeypatch):
    nano = _nano()
    monkeypatch.setattr(nano, "send_wake", lambda mac, addr=None: None)
    monkeypatch.setattr(nano.time, "sleep", lambda s: None)
    monkeypatch.setattr(nano, "online", lambda: True)
    pc = nano.PC({"pc_mac": "aa:bb:cc:dd:ee:01"})
    monkeypatch.setattr(pc, "check", lambda: False)
    monkeypatch.setattr(pc, "up", lambda: False)
    monkeypatch.setattr(pc, "wake", lambda said=None, **k: False)
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc, hub.via_pc = pc, False
    hub.voice = type("V", (), {"say": lambda self, t: None})()
    hub.brain = type("B", (), {"think": lambda self, t: "Free brain answer."})()
    assert hub._remote("explain transistors") == "Free brain answer."


def test_wake_replies_come_from_the_pc_when_its_on(tmp_path, monkeypatch):
    nano = _nano()
    monkeypatch.setattr(nano, "HUB_DIR", str(tmp_path))
    pc = type("PC", (), {"is_up": True, "speak": lambda self, t: (b"\x01\x00" * 10, 24000)})()
    v = nano.Voice("default", lambda: {}, pc)
    v.key = None
    monkeypatch.setattr(v, "kokoro", lambda: (None, "bm_daniel", 1.0, None))
    monkeypatch.setattr(v, "kokoro_pcm", lambda t: pytest.fail("the Pi made it while the PC was on"))
    v.prepare_replies()
    assert v.replies and all(r == (b"\x01\x00" * 10, 24000) for r in v.replies.values())


def test_pc_hears_for_the_hub(tmp_path, monkeypatch):
    """The Pi's tiny Whisper garbles him; while the PC is on, its Whisper hears the hub's audio."""
    import http.server
    import numpy as np
    import requests
    from audio import stt
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setattr(requests.Session, "request", _REAL_REQUEST)
    monkeypatch.setattr(requests, "post", requests.Session().post)
    seen = []
    monkeypatch.setattr(stt, "transcribe", lambda audio, hints=True: seen.append((len(audio), hints))
                        or "set my alarm for 7:30")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), room_hub._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    nano = _nano()
    monkeypatch.setattr(nano, "save_state", lambda s: None)
    try:
        pc = nano.PC({"id": "pi"})
        pc.addr, pc.port = "127.0.0.1", server.server_address[1]
        audio = np.zeros(16000, dtype=np.int16)
        assert pc.hear(audio) is None                          # not on/paired yet: Groq or the Pi's own
        assert pc.paired()
        pc.is_up = True
        assert pc.hear(audio) == "set my alarm for 7:30"
        assert pc.hear(audio, short=True) == "set my alarm for 7:30"
        assert seen == [(16000, True), (16000, False)]         # a name check is heard without the hints
        monkeypatch.setattr(nano, "PC_HEAR", pc.hear)
        assert nano.transcribe(audio, {}) == "set my alarm for 7:30"
    finally:
        server.shutdown()


def test_hub_falls_back_when_the_pc_cant_hear(monkeypatch):
    nano = _nano()
    monkeypatch.setattr(nano, "PC_HEAR", lambda samples, short: None)
    monkeypatch.setattr(nano, "_local_whisper", type("W", (), {
        "transcribe": lambda self, a, **k: ([type("S", (), {"text": " from the Pi"})()], None)})())
    import numpy as np
    assert nano.transcribe(np.zeros(10, dtype=np.int16), {}) == "from the Pi"


@pytest.mark.parametrize("said, clock", [
    ("what time is it", True), ("what's the time?", True), ("tell me the time", True),
    ("what's the time constant if the resistor is 1k and the capacitor is 1nF", False),
    ("what's the time complexity of quicksort", False),
])
def test_the_clock_not_the_time_constant(said, clock):
    from datetime import datetime
    reply = _nano().fixed_command(said, now=datetime(2026, 12, 5, 15, 4))
    assert (reply == "It's 3:04 PM, sir.") == clock


def test_the_date_says_the_5th():
    from datetime import datetime
    nano = _nano()
    assert nano.fixed_command("what's the date", now=datetime(2026, 12, 5)) == "It's Saturday the 5th of December, sir."
    assert nano.fixed_command("what day is my exam", now=datetime(2026, 12, 5)) is None
    assert [nano.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23)] == \
        ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd"]


def _hub_for_waking(nano, monkeypatch, up=False, mac="aa:bb:cc:dd:ee:01"):
    monkeypatch.setattr(nano, "env_keys", lambda: {})
    monkeypatch.delenv("HUB_WAKE_ON_NAME", raising=False)
    woke = []
    pc = type("PC", (), {"up": lambda self: up, "mac": lambda self: mac,
                         "wake": lambda self, **k: woke.append(1) or True})()
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc = pc
    return hub, woke


def test_calling_klaus_starts_waking_the_pc(monkeypatch):
    nano = _nano()
    hub, woke = _hub_for_waking(nano, monkeypatch)
    hub.wake_early()
    hub.waking.join(2)
    assert woke == [1]


def test_no_early_wake_when_on_unknown_or_turned_off(monkeypatch):
    nano = _nano()
    for up, mac in ((True, "aa:bb:cc:dd:ee:01"), (False, None)):
        hub, woke = _hub_for_waking(nano, monkeypatch, up, mac)
        hub.wake_early()
        assert getattr(hub, "waking", None) is None and woke == []
    hub, woke = _hub_for_waking(nano, monkeypatch)
    monkeypatch.setenv("HUB_WAKE_ON_NAME", "0")
    hub.wake_early()
    assert getattr(hub, "waking", None) is None


def test_request_waits_for_the_pc_already_waking(monkeypatch):
    nano = _nano()
    said, state = [], {"up": False}
    gate = threading.Event()
    pc = type("PC", (), {"up": lambda self: state["up"], "mac": lambda self: "aa",
                         "wake": lambda self, **k: pytest.fail("woken twice"),
                         "ask": lambda self, t: "From the PC: " + t})()
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc, hub.via_pc = pc, False
    hub.voice = type("V", (), {"say": lambda self, t: said.append(t)})()

    def booting():
        gate.wait(2)
        state["up"] = True
    hub.waking = threading.Thread(target=booting, daemon=True)
    hub.waking.start()
    gate.set()
    assert hub._remote("explain transistors") == "From the PC: explain transistors"
    assert said == ["Your PC is waking up, sir. One moment."]


def test_pc_off_and_no_free_key_says_so(monkeypatch):
    nano = _nano()
    monkeypatch.setattr(nano, "online", lambda: True)
    pc = type("PC", (), {"up": lambda self: False, "mac": lambda self: None})()
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc, hub.via_pc = pc, False
    hub.brain = type("B", (), {"keys": lambda self: {}, "think": lambda self, t: None})()
    assert "no free brain key" in hub._remote("explain transistors")


@pytest.mark.parametrize("said,found", [("turn off", ("off", None)), ("Turn blue.", ("colour", "blue")),
                                        ("make it red", ("colour", "red")), ("dim it to 20", ("brightness", 20)),
                                        ("turn off the music", None), ("what time is it", None)])
def test_light_follow_ups(said, found):
    assert _nano().light_follow_up(said) == found


def test_turn_blue_just_after_a_light_command(monkeypatch):
    nano = _nano()
    ran = []
    monkeypatch.setattr(nano.govee, "run", lambda found, key=None: ran.append(found) or "Lights done, sir.")
    monkeypatch.setattr(nano.music, "handle", lambda t: None)
    monkeypatch.setattr(nano, "fixed_command", lambda *a, **k: None)
    hub = nano.Hub.__new__(nano.Hub)
    hub.brain = type("B", (), {"keys": lambda self: {}})()
    hub.voice = type("V", (), {"say": lambda self, t: None})()
    hub.macro = lambda t: None
    assert hub._local("turn blue") == (None, False)          # nothing about lights before: not the lights
    assert hub._local("turn the lights on")[1]
    assert hub._local("turn blue") == ("Lights done, sir.", True)
    assert ran == [("on", None), ("colour", "blue")]


def test_empty_pc_transcription_retries_local(monkeypatch):
    import numpy as np
    nano = _nano()
    monkeypatch.setattr(nano, "PC_HEAR", lambda samples, short: "")
    whisper = type("W", (), {"transcribe": lambda self, *a, **k:
                             ([type("S", (), {"text": "Hey Klaus"})()], None)})()
    monkeypatch.setattr(nano, "_local_whisper", whisper)
    assert nano.transcribe(np.ones(1024, dtype=np.int16), {"GROQ_API_KEY": "unused"}, short=True) == "Hey Klaus"


def test_ordinary_request_bounds_wake_wait(monkeypatch):
    from unittest.mock import Mock
    nano = _nano()
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc = Mock()
    hub.pc.up.return_value = False
    hub.waking = Mock()
    hub.waking.is_alive.return_value = True
    hub.voice = Mock()
    hub.brain = Mock()
    monkeypatch.setattr(nano, "online", lambda: True)
    hub.brain.think.return_value = "From the Pi."
    assert hub._remote("question") == "From the Pi."
    hub.waking.join.assert_called_once_with(nano.REPLY_WAKE_WAIT)
    assert nano.REPLY_WAKE_WAIT < nano.WAKE_WAIT
    hub.pc.wake.assert_not_called()


def test_no_free_brain_waits_for_the_whole_wake(monkeypatch):
    """With no cloud key on the Pi the PC is the only brain: an 8 s wait would just fail the question."""
    from unittest.mock import Mock
    nano = _nano()
    hub = nano.Hub.__new__(nano.Hub)
    hub.pc = Mock()
    hub.pc.up.side_effect = [False, True]
    hub.pc.ask.return_value = "From the PC."
    hub.waking = Mock()
    hub.waking.is_alive.return_value = True
    hub.voice = Mock()
    hub.brain = Mock()
    hub.brain.keys.return_value = {}
    monkeypatch.setattr(nano, "online", lambda: True)
    assert hub._remote("question") == "From the PC."
    hub.waking.join.assert_called_once_with(nano.WAKE_WAIT)

    hub.waking = None                      # not woken yet: the wake itself gets the full wait too
    hub.pc.up.side_effect = None
    hub.pc.up.return_value = False
    hub.pc.wake.return_value = True
    assert hub._remote("question") == "From the PC."
    assert hub.pc.wake.call_args.kwargs["wait"] == nano.WAKE_WAIT


@pytest.mark.parametrize("said,want", [
    ("turn down the volume", ("down", None)),
    ("Klaus, turn it up", None),                       # no volume word: could be anything
    ("louder", ("up", None)),
    ("turn up the speaker", ("up", None)),
    ("set the volume to 40", ("set", 40)),
    ("volume 25", ("set", 25)),
    ("max volume", ("set", 100)),
    ("mute", ("mute", None)),
    ("unmute", ("unmute", None)),
    ("turn down the pc volume", None),                 # the PC's: passed on to the PC
    ("turn the computer volume up", None),
    ("mute the microphone", None),
    ("what's the weather", None),
])
def test_room_speaker_volume_requests(said, want):
    assert _nano().speaker_volume_request(said) == want


def test_room_speaker_volume_on_the_pis_jack(monkeypatch):
    nano = _nano()
    calls = []

    def run(cmd):
        calls.append(cmd)
        if cmd[-1] == "scontrols":
            return "Simple mixer control 'PCM',0\n"
        return "  Mono: Playback -1234 [60%] [-12.34dB] [on]\n"
    monkeypatch.setattr(nano, "_run", run)
    assert nano.change_speaker_volume("plughw:CARD=Headphones", "down") == "Speaker volume 60%, sir."
    assert calls[-1] == ["amixer", "-c", "Headphones", "-M", "sset", "PCM", "10%-", "unmute"]
    nano.change_speaker_volume("plughw:CARD=Headphones", "set", 40)
    assert calls[-1][-2:] == ["40%", "unmute"]


def test_hub_turns_its_own_speaker_down_not_the_pc(monkeypatch):
    from unittest.mock import Mock
    nano = _nano()
    hub = nano.Hub.__new__(nano.Hub)
    hub.voice = Mock(device="plughw:CARD=Headphones")
    hub.brain = Mock()
    monkeypatch.setattr(nano, "change_speaker_volume", lambda device, action, level=None: (device, action, level))
    monkeypatch.setattr(nano.music, "handle", lambda text: None)
    monkeypatch.setattr(hub, "macro", lambda text: None, raising=False)
    assert hub._local("turn down the volume") == (("plughw:CARD=Headphones", "down", None), False)
    reply, _ = hub._local("turn down the pc volume")
    assert reply is None or "Speaker" not in str(reply)   # not the room speaker: goes on to the PC
