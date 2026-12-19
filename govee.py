"""Govee Wi-Fi lights (bulbs, LED strips): on/off, brightness and colour, for one light,
a named group ("the strips", "the ceiling") or all of them.

Used by PC Klaus (skills/govee.py) and the room hub (hub/nano_hub.py), so it
needs only the standard library and runs on Python 3.8.

Two ways in, tried in this order:
  1. LAN control: UDP on the home network. Free, instant, works with no internet.
     Turn it on per light in the Govee Home app: the light > settings (gear) > LAN Control.
  2. The Govee cloud API: free key from the Govee Home app (Profile > Settings >
     Apply for API Key; it's emailed). Put it in .env as GOVEE_API_KEY.

Each light uses LAN control if it answers on the network, else the cloud (so a mix works:
LAN bulbs plus older strips that only have the cloud).

Names: a light answers to the name you gave it in the Govee Home app, to "strip"/"strips" or
"leds" (LED strips) or "bulb"/"bulbs" (bulbs), and to nicknames you set in GOVEE_NAMES.
"lights" with no name means all of them.

Optional settings (environment / .env):
  GOVEE_IP       light addresses (comma-separated), if finding them on the network doesn't work
  GOVEE_API_KEY  the cloud key (only needed for lights without LAN control)
  GOVEE_NAMES    nicknames: "ceiling=H6008, strips=H6142". Each value is a model (all lights of
                 that model), a device id, or part of the light's name in the Govee app.
"""
import json
import os
import re
import socket
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

SCAN_GROUP = ("239.255.255.250", 4001)
LISTEN_PORT = 4002
CONTROL_PORT = 4003
CLOUD = "https://openapi.api.govee.com/router/api/v1"
# Govee's older API, same key. Older strips (his H6142) take colour from it: the newer API
# answers "success" to colorRgb but the strip ignores it (power and brightness are fine).
LEGACY = "https://developer-api.govee.com/v1/devices/control"
COLOURS = {
    "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 200, 0),
    "orange": (255, 110, 0), "purple": (140, 0, 255), "violet": (140, 0, 255), "pink": (255, 60, 150),
    "cyan": (0, 255, 255), "teal": (0, 180, 160), "magenta": (255, 0, 255),
}
WHITES = {"warm white": 2700, "warm": 2700, "white": 4000, "cool white": 6500, "cool": 6500,
          "daylight": 6500, "natural": 4000}
_found = {"ip": None, "at": 0.0}
_cloud_device = {}


def _log(*a):
    print("[govee]", *a, flush=True)


# ---------- LAN ----------

def _udp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    return s


