"""The Bambu printer's status, read from the printer itself over the home network (MQTT). It only reads:
the one message it sends asks for a full status.

Needs BAMBU_ACCESS_CODE in .env (on the printer's screen, in its network settings). The address and serial
number come from the announcement the printer sends every few seconds, so a new address doesn't matter."""
import json
import re
import socket
import threading
import time

import config

PORT = 8883
ANNOUNCE_PORT = 2021
RETRY_SECONDS = 30
BUSY = ("PREPARE", "SLICING", "RUNNING", "PAUSE")

announce = None      # main.py's say, for "your print is done"
_lock = threading.Lock()
_print = {}          # the printer's last known values; it sends only what changed
_connected = False
_problem = ""        # why there's no connection, in words he can use
_started = False


def ready() -> bool:
    return bool(getattr(config, "BAMBU_ACCESS_CODE", None))


def parse_announcement(data: bytes):
    """(address, serial) from the printer's network announcement, or None."""
    text = data.decode("utf-8", "replace")
    if "bambulab-com:device:3dprinter" not in text:
        return None
    ip = re.search(r"^Location:\s*(?:\w+://)?([\d.]+)", text, re.M | re.I)
    serial = re.search(r"^USN:\s*(\w+)", text, re.M | re.I)
    return (ip.group(1), serial.group(1)) if ip and serial else None


def find(seconds: float = 15):
    """(address, serial) of his printer: from .env if both are there, else heard on the network."""
    ip, want = getattr(config, "BAMBU_IP", None), getattr(config, "BAMBU_SERIAL", None)
    if ip and want:
        return ip, want
    end = time.monotonic() + seconds
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", ANNOUNCE_PORT))
        s.settimeout(1)
        while time.monotonic() < end:
            try:
                data, sender = s.recvfrom(4096)
            except socket.timeout:
                continue
            got = parse_announcement(data)
            if got and got[0] == sender[0] and (not want or got[1] == want) and (not ip or got[0] == ip):
                return got
    return None


# ----- what the printer says -----
def _name(p) -> str:
    name = re.sub(r"\.(?:gcode|3mf|stl)\b", "", str(p.get("subtask_name") or ""), flags=re.I)
    return re.sub(r"[_\s]+", " ", name).strip()[:40]


def update(message: dict):
    """Take in one report. Returns the line to say if a print just finished, stopped or paused."""
    new = message.get("print")
    if not isinstance(new, dict):
        return None
    with _lock:
        was = _print.get("gcode_state")
        _print.update(new)
        now, name = _print.get("gcode_state"), _name(_print)
    if was == now or was not in BUSY:      # (the first report after starting is not news)
        return None
    called = f", {name}," if name else ""
    if now == "FINISH":
        return f"Sir, your 3D print{called} is done."
    if now == "FAILED":
        return f"Sir, your 3D print{called} stopped before it finished."
    if now == "PAUSE":
        return f"Sir, your 3D print{called} has paused. It may need a look."
    return None


def _minutes(m) -> str:
    h, m = divmod(int(m), 60)
    parts = [f"{h} hour{'s' * (h != 1)}"] if h else []
    if m or not h:
        parts.append(f"{m} minute{'s' * (m != 1)}")
    return " and ".join(parts)


def snapshot() -> dict:
    with _lock:
        p = dict(_print)
    return {"ready": ready(), "connected": _connected, "problem": _problem, "state": p.get("gcode_state"),
            "name": _name(p), "percent": p.get("mc_percent"), "left_min": p.get("mc_remaining_time"),
            "layer": p.get("layer_num"), "layers": p.get("total_layer_num"),
            "nozzle": p.get("nozzle_temper"), "bed": p.get("bed_temper")}


