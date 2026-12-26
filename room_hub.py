"""The PC side of the room hub (the Jetson Nano speaker, hub/nano_hub.py).

The hub hears "Hey Klaus", turns speech into text and asks the PC Klaus
here when the PC is on. When the PC is off it answers on its own with the
free brains.

  UDP  HUB_PORT+1  the hub broadcasts "JARVIS_HUB?" and we answer "JARVIS_PC <port>"
  HTTP HUB_PORT    POST /pair   first hub to ask gets a token (and the free API
                                keys, so it can answer while the PC is off)
                   GET  /ping   is the PC up?
                   POST /ask    {"text": "..."} -> {"reply": "..."}   (needs the token)

Heartbeat: every 15 s we POST /pc-alive to the hub's phone API (port 47332) with the
token, so the hub knows the PC is on even if Windows' firewall drops its pings, and
follows the PC to a new address. The hub's address is learned from its requests (or
set HUB_ADDRESS in keys/env).

Only addresses on the home network are answered. The paired hub is saved in
memory/room_hub.json; delete that file to pair a new one. Windows asks once
whether Python may use the network: choose Allow (private networks)."""
import ipaddress
import json
import os
import secrets
import socket
import threading
import http.server
import time
import urllib.request

import config

# Only where he is: everything still runs here on the PC (open apps, lights, Claude...). An earlier
# wording ("not at the PC") made the model say it couldn't reach his computer.
HUB_NOTE = ("[He said this to the room speaker (the Pi hub), so he may not be looking at the PC screen. You're "
            "still on his PC with all your tools: do what he asks as usual. Your reply is spoken on the room "
            "speaker: keep it short. Volume with no device named means the Pi's: device=pi.]\n")
HUB_EXCLUDE = ("shut_down",)  # "turn off" in the room shouldn't switch the PC Klaus off
# What the hub needs when the PC is off (brains, voice, Govee light, calendar, Gmail, Telegram): never the paid Claude key.
FREE_KEYS = ("GROQ_API_KEY", "CEREBRAS_API_KEY", "GEMINI_API_KEY", "MISTRAL_API_KEY", "GITHUB_MODELS_TOKEN",
             "OPENROUTER_API_KEY", "GOVEE_API_KEY", "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "CALENDAR_ICS_URLS",
             "CANVAS_CALENDAR_FEED", "ICLOUD_USERNAME", "ICLOUD_APP_PASSWORD",
             "TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_IDS",
             "FISH_API_KEY")   # his voice (the free Fish model): without it the hub speaks with espeak
MAX_BODY = 20_000
HEARTBEAT_EVERY = 15
HUB_PHONE_PORT = 47332
seen_at = 0.0   # when the hub last answered us
_server = None
_lock = threading.Lock()


def port() -> int:
    return int(getattr(config, "HUB_PORT", 47330))


def _path():
    return os.path.join(config.MEMORY_DIR, "room_hub.json")