def local_ip():
    """This computer's address on the home network (so the scan goes out the Wi-Fi/Ethernet
    adapter, not a VPN or virtual one, which is what Windows often picks)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def scan(wait=2.0):
    """The IP of the first Govee light answering on the LAN, or None."""
    found = scan_all(wait, first=True)
    return found[0]["ip"] if found else None


def scan_all(wait=2.0, first=False):
    """Every Govee light answering on the LAN: [{"ip", "device", "sku"}]."""
    listen = _udp()
    try:
        listen.bind(("", LISTEN_PORT))
    except OSError as e:
        _log("can't listen on", LISTEN_PORT, e)
        listen.close()
        return []
    listen.settimeout(wait)
    send = _udp()
    send.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    me = local_ip()
    if me:
        try:
            send.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(me))
        except OSError:
            pass
    found = []
    try:
        msg = {"msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}}
        send.sendto(json.dumps(msg).encode(), SCAN_GROUP)
        end = time.time() + wait
        while time.time() < end:
            listen.settimeout(max(0.05, end - time.time()))
            try:
                data, addr = listen.recvfrom(2048)
            except OSError:   # timed out: everyone who's going to answer has
                break
            try:
                info = json.loads(data.decode()).get("msg", {}).get("data", {})
            except ValueError:
                continue
            light = {"ip": info.get("ip") or addr[0], "device": str(info.get("device") or ""),
                     "sku": str(info.get("sku") or "")}
            if all(f["ip"] != light["ip"] for f in found):
                found.append(light)
            if first:
                break
    except OSError:
        pass
    finally:
        send.close()
        listen.close()
    return found


def lan_ip():
    if os.getenv("GOVEE_IP"):
        return os.getenv("GOVEE_IP").split(",")[0].strip()
    if _found["ip"] and time.time() - _found["at"] < 3600:
        return _found["ip"]
    ip = scan()
    if ip:
        _found.update(ip=ip, at=time.time())
    return ip


def lan_send(cmd, data, ip=None):
    ip = ip or lan_ip()
    if not ip:
        return False
    s = _udp()
    try:
        s.sendto(json.dumps({"msg": {"cmd": cmd, "data": data}}).encode(), (ip, CONTROL_PORT))
        return True
    except OSError as e:
        _log("LAN send failed:", e)
        _found["ip"] = None
        return False
    finally:
        s.close()


# ---------- cloud ----------

def _cloud(path, key, body=None):
    req = urllib.request.Request(CLOUD + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Govee-API-Key": key, "Content-Type": "application/json"},
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read().decode())


def cloud_device(key):
    if _cloud_device.get("device"):
        return _cloud_device
    for d in _cloud("/user/devices", key).get("data") or []:
        if str(d.get("type", "")).endswith("light") or str(d.get("sku", "")).startswith("H6"):
            _cloud_device.update(sku=d["sku"], device=d["device"])
            return _cloud_device
    return None


def cloud_devices(key):
    """Every light on the Govee account: [{"sku", "device", "name"}]."""
    out = []
    for d in _cloud("/user/devices", key).get("data") or []:
        if str(d.get("type", "")).endswith("light") or str(d.get("sku", "")).startswith("H"):
            out.append({"sku": str(d.get("sku") or ""), "device": str(d.get("device") or ""),
                        "name": str(d.get("deviceName") or "")})
    return out


def cloud_send(key, kind, instance, value, dev=None):
    dev = dev or cloud_device(key)
    if not dev:
        return False
    body = {"requestId": uuid.uuid4().hex, "payload": {
        "sku": dev["sku"], "device": dev["device"],
        "capability": {"type": "devices.capabilities." + kind, "instance": instance, "value": value}}}
    out = _cloud("/device/control", key, body)
    return out.get("code") == 200


def legacy_send(key, name, value, dev):
    """A command through the older API ("color" {"r","g","b"} or "colorTem" kelvin). True if taken."""
    body = json.dumps({"device": dev["device"], "model": dev["sku"], "cmd": {"name": name, "value": value}})
    req = urllib.request.Request(LEGACY, data=body.encode(), method="PUT",
                                 headers={"Govee-API-Key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read().decode()).get("code") == 200


def _legacy(action, value):
    """The older API's command for a colour or white, else None."""
    if action == "colour" and value in WHITES:
        return _legacy("kelvin", WHITES[value])
    if action == "colour" and value in COLOURS:
        r, g, b = COLOURS[value]
        return "color", {"r": r, "g": g, "b": b}
    if action == "kelvin":
        return "colorTem", max(2000, min(9000, int(value)))
    return None


# ---------- all the lights, and picking some by name ----------

ALL_WORDS = ("", "all", "every", "everything", "lights", "light", "all lights", "all the lights")
_lights = {"list": [], "at": 0.0}
LIGHTS_FRESH = 600       # seconds a scan stays good (an empty one: 60 s)
_refresh_lock = threading.Lock()


def _id(device):
    return re.sub(r"[^0-9a-f]", "", str(device or "").lower())