def status() -> str:
    """How the print is going, in a sentence or two to say aloud."""
    s = snapshot()
    if not s["ready"]:
        return "The printer isn't linked yet, sir. It needs its access code in my settings file."
    if not s["connected"] or not s["state"]:
        return "I can't reach the printer, sir. " + (s["problem"] or "It may be off.")
    called = f" {s['name']}" if s["name"] else ""
    state = s["state"]
    if state == "RUNNING":
        line = f"The printer is {s['percent'] or 0} percent through{called or ' its print'}"
        return line + (f", with {_minutes(s['left_min'])} left, sir." if s["left_min"] else ", sir.")
    if state in ("PREPARE", "SLICING"):
        return f"The printer is getting ready to print{called}, sir."
    if state == "PAUSE":
        return f"The print{called} is paused at {s['percent'] or 0} percent, sir."
    if state == "FINISH":
        return f"The printer is free, sir. The last print{called} finished."
    if state == "FAILED":
        return f"The printer is stopped, sir. The last print{called} didn't finish."
    return "The printer is idle, sir."


# "How's the print going", "how long left on the print", "is my print done", "printer status"
_THING = r"(?:the |my )?(?:3d )?(?:print|printer|printing)"
_ASK = re.compile(
    rf"(?:how(?:'s| is) {_THING}(?: going| doing| coming along| looking)?|"
    rf"how (?:long|much (?:time|longer))(?: is| does)?(?: left)?(?: on| for| until| till| does| is)? {_THING}"
    r"(?: have)?(?: left| to go| is done| is finished| finishes| take)?|"
    rf"(?:is|has) {_THING} (?:done|finished|ready|still going|still printing|running|free)(?: yet)?|"
    rf"what(?:'s| is) {_THING} (?:doing|up to|status)|"
    rf"(?:what(?:'s| is) )?(?:the )?status of {_THING}|(?:check (?:on )?)?{_THING} status|check (?:on )?{_THING})"
    r"(?: right now| now)?")


def asks_status(text: str) -> bool:
    return bool(_ASK.fullmatch(text))


# ----- the connection -----
def _session(ip: str, serial: str):
    """One connection, until it drops."""
    global _connected, _problem
    import ssl
    import paho.mqtt.client as mqtt

    def on_connect(client, userdata, flags, reason, properties=None):
        global _connected, _problem
        if reason.is_failure:
            _problem = "It didn't accept the access code."
            print(f"[printer] refused the connection ({reason}): check BAMBU_ACCESS_CODE in .env")
            return
        _connected, _problem = True, ""
        print("[printer] connected")
        client.subscribe(f"device/{serial}/report")
        client.publish(f"device/{serial}/request",
                       json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}))

    def on_message(client, userdata, msg):
        try:
            line = update(json.loads(msg.payload))
        except (ValueError, AttributeError):
            return
        if line:
            print(f"[printer] {line}")
            if announce:   # in its own thread: speaking must not hold up the connection
                threading.Thread(target=announce, args=(line,), daemon=True, name="printer-says").start()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect, client.on_message = on_connect, on_message
    client.username_pw_set("bblp", config.BAMBU_ACCESS_CODE)
    # The printer signs its own certificate, so there is no authority to check it against.
    client.tls_set(cert_reqs=ssl.CERT_NONE)
    client.tls_insecure_set(True)
    try:
        client.connect(ip, PORT, keepalive=30)
        while client.loop(timeout=1.0) == mqtt.MQTT_ERR_SUCCESS:
            pass
    finally:
        _connected = False
        try:
            client.disconnect()
        except Exception:
            pass


def _run():
    global _problem
    told = None
    while True:
        try:
            found = find()
            if found:
                _session(*found)
            else:
                _problem = "I can't see it on the network."
        except Exception as e:
            _problem = _problem or "It isn't answering."
            if str(e) != told:   # once, not every 30 seconds while the printer is off
                told = str(e)
                print(f"[printer] {type(e).__name__}: {e}")
        time.sleep(RETRY_SECONDS)


def start(say=None):
    global _started, announce
    announce = say or announce
    if _started or not ready():
        return
    try:
        import paho.mqtt.client  # noqa: F401
    except ImportError:
        global _problem
        _problem = "A part of me is missing: paho-mqtt."
        print("[printer] needs paho-mqtt: venv\\Scripts\\pip install paho-mqtt")
        return
    _started = True
    threading.Thread(target=_run, daemon=True, name="printer").start()