def _load() -> dict:
    try:
        with open(_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(data: dict):
    os.makedirs(config.MEMORY_DIR, exist_ok=True)
    with open(_path(), "w", encoding="utf-8") as f:
        json.dump(data, f)


def is_home_address(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a.is_link_local


def free_keys() -> dict:
    out = {}
    for k in FREE_KEYS:
        v = getattr(config, k, None)
        if v:
            out[k] = " ".join(v) if isinstance(v, (list, tuple)) else str(v)
    return out


def facts() -> list:
    """What Klaus knows about him, so the hub can use it while the PC is off."""
    try:
        from brain import memory
        return memory.load_facts()[-300:]
    except Exception:
        return []


def pair(hub_id: str, name: str = "") -> dict:
    """Pair a hub: the first one is trusted; after that only the same hub gets its token back."""
    hub_id = str(hub_id or "")[:100]
    if not hub_id:
        return {}
    with _lock:
        saved = _load()
        if saved.get("id") and saved["id"] != hub_id:
            return {}
        if not saved.get("token"):
            saved = {"id": hub_id, "name": str(name)[:60], "token": secrets.token_urlsafe(24)}
            _save(saved)
            print(f"[hub] paired with the room hub '{saved['name'] or hub_id}'")
    return {"token": saved["token"], "keys": free_keys(), "facts": facts()}


def remember_hub(ip: str):
    """Keep the paired hub's address (from its requests) so the heartbeat knows where to go."""
    with _lock:
        saved = _load()
        if saved.get("token") and ip and saved.get("hub") != ip:
            saved["hub"] = ip
            _save(saved)


def hub_address() -> str:
    return os.getenv("HUB_ADDRESS") or str(getattr(config, "HUB_ADDRESS", "") or "") or _load().get("hub", "")


def heartbeat_once() -> bool:
    """Tell the hub we're on. True if it heard us."""
    global seen_at
    saved, hub = _load(), hub_address()
    if not (saved.get("token") and hub):
        return False
    req = urllib.request.Request(f"http://{hub}:{HUB_PHONE_PORT}/pc-alive", data=json.dumps({"port": port()}).encode(),
                                 headers={"X-Hub-Token": saved["token"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            if r.status == 200:
                seen_at = time.time()
            return r.status == 200
    except (OSError, ValueError):
        return False


def hub_volume(args: dict):
    """Change the Pi's own speaker volume ("turn the pi down", said to the PC). Its reply, or None."""
    saved, hub = _load(), hub_address()
    if not (saved.get("token") and hub):
        return None
    req = urllib.request.Request(f"http://{hub}:{HUB_PHONE_PORT}/volume", data=json.dumps(args).encode(),
                                 headers={"X-Hub-Token": saved["token"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read()).get("reply") or None
    except (OSError, ValueError):
        return None


def _heartbeat():
    was = None
    while True:
        ok = heartbeat_once()
        if ok != was and hub_address():
            print(f"[hub] heartbeat to the room hub at {hub_address()}: " + ("ok" if ok else "no answer"))
            was = ok
        time.sleep(HEARTBEAT_EVERY)


def token_ok(token: str) -> bool:
    saved = _load().get("token")
    return bool(saved and token and secrets.compare_digest(str(saved), str(token)))


def speak(text: str):
    """(int16 pcm bytes, rate) in Klaus's offline voice (Kokoro + the effect), or None."""
    try:
        from audio import tts
        got = tts._synth_local(text)
        if not got:
            return None
        audio, rate = got
        import numpy as np
        return np.asarray(audio, dtype=np.int16).tobytes(), int(rate)
    except Exception as e:
        print(f"[hub] couldn't make the voice for the room hub: {type(e).__name__}: {e}")
        return None


MAX_AUDIO = 16000 * 2 * 30   # 30 s of the hub's 16 kHz mono audio


def hear(pcm: bytes, short: bool = False):
    """Text from the hub's audio, or None if the PC's speech model can't. short: a word or two
    said alone (is it his name?), heard without the word hints so noise doesn't turn into "Klaus"."""
    try:
        import numpy as np
        from audio import stt
        audio = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        return stt.transcribe(audio, hints=not short)
    except Exception as e:
        print(f"[hub] couldn't hear the room hub's audio: {type(e).__name__}: {e}")
        return None


def ask(text: str) -> str:
    from brain import llm
    print(f"You (room hub): {text}")
    try:
        import ui_events
        ui_events.emit("you", f"(room) {text}")
    except Exception:
        pass
    reply = " ".join(llm.think_stream(text, note=HUB_NOTE, exclude_tools=HUB_EXCLUDE, device="hub")).strip()
    print(f"Klaus (room hub): {reply}")
    return reply


class _Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _home(self) -> bool:
        if is_home_address(self.client_address[0]):
            return True
        self.send_error(403)
        return False

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return None

    def do_GET(self):
        if not self._home():
            return
        if self.path.partition("?")[0] == "/ping":
            return self._send({"jarvis": True})
        self.send_error(404)

    def do_POST(self):
        if not self._home():
            return
        if self.path.partition("?")[0] == "/transcribe":
            return self._transcribe()
        data = self._body()
        if not isinstance(data, dict):
            return self.send_error(400)
        path = self.path.partition("?")[0]
        if path == "/pair":
            got = pair(data.get("id"), data.get("name", ""))
            if got:
                remember_hub(self.client_address[0])
            return self._send(got) if got else self._send({"error": "another hub is paired"}, 403)
        if not token_ok(self.headers.get("X-Hub-Token", "")):
            return self._send({"error": "not paired"}, 401)
        remember_hub(self.client_address[0])
        if path == "/keys":
            return self._send({"keys": free_keys(), "facts": facts()})
        if path == "/speak":  # his voice for the hub's speaker: the PC makes it in a moment, the Pi 4 takes seconds
            text = str(data.get("text", "")).strip()[:2000]
            got = speak(text) if text else None
            if not got:
                return self._send({"error": "no voice"}, 503)
            pcm, rate = got
            self.send_response(200)
            self.send_header("Content-Type", "audio/L16")
            self.send_header("X-Rate", str(rate))
            self.send_header("Content-Length", str(len(pcm)))
            self.end_headers()
            self.wfile.write(pcm)
            return
        if path == "/stats":  # the hub's Stats page shows PC requests too
            import stats_log
            from brain import usage
            return self._send({"entries": stats_log.load(usage.requests_path(), 30)})
        if path == "/ask":
            text = str(data.get("text", "")).strip()[:2000]
            if not text:
                return self._send({"reply": ""})
            try:
                from audio import echo
                if echo.is_echo(text):
                    # The hub's mic heard the PC saying something ("I've updated myself to v...") as his words.
                    print(f"[hub] ignored (Klaus's own voice from the PC speaker): {text}")
                    return self._send({"reply": "", "ignored": True})
                return self._send({"reply": ask(text) or "Done."})
            except Exception as e:
                print(f"[hub] couldn't answer the room hub: {type(e).__name__}: {e}")
                return self._send({"error": str(e)[:200]}, 500)
        self.send_error(404)

    def _transcribe(self):
        """The hub's recording (16 kHz mono int16), heard by the PC's Whisper: far better than the Pi's tiny one."""
        if not token_ok(self.headers.get("X-Hub-Token", "")):
            return self._send({"error": "not paired"}, 401)
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_AUDIO:
            return self._send({"error": "bad length"}, 400)
        pcm = self.rfile.read(n)
        short = "short=1" in self.path.partition("?")[2]
        text = hear(pcm, short)
        if text is None:
            return self._send({"error": "no speech model"}, 503)
        return self._send({"text": text})

    def log_message(self, *a):
        pass


def _discovery():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("", port() + 1))
    except OSError as e:
        print(f"[hub] couldn't listen for the room hub on UDP {port() + 1}: {e}")
        return
    while True:
        try:
            data, addr = s.recvfrom(256)
            if data.strip() == b"JARVIS_HUB?" and is_home_address(addr[0]):
                s.sendto(f"JARVIS_PC {port()}".encode(), addr)
                remember_hub(addr[0])  # the hub looking for us: now the heartbeat knows where it is
        except OSError:
            pass


def start():
    """Listen for the room hub on the home network."""
    global _server
    if _server is not None or not getattr(config, "ROOM_HUB", True):
        return
    try:
        _server = http.server.ThreadingHTTPServer(("0.0.0.0", port()), _Handler)
    except OSError as e:
        print(f"[hub] couldn't listen on port {port()} for the room hub: {e}")
        return
    threading.Thread(target=_server.serve_forever, daemon=True, name="room-hub").start()
    threading.Thread(target=_discovery, daemon=True, name="room-hub-find").start()
    threading.Thread(target=_heartbeat, daemon=True, name="room-hub-heartbeat").start()
    print(f"[hub] listening for the room hub on port {port()}"
          + (" (paired)" if _load().get("token") else " (not paired yet)"))