def devices(key=None, refresh=False):
    """Every light Klaus can reach: [{"name", "sku", "device", "ip"}]. A light on the LAN gets its
    ip (used first); the cloud adds the names from the Govee app and the lights without LAN.
    An old list is still answered at once while a fresh one is looked up in the background, so
    a command never waits for the 2-second scan unless Klaus has never seen the lights."""
    age = time.time() - _lights["at"]
    if not refresh and age < (LIGHTS_FRESH if _lights["list"] else 60):
        return _lights["list"]
    if _lights["list"] and not refresh:
        warm(key, force=True)
        return _lights["list"]
    with _refresh_lock:
        return _look_for_lights(key)


def warm(key=None, force=False):
    """Look for the lights in the background (at start-up, so the first command is quick too)."""
    if not force and _lights["list"]:
        return
    if not _refresh_lock.acquire(blocking=False):
        return   # already looking

    def look():
        try:
            _look_for_lights(key)
        except Exception as e:
            _log("couldn't look for the lights:", e)
        finally:
            _refresh_lock.release()
    threading.Thread(target=look, daemon=True, name="govee-scan").start()


def _look_for_lights(key):
    fixed = [ip.strip() for ip in os.getenv("GOVEE_IP", "").split(",") if ip.strip()]
    lan = [{"ip": ip, "device": "", "sku": ""} for ip in fixed] if fixed else scan_all()
    out = []
    if key:
        try:
            for d in cloud_devices(key):
                d = dict(d, ip=None)
                for l in lan:
                    if l["device"] and _id(l["device"]) == _id(d["device"]):
                        d["ip"] = l["ip"]
                out.append(d)
        except Exception as e:
            _log("couldn't list the cloud lights:", e)
    for l in lan:
        if not any(d["ip"] == l["ip"] for d in out):
            out.append({"name": "", "sku": l["sku"], "device": l["device"], "ip": l["ip"]})
    if not out and _lights["list"]:
        # nothing answered this time (Wi-Fi blip, cloud down): keep the lights we knew, try again soon
        _lights["at"] = time.time() - LIGHTS_FRESH + 60
        return _lights["list"]
    _lights.update(list=out, at=time.time())
    return out


def _singular(word):
    word = word.strip().lower()
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


def nicknames():
    """GOVEE_NAMES as {nickname: [what it matches]}."""
    out = {}
    for part in os.getenv("GOVEE_NAMES", "").split(","):
        if "=" in part:
            nick, what = part.split("=", 1)
            if nick.strip() and what.strip():
                out.setdefault(_singular(nick), []).append(what.strip().lower())
    return out


def _names_of(light):
    """Every name this light answers to (singular, lower case)."""
    names = set()
    app = light.get("name", "").lower()
    if app:
        names.add(_singular(app))
        names.update(_singular(w) for w in re.findall(r"[a-z0-9]+", app))
    sku = light.get("sku", "").upper()
    if sku.startswith(("H61", "H70", "H80", "H6B", "H6C")):
        names.update(("strip", "led", "led strip", "light strip"))
    elif sku.startswith("H60"):
        names.add("bulb")
    device = _id(light.get("device"))
    for nick, whats in nicknames().items():
        for what in whats:
            if what == sku.lower() or (device and _id(what) == device) or (app and what in app):
                names.add(nick)
    names.discard("")
    return names


def pick(lights, target=None):
    """The lights a target names; all of them for no target, "all" or plain "lights"."""
    t = re.sub(r"^(?:the|my)\s+", "", (target or "").strip().lower())
    t = re.sub(r"\s+(?:lights?|bulbs?|lamps?)$", "", t) if t not in ALL_WORDS else t
    if t in ALL_WORDS:
        return list(lights)
    t = _singular(t)
    return [l for l in lights if t in _names_of(l)]


def known_names():
    """Names worth listening for in a command: the defaults, nicknames and the app's names."""
    names = {"strip", "led strip", "light strip", "led", "bulb", "ceiling"}
    names.update(nicknames())
    for l in _lights["list"]:
        if l.get("name"):
            names.add(_singular(l["name"].lower()))
    return names


# ---------- what Klaus calls ----------

