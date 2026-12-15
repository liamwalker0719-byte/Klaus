"""Read-only MQTT snapshots. No model, device commands, or polling on a voice turn."""
import json
import os
import re
import time

_snapshots = {}
_client = None
_MAX_AGE = 120
_STATES = {"RUNNING": "printing", "PAUSE": "paused", "FINISH": "finished",
           "FAILED": "reporting a failure", "IDLE": "idle", "PREPARE": "preparing"}


def ingest(kind, payload, retained=False):
    """Only accept recent, timestamped retained readings or newly received live data."""
    if len(payload) > 4096:
        return
    try:
        data = json.loads(payload)
        now = time.time()
        stamp = float(data.get("timestamp", 0 if retained else now))
        if not 0 <= now - stamp <= _MAX_AGE:
            return
        if kind == "room":
            temp, humidity = float(data["temperature"]), float(data["humidity"])
            if not (-50 <= temp <= 80 and 0 <= humidity <= 100):
                return
            value = (f"{temp:g} degrees Celsius", f"{humidity:g} percent humidity")
        elif kind == "printer":
            report = data.get("print", data)
            state = _STATES[report["gcode_state"]]
            progress = int(report.get("mc_percent", 0))
            if not 0 <= progress <= 100:
                return
            value = f"The printer is {state}"
            if state in ("printing", "paused") and "mc_percent" in report:
                value += f" at {progress} percent"
        else:
            return
        if stamp >= _snapshots.get(kind, (0,))[0]:
            _snapshots[kind] = (stamp, value)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        return


def answer(text):
    if not os.getenv("KLAUS_MQTT_HOST"):
        return None
    query = re.sub(r"^(?:what's |what is |tell me |check )?(?:the |my )?", "", text)
    if re.fullmatch(r"(?:3d |bambu |x2d )?(?:printer status|print progress|print status|printer doing)", query):
        stamp, value = _snapshots.get("printer", (0, None))
        return value + "." if value and 0 <= time.time()-stamp <= _MAX_AGE else "I don't have a fresh printer update."
    match = re.fullmatch(r"(?:room (temperature|humidity|conditions)|(temperature|humidity) in (?:my |the )?room)", query)
    if not match:
        return None
    stamp, value = _snapshots.get("room", (0, None))
    if not value or not 0 <= time.time()-stamp <= _MAX_AGE:
        return "I don't have a fresh room reading."
    field = match[1] or match[2]
    return {"temperature": value[0], "humidity": value[1], "conditions": " and ".join(value)}[field] + "."


def start():
    global _client
    host = os.getenv("KLAUS_MQTT_HOST")
    if not host or _client:
        return
    import paho.mqtt.client as mqtt
    topics = {os.getenv("KLAUS_ROOM_TOPIC", "klaus/room/status"): "room",
              os.getenv("KLAUS_PRINTER_TOPIC", "klaus/printer/status"): "printer"}
    if len(topics) != 2 or any(not t or "+" in t or "#" in t for t in topics):
        raise ValueError("Use two distinct, exact MQTT status topics")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if os.getenv("KLAUS_MQTT_USER"):
        client.username_pw_set(os.environ["KLAUS_MQTT_USER"], os.getenv("KLAUS_MQTT_PASSWORD"))
    if os.getenv("KLAUS_MQTT_TLS") == "1":
        client.tls_set()

    def connected(c, userdata, flags, reason, properties):
        if reason == 0:
            c.subscribe([(topic, 0) for topic in topics])

    def receive(c, userdata, message):
        ingest(topics.get(message.topic), message.payload, message.retain)

    client.on_connect, client.on_message = connected, receive
    client.connect_async(host, int(os.getenv("KLAUS_MQTT_PORT", "1883")))
    client.loop_start()
    _client = client
