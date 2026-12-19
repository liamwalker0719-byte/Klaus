"""Govee light: plain commands parse with no model, and LAN beats the cloud."""
import pytest
import importlib.util
import json
import os

import govee
from brain import offline

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BULB = {"name": "Ceiling 1", "sku": "H6008", "device": "AA:BB:CC:DD:EE:FF:00:01", "ip": "192.168.1.50"}
STRIP = {"name": "Desk strip", "sku": "H6142", "device": "AA:BB:CC:DD:EE:FF:00:02", "ip": None}


def _lights(monkeypatch, *lights):
    monkeypatch.setattr(govee, "devices", lambda key=None, refresh=False: list(lights))
    monkeypatch.setattr(govee, "_lights", {"list": list(lights), "at": 0.0})
    monkeypatch.setattr(govee, "_last", {"at": 0.0, "target": None})


def test_parse_on_off():
    for said, want in [("turn off the light", "off"), ("lights on", "on"), ("close the light", "off"),
                       ("open the light", "on"), ("Jarvis, turn the lights off please", "off"),
                       ("switch on my bedroom light", "on")]:
        assert govee.parse(said) == (want, None), said


def test_parse_brightness_and_colour():
    assert govee.parse("dim the light to 30%") == ("brightness", 30)
    assert govee.parse("set the light brightness to 80") == ("brightness", 80)
    assert govee.parse("make the light blue") == ("colour", "blue")
    assert govee.parse("light to warm white") == ("colour", "warm white")


def test_not_light_commands():
    for said in ("turn off the pc", "what's the weather", "open spotify", "turn on the desk lamp",
                 "why is the light flickering"):
        assert govee.parse(said) is None, said


def test_offline_router_skips_the_model():
    assert offline._command(offline._clean("close the light")) == ("light", {"action": "off"})
    assert offline._command(offline._clean("open the light")) == ("light", {"action": "on"})


