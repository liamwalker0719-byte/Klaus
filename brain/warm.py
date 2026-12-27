"""Keeps the local model loaded, so an answer never waits for it to load.

Ollama drops a model from the graphics card after 5 idle minutes, and loading it again takes from 3 s to
over a minute. A question that gave up after 60 s also cancelled the load, so the next one started from
nothing. This asks Ollama to load it when Klaus starts, then renews it before the 5 minutes are up.
In game mode it stops renewing, so the card's memory goes back to the game."""
import re
import threading
import time

import requests

import config

RENEW_EVERY = 240      # seconds; Ollama's own limit is 5 minutes, and any chat request sets it back to that
KEEP_ALIVE = "10m"
LOAD_TIMEOUT = 300     # far longer than a chat waits: this request must never cancel the load itself
_started = False
_poke = threading.Event()


def url() -> str:
    return re.sub(r"/v1/.*$", "", config.OLLAMA_URL).rstrip("/") + "/api/generate"


def renew() -> bool:
    """Load the model, or keep it loaded. True if Ollama has it ready."""
    model = (config.OLLAMA_MODELS or [""])[0]
    if not model:
        return False
    t = time.perf_counter()
    try:   # no prompt: Ollama only loads the model
        ok = requests.post(url(), json={"model": model, "keep_alive": KEEP_ALIVE},
                           timeout=(2, LOAD_TIMEOUT)).status_code == 200
    except requests.RequestException:
        return False   # Ollama isn't running: the brain says so when he's asked something
    took = time.perf_counter() - t
    if ok and took > 1:
        print(f"[brain] {model} loaded in {took:.0f}s")
    return ok


def poke():
    """Load it again now (a request just timed out)."""
    _poke.set()


def _loop():
    from skills import modes
    last = None
    while True:
        if modes.game_on():
            last = None        # load it again as soon as the game is over
        elif last is None or _poke.is_set() or time.monotonic() - last >= RENEW_EVERY:
            _poke.clear()
            renew()
            last = time.monotonic()
        _poke.wait(10)
        if modes.game_on():
            _poke.clear()


def start():
    global _started
    if _started or not getattr(config, "OLLAMA_KEEP_WARM", True) or "ollama" not in config.BRAIN_ORDER:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="keep-model-warm").start()
