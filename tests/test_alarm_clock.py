"""The wake-up alarm on the room hub: set by voice and kept, rings until the catchphrase,
then the day's briefing; the button stops it."""
import ast
import importlib.util
import os
import sys
from datetime import datetime

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "hub"))
import alarm_clock as ac  # noqa: E402


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "alarm.json")


def test_alarm_clock_is_python_38():
    with open(os.path.join(ROOT, "hub", "alarm_clock.py")) as f:
        ast.parse(f.read(), feature_version=(3, 8))


@pytest.mark.parametrize("said, when, days", [
    ("Klaus, set my alarm for 7:30", (7, 30), None),
    ("wake me up at 6:45 am on weekdays", (6, 45), ac.WEEKDAYS),
    ("alarm at 8 on Monday and Friday", (8, 0), [0, 4]),
    ("move my alarm to seven thirty", (7, 30), None),
    ("set my alarm for half past six", (6, 30), None),
    ("set my alarm for quarter to 7", (6, 45), None),
    ("set an alarm for 7 pm", (19, 0), None),
    ("set my alarm for 6 every day", (6, 0), ac.EVERY_DAY),
    ("set my alarm for 7 05", (7, 5), None),
])
def test_set_commands(said, when, days):
    assert ac.command(said) == ("set", when, days)


@pytest.mark.parametrize("said, want", [
    ("turn off my alarm", ("off",)), ("alarm off", ("off",)), ("disable the alarm", ("off",)),
    ("no alarm on weekends", ("off_days", ac.WEEKENDS)), ("no alarm tomorrow", ("skip",)),
    ("turn my alarm back on", ("on",)), ("when is my alarm?", ("query",)), ("what's my alarm set to", ("query",)),
])
def test_other_commands(said, want):
    assert ac.command(said) == want


@pytest.mark.parametrize("said", ["wake me in 20 minutes", "set a timer for 5 minutes", "lights off",
                                  "what time is it", "remind me to call mom at 7"])
def test_not_alarm_commands(said):
    assert ac.command(said) is None


def test_settings_are_kept_until_changed(path):
    assert "7:30 AM on weekdays" in ac.handle("set my alarm for 7:30 on weekdays", path)
    assert ac.load(path)["on"] and ac.load(path)["time"] == "07:30"
    assert "6:45 AM on weekdays" in ac.handle("move my alarm to 6:45", path)        # days kept
    assert "6:45 AM on Monday and Wednesday" in ac.handle("alarm on monday and wednesday", path)   # time kept
    assert ac.handle("turn off my alarm", path).startswith("Alarm off")
    assert not ac.load(path)["on"]
    assert "It was 6:45 AM" in ac.handle("when is my alarm", path)
    assert ac.handle("turn my alarm back on", path) == "Alarm on, sir: 6:45 AM on Monday and Wednesday."


def test_taking_days_off(path):
    ac.handle("set my alarm for 7 every day", path)
    assert ac.handle("no alarm on weekends", path) == "Done, sir. Your alarm is now 7 AM on weekdays."


def test_due_once_on_the_right_days(path):
    ac.handle("set my alarm for 7:30 on weekdays", path)
    s = ac.load(path)
    monday = datetime(2026, 12, 7, 7, 30, 10)
    assert ac.due(s, monday)
    assert ac.due(s, datetime(2026, 12, 7, 7, 35))            # hub restarting at 7:30 still rings
    assert not ac.due(s, datetime(2026, 12, 7, 7, 29))
    assert not ac.due(s, datetime(2026, 12, 7, 7, 45))
    assert not ac.due(s, datetime(2026, 12, 5, 7, 30))        # Saturday
    ac.mark_rang(path, monday)
    assert not ac.due(ac.load(path), monday)                  # only once a day
    assert ac.due(ac.load(path), datetime(2026, 12, 8, 7, 30))


def test_skip_tomorrow(path, monkeypatch):
    ac.handle("set my alarm for 7", path)
    ac.handle("no alarm tomorrow", path)
    tomorrow = ac.load(path)["skip"][0]
    assert not ac.due(ac.load(path), datetime.fromisoformat(tomorrow + "T07:00:00"))


# His own ways of saying it (Dec 2026). Monday 7 December 2026, 9 PM.
MON = datetime(2026, 12, 7, 21, 0)


def test_tomorrow_only(path):
    ac.handle("set my alarm for 7 on weekdays", path, MON)
    assert ac.handle("set my alarm for 6 tomorrow", path, MON) == "Alarm set for 6 AM tomorrow, sir. Just that once."
    s = ac.load(path)
    assert ac.due(s, datetime(2026, 12, 8, 6, 0)) and not ac.due(s, datetime(2026, 12, 8, 7, 0))
    assert ac.due(s, datetime(2026, 12, 9, 7, 0))          # Wednesday: back to normal


