"""Volume by voice: the Pi's speaker or the PC's, and never setting itself off again."""
import json
import time
import urllib.error
import urllib.request

import numpy as np
import pytest

import config
import room_hub
import skills
import volume
from brain import offline
from skills import pc_control
from tests.test_room_hub import _nano, _talking_hub


@pytest.mark.parametrize("said, want", [
    ("Turn down the volume.", {"action": "down"}),
    ("volume down 20", {"action": "down", "amount": 20}),
    ("turn the Pi down", {"action": "down", "device": "pi"}),
    ("turn down the pi's volume", {"action": "down", "device": "pi"}),
    ("turn the pis volume down by 20%", {"action": "down", "amount": 20, "device": "pi"}),
    ("turn the volume down on the raspberry pi", {"action": "down", "device": "pi"}),
    ("Turn the volume on the PC up.", {"action": "up", "device": "pc"}),
    ("turn my computer's volume up", {"action": "up", "device": "pc"}),
    ("turn the P.C. down", {"action": "down", "device": "pc"}),
    ("PC volume down", {"action": "down", "device": "pc"}),
    ("set the PC volume to 30%", {"action": "set", "level": 30, "device": "pc"}),
    ("set the volume on the pi to 45", {"action": "set", "level": 45, "device": "pi"}),
    ("turn the pi down to 30", {"action": "set", "level": 30, "device": "pi"}),
    ("mute the pi", {"action": "mute", "device": "pi"}),
    ("unmute the pc", {"action": "unmute", "device": "pc"}),
    ("louder", {"action": "up"}),
    ("turn up the speaker", {"action": "up"}),
    ("turn the room speaker down", {"action": "down", "device": "pi"}),
    ("volume 25", {"action": "set", "level": 25}),
    ("turn the volume all the way up", {"action": "set", "level": 100}),
    ("max volume on the pc", {"action": "set", "level": 100, "device": "pc"}),
])
def test_what_he_asked(said, want):
    assert volume.parse(said) == want


@pytest.mark.parametrize("said", ["turn on the pc", "turn the lights down", "mute my mic", "mute the microphone", "what's the weather", "set an alarm on the pi",
                                  "what is the volume of a sphere", "turn it down to 20 degrees", "shut down the pc",
                                  "open the pi app", "set the pc to sleep", "hello"])
def test_not_volume(said):
    assert volume.parse(said) is None


def _fake_pactl(nano, monkeypatch, tmp_path, start=100):
    state = {"level": start, "muted": False}

    def run(args):
        if args[1] == "get-sink-volume":
            return "Volume: front-left: 1 / {}% / 0 dB".format(state["level"])
        if args[1] == "set-sink-volume":
            state["level"] = int(args[3].rstrip("%"))
        if args[1] == "set-sink-mute":
            state["muted"] = args[3] == "1"
        return ""
    monkeypatch.setattr(nano.pi_volume, "_run", run)
    monkeypatch.setattr(nano.pi_volume, "FILE", str(tmp_path / "volume.json"))
    return state


def _hub(nano, up=True):
    hub = nano.Hub.__new__(nano.Hub)
    asked = []
    hub.pc = type("P", (), {"up": lambda self: up, "ask": lambda self, t: asked.append(t) or "PC done."})()
    hub.brain = type("B", (), {"keys": lambda self: {}})()
    return hub, asked


def test_pi_speaker_or_pc_from_the_pi_mic(monkeypatch, tmp_path):
    nano = _nano()
    state = _fake_pactl(nano, monkeypatch, tmp_path)
    hub, asked = _hub(nano)
    assert hub._answer("turn down the volume") == "Pi at 90%, sir."      # neither named: the one he's talking to
    assert hub._answer("turn the pi down by 20") == "Pi at 70%, sir."
    assert asked == [] and state["level"] == 70
    assert hub._answer("turn the PC down") == "PC done."
    assert hub._answer("turn up the PC") == "PC done."                   # not "your PC is already on"
    assert hub._answer("turn the music down") == "PC done."              # nothing playing on the Pi
    assert asked == ["turn the PC down", "turn up the PC", "turn the music down"] and state["level"] == 70
    hub, asked = _hub(nano, up=False)
    assert hub._answer("turn the PC down") == "Your PC is off, sir." and asked == []


def test_music_on_the_pi_keeps_its_own_volume(monkeypatch, tmp_path):
    nano = _nano()
    state = _fake_pactl(nano, monkeypatch, tmp_path)
    monkeypatch.setattr(nano.music, "playing", lambda: True)
    monkeypatch.setattr(nano.music, "_ipc", lambda *a: True)
    monkeypatch.setattr(nano.music, "_volume", 70)
    hub, asked = _hub(nano)
    assert hub._answer("turn it down") == "Music at 55%, sir." and state["level"] == 100
    assert hub._answer("turn the pc volume down") == "PC done."
    assert hub._answer("turn the pi down") == "Pi at 90%, sir."


def test_pi_level_is_kept_and_never_silent_after_a_restart(monkeypatch, tmp_path):
    nano = _nano()
    state = _fake_pactl(nano, monkeypatch, tmp_path)
    v = nano.pi_volume
    assert v.at_start() == 100
    v.run({"action": "set", "level": 40})
    assert v.at_start() == 40
    for _ in range(9):
        v.run({"action": "down"})
    assert state["level"] == v.LOWEST
    v.run({"action": "mute"})
    assert state["muted"]
    v.run({"action": "up"})
    assert not state["muted"] and state["level"] == 20
    v.run({"action": "set", "level": 0})
    assert state["level"] == 0 and v.at_start() == v.LOWEST
    v.run({"action": "set", "level": 30})
    v.run({"action": "mute"})
    v.loud_for_alarm()
    assert state == {"level": 100, "muted": False}      # the alarm still wakes him
    v.after_alarm()
    assert state["level"] == 30