def test_lan_first(monkeypatch):
    _lights(monkeypatch, BULB)
    sent = []
    monkeypatch.setattr(govee, "lan_send", lambda cmd, data, ip=None: sent.append((cmd, data, ip)) or True)
    monkeypatch.setattr(govee, "cloud_send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("cloud")))
    assert govee.control("off", key="k") == "Light off, sir."
    assert sent == [("turn", {"value": 0}, "192.168.1.50")]


def test_cloud_fallback(monkeypatch):
    _lights(monkeypatch, dict(BULB, ip=None))
    calls = []
    monkeypatch.setattr(govee, "cloud_send", lambda key, *a, dev=None: calls.append((a, dev)) or True)
    monkeypatch.setattr(govee, "legacy_send", lambda key, *a, dev=None: False)   # a light the older API doesn't know
    assert govee.control("colour", "red", key="k") == "Light set to red, sir."
    dev = {"sku": "H6008", "device": BULB["device"]}
    assert calls == [(("on_off", "powerSwitch", 1), dev),
                     (("color_setting", "colorRgb", 0xFF0000), dev), (("on_off", "powerSwitch", 1), dev)]


def test_colour_through_the_older_api(monkeypatch):
    """His H6142: the newer API says "success" to a colour and the strip ignores it; the older one works."""
    _lights(monkeypatch, dict(STRIP, ip=None))
    new, old = [], []
    monkeypatch.setattr(govee, "cloud_send", lambda key, *a, dev=None: new.append(a) or True)
    monkeypatch.setattr(govee, "legacy_send", lambda key, *a, dev=None: old.append(a) or True)
    assert govee.control("colour", "purple", key="k").endswith("set to purple, sir.")
    assert old == [("color", {"r": 140, "g": 0, "b": 255})] and new == [("on_off", "powerSwitch", 1)]
    old.clear(), new.clear()
    assert govee.control("colour", "warm white", key="k").endswith("set to warm white, sir.")
    assert old == [("colorTem", 2700)]
    old.clear(), new.clear()
    govee.control("off", key="k")
    assert old == [] and new == [("on_off", "powerSwitch", 0)]    # power still goes the newer way


def test_no_light_found(monkeypatch):
    _lights(monkeypatch)
    assert "LAN Control" in govee.control("on", key="")


def test_names_pick_lights(monkeypatch):
    monkeypatch.setenv("GOVEE_NAMES", "ceiling=H6008, desk=desk strip")
    lights = [BULB, STRIP]
    assert govee.pick(lights) == lights
    assert govee.pick(lights, "all") == lights
    assert govee.pick(lights, "the strips") == [STRIP]
    assert govee.pick(lights, "leds") == [STRIP]
    assert govee.pick(lights, "bulbs") == [BULB]
    assert govee.pick(lights, "ceiling lights") == [BULB]
    assert govee.pick(lights, "desk") == [STRIP]
    assert govee.pick(lights, "ceiling 1") == [BULB]      # its name in the Govee app
    assert govee.pick(lights, "kitchen") == []


def test_parse_names_the_lights(monkeypatch):
    _lights(monkeypatch, BULB, STRIP)
    assert govee.parse("strips purple") == ("colour", "purple", "strip")
    assert govee.parse("Klaus, turn the ceiling off please") == ("off", None, "ceiling")
    assert govee.parse("dim the led strip to 30%") == ("brightness", 30, "led strip")
    assert govee.parse("all lights warm white") == ("colour", "warm white")
    assert govee.parse("turn them back on") == ("on", None)
    govee.parse("bulbs off")
    assert govee.parse("turn them back on") == ("on", None, "bulb")   # same lights as last time


def test_mixed_lan_and_cloud(monkeypatch):
    _lights(monkeypatch, BULB, STRIP)
    lan, cloud = [], []
    monkeypatch.setattr(govee, "lan_send", lambda cmd, data, ip=None: lan.append(ip) or True)
    monkeypatch.setattr(govee, "cloud_send", lambda key, *a, dev=None: cloud.append(dev["device"]) or True)
    assert govee.control("off", key="k") == "Lights off, sir."
    assert lan == ["192.168.1.50"] and cloud == [STRIP["device"]]
    lan.clear(), cloud.clear()
    assert govee.control("off", key="k", target="strips") == "Strips off, sir."
    assert lan == [] and cloud == [STRIP["device"]]
    assert govee.control("on", key="k", target="kitchen") == "I don't have a light called kitchen, sir."


def test_some_lights_not_answering(monkeypatch):
    _lights(monkeypatch, BULB, STRIP)
    monkeypatch.setattr(govee, "lan_send", lambda cmd, data, ip=None: True)
    monkeypatch.setattr(govee, "cloud_send", lambda key, *a, dev=None: False)
    assert govee.control("on", key="k") == "Lights on, sir. 1 of them didn't answer."


def test_scan_all_collects_every_light(monkeypatch):
    replies = [(json.dumps({"msg": {"cmd": "scan", "data": {"ip": ip, "device": d, "sku": "H6008"}}}).encode(),
                (ip, 4001)) for ip, d in (("192.168.1.50", "A1"), ("192.168.1.51", "A2"))]

    class Sock:
        def setsockopt(self, *a):
            pass

        def bind(self, addr):
            pass

        def settimeout(self, t):
            pass

        def sendto(self, data, addr):
            pass

        def recvfrom(self, n):
            if replies:
                return replies.pop(0)
            raise OSError("timed out")

        def close(self):
            pass

    monkeypatch.setattr(govee, "_udp", Sock)
    monkeypatch.setattr(govee, "local_ip", lambda: None)
    found = govee.scan_all(0.5)
    assert [f["ip"] for f in found] == ["192.168.1.50", "192.168.1.51"]


def test_devices_merges_lan_and_cloud(monkeypatch):
    monkeypatch.delenv("GOVEE_IP", raising=False)
    monkeypatch.setattr(govee, "_lights", {"list": [], "at": 0.0})
    monkeypatch.setattr(govee, "scan_all", lambda wait=2.0: [
        {"ip": "192.168.1.50", "device": "aa:bb:cc:dd:ee:ff:00:01", "sku": "H6008"}])
    monkeypatch.setattr(govee, "cloud_devices", lambda key: [
        {"sku": "H6008", "device": BULB["device"], "name": "Ceiling 1"},
        {"sku": "H6142", "device": STRIP["device"], "name": "Desk strip"}])
    got = govee.devices("k")
    assert [(d["name"], d["ip"]) for d in got] == [("Ceiling 1", "192.168.1.50"), ("Desk strip", None)]


def test_lan_message_format(monkeypatch):
    out = []

    class Sock:
        def sendto(self, data, addr):
            out.append((json.loads(data.decode()), addr))

        def close(self):
            pass

    monkeypatch.setenv("GOVEE_IP", "192.168.1.50")
    monkeypatch.setattr(govee, "_udp", Sock)
    assert govee.lan_send("turn", {"value": 1})
    assert out == [({"msg": {"cmd": "turn", "data": {"value": 1}}}, ("192.168.1.50", 4003))]


def test_hub_fixed_command_switches_light(monkeypatch):
    spec = importlib.util.spec_from_file_location("nano_hub", os.path.join(ROOT, "hub", "nano_hub.py"))
    nano = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nano)
    _lights(monkeypatch, BULB)
    monkeypatch.setattr(nano.govee, "devices", lambda key=None, refresh=False: [BULB])
    monkeypatch.setattr(nano.govee, "lan_send", lambda cmd, data, ip=None: True)
    assert nano.fixed_command("hey klaus lights off") == "Light off, sir."