def test_tomorrow_with_the_regular_alarm_off(path):
    assert "6:30 AM tomorrow" in ac.handle("set my alarm for tomorrow at 6:30", path, MON)
    s = ac.load(path)
    assert not s["on"] and ac.due(s, datetime(2026, 12, 8, 6, 30)) and not ac.due(s, datetime(2026, 12, 9, 6, 30))
    assert "one at 6:30 AM tomorrow" in ac.handle("when is my alarm", path, MON)


def test_this_week(path):
    said = ac.handle("set my alarm for 8 this week", path, MON)
    assert said == "Alarm set for 8 AM each day for the rest of this week, sir. Just those days."
    s = ac.load(path)
    assert all(ac.due(s, datetime(2026, 12, d, 8, 0)) for d in range(8, 14))   # Tuesday to Sunday
    assert not ac.due(s, datetime(2026, 12, 14, 8, 0))                         # next Monday


def test_weekdays_and_weekend_at_different_times(path):
    ac.handle("set my alarm for 7 on the weekdays", path, MON)
    said = ac.handle("set my alarm for 10 on the weekend", path, MON)
    assert said == "Alarm set for 7 AM on weekdays and 10 AM on weekends, sir. I'll keep it until you change it."
    s = ac.load(path)
    assert ac.due(s, datetime(2026, 12, 8, 7, 0)) and ac.due(s, datetime(2026, 12, 12, 10, 0))
    assert not ac.due(s, datetime(2026, 12, 12, 7, 0))
    assert "7 AM on weekdays and 10 AM on weekends" in ac.handle("when is my alarm", path, MON)


def test_this_weekend_once(path):
    ac.handle("set my alarm for 7 every day", path, MON)
    assert "9 AM this weekend" in ac.handle("set my alarm for 9 this weekend", path, MON)
    s = ac.load(path)
    assert ac.due(s, datetime(2026, 12, 12, 9, 0)) and ac.due(s, datetime(2026, 12, 19, 7, 0))


@pytest.mark.parametrize("said", ["cancel my alarm for Friday", "cancel my alarm on friday", "no alarm friday"])
def test_cancel_one_day(path, said):
    ac.handle("set my alarm for 7 on weekdays", path, MON)
    assert ac.handle(said, path, MON) == "No alarm on Friday, sir. It's back after that."
    s = ac.load(path)
    assert not ac.due(s, datetime(2026, 12, 11, 7, 0)) and ac.due(s, datetime(2026, 12, 18, 7, 0))
    assert ac.due(s, datetime(2026, 12, 10, 7, 0))


def test_cancel_the_rest_of_the_week_and_the_weekend(path):
    ac.handle("set my alarm for 7 every day", path, MON)
    assert ac.handle("cancel my alarm for this week", path, MON).startswith("No alarm for the rest of this week")
    s = ac.load(path)
    assert not ac.due(s, datetime(2026, 12, 10, 7, 0)) and ac.due(s, datetime(2026, 12, 14, 7, 0))
    ac.handle("set my alarm for 7 every day", path, datetime(2026, 12, 14, 21, 0))
    assert "this weekend" in ac.handle("cancel my alarm for the weekend", path, datetime(2026, 12, 14, 21, 0))
    s = ac.load(path)
    assert not ac.due(s, datetime(2026, 12, 19, 7, 0)) and ac.due(s, datetime(2026, 12, 26, 7, 0))


def test_no_alarm_on_fridays_is_for_good(path):
    ac.handle("set my alarm for 7 on weekdays", path, MON)
    assert ac.handle("no alarm on fridays", path, MON) == \
        "Done, sir. Your alarm is now 7 AM on Monday, Tuesday, Wednesday and Thursday."


@pytest.mark.parametrize("heard", ["Real eyes, realize, real lies.", "realize realize real lies",
                                   "Real eyes realise really is", "Real eyes, realize, real lies, Klaus",
                                   "OK. Real eyes realize real lies."])
def test_catchphrase_heard(heard):
    assert ac.is_catchphrase(heard)


@pytest.mark.parametrize("heard", ["", "real lies", "okay okay I'm up", "stop the alarm", "turn off the alarm",
                                   "five more minutes", "really"])
def test_not_the_catchphrase(heard):
    assert not ac.is_catchphrase(heard)


def test_offline_briefing_from_the_calendar():
    now = datetime(2026, 12, 7, 7, 30)
    events = [{"start": datetime(2026, 12, 7, 9, 30), "title": "Thermodynamics", "all_day": False},
              {"start": datetime(2026, 12, 7, 13, 0), "title": "Digital Systems", "all_day": False},
              {"start": datetime(2026, 12, 8, 0, 0), "title": "Problem set 4 due", "all_day": True}]
    said = ac.offline_briefing(events, now)
    assert "Thermodynamics at 9:30 AM" in said and "Digital Systems at 1 PM" in said
    assert "Problem set 4 due Tuesday" in said
    assert "couldn't reach" in ac.offline_briefing(None, now)


# ---------- on the hub ----------

