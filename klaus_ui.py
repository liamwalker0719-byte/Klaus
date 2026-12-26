"""KLAUS's animated core (ui/klaus.html) driven by what the voice loop is doing.

The voice loop already reports its state through ui_events ("idle", "listening",
"thinking", "speaking"). This file keeps the latest one and serves the page plus a
live stream of states on this PC only:

    http://localhost:47400/          the animated core
    http://localhost:47400/events    the state stream (Server-Sent Events)
    http://localhost:47400/state     the current state, as plain text
    http://localhost:47400/dashboard/today|due|alert   the Rainmeter widget's text (dashboard.py)

The page connects to /events and calls its own setState(), so the core pulses cyan
while Klaus listens or speaks and the particles speed up while he thinks. Opening
the HTML file directly (not through this server) still works as a preview with the
state buttons.

Around the core, the page shows the day and telemetry (GET /api/status, ui_status.py) and its
buttons and text box say things to Klaus (POST /api/do).

The window opens when he says "Klaus, open up", and only once: said again, it brings that
window forward. Settings in config.py: KLAUS_UI (on/off), KLAUS_UI_PORT, KLAUS_UI_OPEN (also
open it every time Klaus starts; off).
"""
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
import ui_events
import ui_status

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "klaus.html")
# The voice loop's states -> the names the page knows.
STATES = {"idle": "standby", "off": "standby", "listening": "listening",
          "thinking": "thinking", "speaking": "speaking"}

_state = "standby"
_changed = threading.Condition()
_version = 0
_server = None


def _on_event(kind, text=""):
    global _state, _version
    if kind != "status":
        return
    new = STATES.get(str(text).lower())
    if not new:
        return
    with _changed:
        _state = new
        _version += 1
        _changed.notify_all()


ui_events.on(_on_event)   # subscribe at import, so no state change is missed before start()


def state() -> str:
    return _state


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):   # keep the console quiet
        pass

    def _send(self, code, body: bytes, kind="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _from_the_page(self) -> bool:
        """Only this PC's own page: another website open in the browser must not read his day or
        give Klaus orders. (Host: no DNS tricks. X-Klaus: a header other sites aren't let send.)"""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("localhost", "127.0.0.1") and self.headers.get("X-Klaus") == "1"

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(n, 5000))
        if self.path != "/api/do":
            return self._send(404, b"not found")
        if not self._from_the_page():
            return self._send(403, b"not allowed")
        try:
            done = ui_status.do(dict(json.loads(raw or b"{}")))
        except (ValueError, TypeError):
            done = {"ok": False}
        self._send(200 if done["ok"] else 400, json.dumps(done).encode(), "application/json")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html", "/klaus.html"):
            try:
                with open(PAGE, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                self._send(404, b"ui/klaus.html is missing")
        elif path == "/state":
            self._send(200, _state.encode())
        elif path == "/api/status":
            if self._from_the_page():
                self._send(200, json.dumps(ui_status.snapshot(), default=str).encode(), "application/json")
            else:
                self._send(403, b"not allowed")
        elif path == "/events":
            self._stream()
        elif path.startswith("/dashboard"):
            self._dashboard(path)
        else:
            self._send(404, b"not found")

    def _dashboard(self, path):
        """The Rainmeter widget's text (dashboard.py)."""
        import dashboard
        if "refresh" in self.path:
            dashboard.refresh()
        parts = {"/dashboard/today": dashboard.today_text, "/dashboard/due": dashboard.due_text,
                 "/dashboard/alert": dashboard.alert_text}
        try:
            if path in ("/dashboard.json", "/dashboard"):
                body = json.dumps(dashboard.as_json(), default=str).encode()
                self._send(200, body, "application/json")
            elif path in parts:
                self._send(200, parts[path]().encode("utf-8"))
            else:
                self._send(404, b"not found")
        except Exception as e:   # the widget shows this instead of going blank
            self._send(200, "Couldn't update ({})".format(type(e).__name__).encode())

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        seen = -1
        try:
            while True:
                with _changed:
                    if seen == _version:
                        _changed.wait(timeout=15)
                    current, version = _state, _version
                if version != seen:
                    self.wfile.write(f"data: {current}\n\n".encode())
                    seen = version
                else:
                    self.wfile.write(b": still here\n\n")   # keeps the connection open
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass   # the window was closed


def url() -> str:
    port = _server.server_address[1] if _server else getattr(config, "KLAUS_UI_PORT", 47400)
    return f"http://localhost:{port}/"


def start(port=None, open_window=None):
    """Serve the page (only to this PC) and, if KLAUS_UI_OPEN, open it in its own window."""
    global _server
    if _server or not getattr(config, "KLAUS_UI", True):
        return _server
    port = getattr(config, "KLAUS_UI_PORT", 47400) if port is None else port
    _server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    _server.daemon_threads = True
    threading.Thread(target=_server.serve_forever, name="klaus-ui", daemon=True).start()
    print(f"[ui] KLAUS core at {url()}")
    if getattr(config, "KLAUS_UI_OPEN", False) if open_window is None else open_window:
        _open(url())
    return _server


def open_window():
    """For "Klaus, open up": start the server if needed, then show the window, never a second one."""
    global _opened_at
    if not getattr(config, "KLAUS_UI", True):
        return "The interface is turned off (KLAUS_UI in config.py)."
    if _server is None:
        start(open_window=False)
    if _bring_forward():
        return "Here you go, sir."
    if time.monotonic() - _opened_at < OPENING_SECONDS:   # asked twice while it's still loading
        return "It's on its way, sir."
    _opened_at = time.monotonic()
    _open(url())
    return "Opened the interface."


TITLE = "KLAUS \u00b7"      # how the page's title starts
OPENING_SECONDS = 8
_opened_at = -1000.0


def _bring_forward() -> bool:
    """True if the page was already open in a window (now in front)."""
    if sys.platform != "win32":
        return False
    try:
        from skills import pc_control
        found = [w for w in pc_control._windows() if w["exe"] in pc_control.BROWSER_EXES and TITLE in w["title"]]
        if found:
            pc_control._raise(found[0]["hwnd"])   # Windows may only flash it on the taskbar: still not a second one
        return bool(found)
    except Exception as e:
        print(f"[ui] couldn't look for the open window: {e}")
        return False


def stop():
    global _server
    if _server:
        _server.shutdown()
        _server.server_close()
        _server = None


def _open(link):
    """A frameless Edge window on Windows (press F11 for full screen), else the default browser."""
    if sys.platform == "win32":
        try:
            subprocess.Popen(["cmd", "/c", "start", "", "msedge", f"--app={link}"],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        except OSError:
            pass
    webbrowser.open(link)