def _command(action, value):
    """(lan, cloud, what to say after the label) for an action, or a reply string if unknown."""
    if action in ("on", "off"):
        return ("turn", {"value": 1 if action == "on" else 0}), \
            ("on_off", "powerSwitch", 1 if action == "on" else 0), action
    if action == "brightness":
        level = max(1, min(100, int(value)))
        return ("brightness", {"value": level}), ("range", "brightness", level), "at {} percent".format(level)
    if action == "colour" and value in WHITES:
        return _command("kelvin", WHITES[value])
    if action == "colour" and value in COLOURS:
        r, g, b = COLOURS[value]
        return ("colorwc", {"color": {"r": r, "g": g, "b": b}, "colorTemInKelvin": 0}), \
            ("color_setting", "colorRgb", (r << 16) + (g << 8) + b), "set to {}".format(value)
    if action == "kelvin":
        k = max(2000, min(9000, int(value)))
        return ("colorwc", {"color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": k}), \
            ("color_setting", "colorTemperatureK", k), "set to {}".format("warm white" if k < 3500 else "white")
    return "I don't know that light setting, sir."


def _label(target, count):
    t = re.sub(r"^(?:the|my)\s+", "", (target or "").strip().lower())
    if t and t not in ALL_WORDS:
        return t[:1].upper() + t[1:]
    return "Light" if count == 1 else "Lights"