def _nano():
    spec = importlib.util.spec_from_file_location("nano_hub", os.path.join(ROOT, "hub", "nano_hub.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeVoice:
    def __init__(self):
        self.said, self.chimes = [], 0

    def say(self, text):
        self.said.append(text)

    def chime(self):
        self.chimes += 1


class FakeMic:
    def drain(self, s):
        pass


def _hub(nano, monkeypatch, heard, press_button_after=None):
    hub = nano.Hub.__new__(nano.Hub)
    hub.voice, hub.mic, hub.noise = FakeVoice(), FakeMic(), 300.0
    import threading
    hub.alarm_stop, hub.alarm_due = threading.Event(), threading.Event()
    hub.brain = type("B", (), {"keys": staticmethod(lambda: {})})()
    heard = list(heard)
    monkeypatch.setattr(nano, "record", lambda *a, **k: np.zeros(10, dtype=np.int16) if heard else None)

    def transcribe(samples, keys):
        said = heard.pop(0)
        if press_button_after is not None and len(heard) <= press_button_after:
            hub.alarm_stop.set()
        return said
    monkeypatch.setattr(nano, "transcribe", transcribe)
    monkeypatch.setattr(nano.music, "stop_music", lambda: None)
    monkeypatch.setattr(nano.alarm_clock, "LISTEN_SECONDS", 0.5)
    monkeypatch.setattr(nano.alarm_clock, "MAX_MINUTES", 0.02)
    hub.wake_briefing = lambda: "Sunny, high of 3. Thermodynamics at 9:30; problem set 4 is due Friday."
    return hub


def test_rings_until_the_catchphrase_then_briefs(monkeypatch):
    nano = _nano()
    hub = _hub(nano, monkeypatch, ["what", "five more minutes", "Real eyes, realize, real lies"])
    hub.ring()
    assert hub.voice.said[0] == "Rise and shine, sir."
    assert hub.voice.said[-2:] == ["Good morning, sir.",
                                   "Sunny, high of 3. Thermodynamics at 9:30; problem set 4 is due Friday."]
    assert hub.voice.chimes >= 1


def test_button_stops_it_without_the_briefing(monkeypatch):
    nano = _nano()
    hub = _hub(nano, monkeypatch, ["mmm", "go away"], press_button_after=1)
    hub.ring()
    assert hub.voice.said[-1] == "Alarm off, sir."
    assert "Good morning, sir." not in hub.voice.said


def test_hub_sets_the_alarm_by_voice(monkeypatch, tmp_path):
    nano = _nano()
    monkeypatch.setattr(nano, "ALARM_FILE", str(tmp_path / "alarm.json"))
    assert nano.fixed_command("Klaus, set my alarm for 7:15 on weekdays").startswith("Alarm set for 7:15 AM on weekdays")
    assert ac.load(str(tmp_path / "alarm.json"))["time"] == "07:15"
    assert nano.fixed_command("wake me in 10 minutes") == "Timer set for 10 minutes, sir."   # still a timer


def test_briefing_asks_for_weather_classes_and_due(monkeypatch):
    nano = _nano()
    asked = {}
    hub = nano.Hub.__new__(nano.Hub)
    hub.brain = type("B", (), {"keys": staticmethod(lambda: {})})()
    monkeypatch.setattr(nano, "week_events", lambda keys, now=None, days=8: [])
    hub._brief = lambda ask, fallback: asked.update(ask=ask, fallback=fallback) or "ok"
    assert hub.wake_briefing() == "ok"
    ask = asked["ask"].lower()
    assert "weather" in ask and "classes" in ask and "due" in ask
    # the free brain adds the weather and calendar only when those words are in the question
    assert nano.CAL_WORDS.search(ask) and "weather" in ask
    assert asked["fallback"] == "Nothing on your calendar today."


def test_speaker_on_the_headphone_jack_with_a_usb_mic(monkeypatch, tmp_path):
    nano = _nano()
    cards = (" 0 [Headphones     ]: bcm2835_headpho - bcm2835 Headphones\n"
             "                      bcm2835 Headphones\n"
             " 2 [Device         ]: USB-Audio - USB PnP Audio Device\n"
             "                      USB PnP Audio Device at usb-0000:01:00.0-1.3, full speed\n")
    pcms = {"0": ["pcm0p"], "2": ["pcm0c"]}
    real_open = open

    def fake_open(p, *a, **k):
        if p == "/proc/asound/cards":
            import io
            return io.StringIO(cards)
        return real_open(p, *a, **k)
    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr(nano.os, "listdir", lambda p: pcms[p.replace("/proc/asound/card", "")])
    assert nano.find_card("capture") == "Device"
    assert nano.find_card("playback") == "Headphones"
    monkeypatch.setattr(nano, "pulse_devices", lambda: None)
    monkeypatch.delenv("HUB_MIC", raising=False)
    monkeypatch.delenv("HUB_SPEAKER", raising=False)
    assert nano.devices() == ("plughw:CARD=Device", "plughw:CARD=Headphones")