def test_light_tool_offered_to_small_models():
    import skills
    assert "light" in skills.pick_tools("can you turn my govee lights purple and slowly fade")


def test_offline_router_passes_the_lights(monkeypatch):
    _lights(monkeypatch, BULB, STRIP)
    assert offline._command(offline._clean("strips purple")) == (
        "light", {"action": "colour", "value": "purple", "target": "strip"})


def test_light_tool_passes_target(monkeypatch):
    from skills import govee as tool
    seen = {}
    monkeypatch.setattr(govee, "control", lambda action, value=None, key=None, target=None:
                        seen.update(action=action, value=value, target=target) or "ok")
    tool.SKILLS[0]["run"]({"action": "off", "target": "ceiling"})
    assert seen == {"action": "off", "value": None, "target": "ceiling"}


@pytest.mark.parametrize("said, found", [
    ("turn the lights on and make them purple", ("colour", "purple")),
    ("lights on and purple", ("colour", "purple")),
    ("turn the lights on and dim them to 30", ("brightness", 30)),
    ("turn the lights on and then purple", ("colour", "purple")),
    ("lights on and play some music", None),     # two different things: the brain does both
    ("lights off and purple", None),
    ("purple and 50%", None),
])
def test_on_and_a_colour_is_one_command(said, found):
    assert govee.parse(said) == found


@pytest.mark.parametrize("said", ["kill the lights", "Klaus, kill the lights", "cut the lights", "lights out"])
def test_kill_the_lights(said):
    assert govee.parse(said) == ("off", None)


@pytest.mark.parametrize("said, found", [("turn the lights on and set them to blue", ("colour", "blue")),
                                         ("set the lights to purple", ("colour", "purple")),
                                         ("turn on the lights", ("on", None))])
def test_his_light_phrases(said, found):
    assert govee.parse(said) == found


def test_old_light_list_answers_at_once(monkeypatch):
    """A list older than LIGHTS_FRESH is used straight away; the 2-second scan runs in the background."""
    import threading
    monkeypatch.delenv("GOVEE_IP", raising=False)
    monkeypatch.setattr(govee, "_lights", {"list": [BULB], "at": 0.0})
    started, release = threading.Event(), threading.Event()

    def slow_scan(wait=2.0):
        started.set()
        release.wait(2)
        return [{"ip": "192.168.1.60", "device": "", "sku": "H6008"}]
    monkeypatch.setattr(govee, "scan_all", slow_scan)
    assert govee.devices() == [BULB]          # no waiting for the scan
    assert started.wait(1)
    release.set()
    with govee._refresh_lock:                 # wait for the background look to finish
        pass
    assert [d["ip"] for d in govee.devices()] == ["192.168.1.60"]


def test_empty_scan_keeps_known_lights(monkeypatch):
    monkeypatch.delenv("GOVEE_IP", raising=False)
    monkeypatch.setattr(govee, "_lights", {"list": [BULB], "at": 0.0})
    monkeypatch.setattr(govee, "scan_all", lambda wait=2.0: [])
    assert govee.devices(refresh=True) == [BULB]


def test_lights_are_sent_at_the_same_time(monkeypatch):
    import threading
    _lights(monkeypatch, dict(BULB, ip=None), dict(STRIP, ip=None))
    both = threading.Barrier(2, timeout=2)   # only passes if both cloud calls are running together
    monkeypatch.setattr(govee, "cloud_send", lambda key, *a, dev=None: both.wait() is not None)
    assert govee.control("off", key="k") == "Lights off, sir."