def control(action, value=None, key=None, target=None):
    """action: on, off, brightness (1-100), colour (name), or kelvin; target: a light's name, a
    group ("strips", "ceiling") or None for all. The spoken reply."""
    key = key if key is not None else os.getenv("GOVEE_API_KEY", "")
    cmd = _command(action, value)
    if isinstance(cmd, str):
        return cmd
    lan, cloud, said = cmd
    lights = devices(key)
    if not lights:
        return ("I can't find any lights, sir. Turn on LAN Control for them in the Govee Home app, "
                "or add a Govee API key.")
    chosen = pick(lights, target)
    if not chosen:
        return "I don't have a light called {}, sir.".format(target)
    def send(light):
        """True if this light took the command: LAN first, else the cloud."""
        if light.get("ip") and lan_send(*lan, ip=light["ip"]):
            if action in ("brightness", "colour", "kelvin"):
                lan_send("turn", {"value": 1}, ip=light["ip"])
            return True
        if key and light.get("device"):
            dev = {"sku": light["sku"], "device": light["device"]}
            old = _legacy(action, value)
            if old:   # colour: the older API first (the newer one says "success" but older strips ignore it)
                try:
                    cloud_send(key, "on_off", "powerSwitch", 1, dev=dev)   # a colour also means "on"
                    if legacy_send(key, *old, dev=dev):
                        return True
                except Exception as e:
                    _log("older cloud API failed:", e)
            try:
                if cloud_send(key, *cloud, dev=dev):
                    if action in ("brightness", "colour", "kelvin"):
                        cloud_send(key, "on_off", "powerSwitch", 1, dev=dev)
                    return True
            except Exception as e:
                _log("cloud failed:", e)
        return False

    # Every light at once: a cloud light takes up to a second, so one after another added up.
    if len(chosen) == 1:
        results = [send(chosen[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(8, len(chosen))) as pool:
            results = list(pool.map(send, chosen))
    ok = sum(results)
    failed = len(results) - ok
    if not ok:
        return "The light didn't answer, sir." if len(chosen) == 1 else "The lights didn't answer, sir."
    reply = "{} {}, sir.".format(_label(target, len(chosen)), said)
    if failed:
        reply += " {} of them didn't answer.".format(failed)
    return reply


_LIGHT = r"(?:the |my |bedroom |room )*(?:lights?|bulb|govee|lamp light)"


def _target(t):
    """(text with the light's name turned into "the lights", the name or None)."""
    m = re.search(r"\ball (?:of )?(?:the |my )?(?=(?:lights?|bulbs?)\b)", t)
    if m:
        return t[:m.start()] + t[m.end():], "all"
    names = "|".join(sorted((re.escape(n) + "s?" for n in known_names()), key=len, reverse=True))
    m = re.search(r"\b(?:the |my )?(" + names + r")(?: (?:lights?|bulbs?|leds?|lamps?))?\b", t)
    if not m:
        return t, None
    return t[:m.start()] + "the lights" + t[m.end():], _singular(m.group(1))


def parse(text):
    """(action, value) for a plain light command ("lights off", "dim the light to 30"), or
    (action, value, target) when it names some lights ("strips purple", "ceiling off"); else None.
    Two halves ("turn the lights on and make them purple") count as one: a colour or brightness
    switches them on anyway, so "on and purple" is "purple"."""
    parts = [p for p in re.split(r"\s*,?\s*\b(?:and then|and also|and|then)\b\s*", text or "", flags=re.I) if p.strip()]
    if len(parts) < 2:
        return _parse_one(text)
    first = _parse_one(parts[0])
    if not first:
        return None
    rest = []
    for p in parts[1:]:
        p = re.sub(r"\b(?:it|them)\b", "the lights", p, flags=re.I)
        if not re.search(r"\b(?:lights?|bulbs?|govee|strips?|leds?)\b", p, re.I):
            p = "make the lights " + p   # "lights on and purple"
        rest.append(_parse_one(p))
    if not all(rest):
        return None   # "lights on and play some music": two different things, for the brain
    found = [first] + rest
    settings = [f for f in found if f[0] not in ("on", "off")]
    if any(f[0] == "off" for f in found) or len(settings) > 1:
        return None   # "off and purple", "purple and 50%": not one command
    pick_one = settings[0] if settings else found[-1]
    target = next((f[2] for f in found if len(f) > 2), None)   # "strips on and make them red": the strips
    if target and len(pick_one) == 2:
        pick_one = pick_one + (target,)
    _last.update(at=time.time(), target=target)
    return pick_one


def _parse_one(text):
    t = re.sub(r"[^\w\s%]", " ", (text or "").lower())
    t = re.sub(r"^\s*(?:hey\s+)?(?:jarvis|klaus)\s+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s*(?:please|for me|jarvis|klaus|actually|now|again)$", "", t).strip()
    t = re.sub(r"^(?:actually|now|ok|okay|and) ", "", t)
    t = re.sub(r"^(?:(?:can|could|would|will) you (?:please )?|please )", "", t)
    t = re.sub(r"\b(?:back|again) (on|off)\b", r"\1", t)        # "turn my light back on"
    t = re.sub(r"\b(on|off) (?:back|again)\b", r"\1", t)
    t = re.sub(r" (?:down|up) to ", " to ", t)                      # "turn them down to 50%"
    t, target = _target(t)
    if not re.search(r"\b(?:lights?|bulb|govee)\b", t):
        # "Turn it back on" / "turn them down to 50%" straight after a light command means the light.
        if time.time() - _last["at"] > FOLLOW_SECONDS or not re.fullmatch(
                r"(?:turn|switch|shut|put|set|dim) (?:it|them)(?: (?:on|off)| to \d{1,3} ?(?:%|percent)?)?", t):
            return None
        t = re.sub(r"\b(?:it|them)\b", "the lights", t)
        target = _last["target"]   # "turn them back on" means the same lights as last time
    found = _parse(t)
    if not found:
        return None
    _last.update(at=time.time(), target=target)
    return found + (target,) if target and target != "all" else found


FOLLOW_SECONDS = 180     # "turn it back on" counts as the light for this long after a light command
_last = {"at": 0.0, "target": None}


def _parse(t):
    m = re.fullmatch(r"(?:turn|switch|shut|put) (on|off) " + _LIGHT + "|(?:turn|switch|shut|put) " + _LIGHT
                     + r" (on|off)|" + _LIGHT + r" (on|off)", t)
    if m:
        return (m.group(1) or m.group(2) or m.group(3)), None
    if re.fullmatch(r"(?:kill|cut) " + _LIGHT + r"|" + _LIGHT + r" out|(?:lights|light) out", t):
        return "off", None   # "kill the lights", "lights out"
    m = re.fullmatch(r"(open|close) " + _LIGHT, t)
    if m:
        return ("on" if m.group(1) == "open" else "off"), None
    m = re.fullmatch(r"(?:set |dim |turn |put )?" + _LIGHT + r" (?:brightness )?(?:to |at )?(\d{1,3}) ?(?:%|percent)?|"
                     r"(?:set |dim |turn |put )?(?:the )?brightness (?:of " + _LIGHT + r" )?(?:to |at )?(\d{1,3}) ?(?:%|percent)?|"
                     r"dim " + _LIGHT + r" (?:to |at )?(\d{1,3}) ?(?:%|percent)?", t)
    if m:
        return "brightness", int(m.group(1) or m.group(2) or m.group(3))
    if re.fullmatch(r"(?:dim|lower) " + _LIGHT + r"|" + _LIGHT + r" dimmer", t):
        return "brightness", 30
    if re.fullmatch(r"(?:brighten|brighter) " + _LIGHT + r"|(?:set |turn |put |make )?" + _LIGHT
                    + r" (?:brightness )?(?:all the way )?(?:up )?(?:to |at |on )?(?:the )?"
                    r"(?:brighter|full|max|maximum|fully bright|full brightness|max brightness)(?: brightness)?|"
                    r"(?:set |turn )?(?:max|maximum|full) (?:brightness )?(?:on |for )?" + _LIGHT + r"|"
                    r"(?:turn )?" + _LIGHT + r" all the way up", t):
        return "brightness", 100
    if re.fullmatch(r"(?:set |turn |put )?" + _LIGHT + r" (?:brightness )?(?:all the way )?(?:down )?(?:to |at )?"
                    r"(?:the )?(?:min|minimum|lowest)(?: brightness)?", t):
        return "brightness", 1
    names = "|".join(sorted(list(COLOURS) + list(WHITES), key=len, reverse=True))
    m = re.fullmatch(r"(?:make|turn|set|change|put) " + _LIGHT + r" (?:to |colour |color )*(" + names + r")|"
                     + _LIGHT + r" (?:to )?(" + names + r")", t)
    if m:
        return "colour", m.group(1) or m.group(2)
    return None


def run(found, key=None):
    """Carry out what parse() found: the spoken reply."""
    return control(found[0], found[1], key, found[2] if len(found) > 2 else None)


def handle(text, key=None):
    """The spoken reply if the text is a light command, else None."""
    found = parse(text)
    return run(found, key) if found else None


if __name__ == "__main__":
    # python govee.py  -> lists the lights Klaus can reach, and says why not if there are none
    try:
        import config  # noqa: F401  (reads .env, so GOVEE_API_KEY and GOVEE_NAMES count here too)
    except Exception as e:
        print("(couldn't read .env: {})".format(e))
    key = os.getenv("GOVEE_API_KEY", "")
    if key:
        print("Using the Govee cloud key from .env.")
    lights = devices(key, refresh=True)
    if lights:
        print("Klaus can reach {} light(s):".format(len(lights)))
        for l in lights:
            print("  {:<22} {:<7} {:<16} answers to: {}".format(
                l["name"] or "(no name)", l["sku"] or "?", ("LAN " + l["ip"]) if l["ip"] else "cloud",
                ", ".join(sorted(_names_of(l))) or "-"))
    else:
        print("No Govee lights found (this PC is {}).".format(local_ip()))
        print("1. Govee Home app > the light > gear > LAN Control: on (light on the same Wi-Fi).")
        print("2. Windows Firewall may block the reply: see the README's Govee section.")
        print("3. No LAN Control option? Put GOVEE_API_KEY in .env (app > Profile > Apply for API Key).")