def test_amixer_on_the_pis_jack(monkeypatch, tmp_path):
    """No PulseAudio: the real level of the jack is read, not assumed to be 100%."""
    nano = _nano()
    ran, state = [], {"level": 60}

    def run(a):
        ran.append(a)
        if a[0] != "amixer" or "PCM" not in a:
            return None
        if a[-1].endswith("%"):
            state["level"] = int(a[-1][:-1])
        return "  Mono: Playback -1234 [{}%] [-12.34dB] [on]".format(state["level"])
    monkeypatch.setattr(nano.pi_volume, "FILE", str(tmp_path / "volume.json"))
    monkeypatch.setattr(nano.pi_volume, "card", "Headphones")
    monkeypatch.setattr(nano.pi_volume, "_run", run)
    assert nano.pi_volume.run({"action": "down"}) == "Pi at 50%, sir."
    assert ["amixer", "-c", "Headphones", "-M", "sset", "PCM", "50%"] in ran
    nano.pi_volume.loud_for_alarm()
    assert state["level"] == 100
    nano.pi_volume.after_alarm()
    assert state["level"] == 50


def test_turn_it_down_after_the_lights_is_the_lights(monkeypatch, tmp_path):
    nano = _nano()
    state = _fake_pactl(nano, monkeypatch, tmp_path)
    monkeypatch.setattr(nano, "light_follow_up", lambda t: ("dim", None))
    hub, _ = _hub(nano)
    hub.light_at = time.time()
    assert hub._volume("turn it down") is None and state["level"] == 100
    assert hub._volume("turn the volume down") == "Pi at 90%, sir."
    hub.light_at = 0
    assert hub._volume("turn it down") == "Pi at 80%, sir."


def test_no_reply_is_itself_a_volume_command(monkeypatch, tmp_path):
    """The bug: the mic heard "Volume down 10%" from the speaker and did it over and over."""
    nano = _nano()
    _fake_pactl(nano, monkeypatch, tmp_path)
    monkeypatch.setattr(pc_control, "IS_WINDOWS", True)
    monkeypatch.setattr(pc_control, "_press", lambda *a: None)
    monkeypatch.setattr(nano.music, "_ipc", lambda *a: True)
    replies = [nano.music.set_volume(55)]
    for action in ("up", "down", "set", "mute", "unmute"):
        a = {"action": action, "level": 30}
        replies += [nano.pi_volume.run(a), pc_control.set_volume(a)]
    for reply in replies:
        words = reply.split()
        for cut in range(len(words)):     # the mic often hears only the end
            assert volume.parse(" ".join(words[cut:])) is None, reply


def test_his_own_voice_waiting_in_the_mic_is_thrown_away():
    """2 s of sound piled up while he spoke is skipped, not just the first 0.8 s."""
    nano = _nano()
    mic = nano.Mic.__new__(nano.Mic)
    waiting, live = [1] * 40, []

    def read():
        if waiting:
            waiting.pop()
        else:
            time.sleep(0.05)
            live.append(1)
        return np.zeros(nano.CHUNK, dtype=np.int16)
    mic.read = read
    mic.drain(0.8)
    assert waiting == [] and len(live) >= 10


def test_exact_reply_heard_back_is_ignored_but_asking_again_works(monkeypatch):
    nano = _nano()
    assert not nano.addressed("Pi at 90 sir", "Pi at 90%, sir.")
    hub, said = _talking_hub(nano, monkeypatch, ["volume down", "volume down", "thanks"],
                             ["Pi at 90%, sir.", "Pi at 80%, sir."])
    hub.converse()
    assert said[:2] == ["Pi at 90%, sir.", "Pi at 80%, sir."]


def test_pc_can_turn_the_pi_down(monkeypatch, tmp_path):
    nano = _nano()
    monkeypatch.setattr(config, "MEMORY_DIR", str(tmp_path))
    assert skills.run("set_volume", {"action": "down", "device": "pi"}) == "I couldn't reach the Pi, sir."
    got = []
    srv = nano.phone_api.start({"PHONE_TOKEN": "tok"}, str(tmp_path / "t"), lambda t: "ok", lambda *a: None, port=0,
                               pc_alive=lambda tok, ip: tok == "pair",
                               volume=lambda a: got.append(a) or "Pi at 80%, sir.")
    monkeypatch.setattr(room_hub, "HUB_PHONE_PORT", srv.server_address[1])
    room_hub._save({"id": "h", "token": "pair", "hub": "127.0.0.1"})
    try:
        name, args = offline._command("turn the pi down by 20")
        assert skills.run(name, args) == "Pi at 80%, sir."
        assert got == [{"action": "down", "amount": 20}]
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(
                "http://127.0.0.1:{}/volume".format(srv.server_address[1]), data=json.dumps({}).encode(),
                headers={"X-Hub-Token": "x"}), timeout=5)
        assert e.value.code == 401 and len(got) == 1
    finally:
        srv.shutdown()
