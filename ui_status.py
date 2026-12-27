"""What the KLAUS page (ui/klaus.html) shows around the core: the day, what was said, and telemetry.

snapshot() is read every couple of seconds while the page is on screen, so it never waits on the
network: the calendar and Canvas are fetched in the background and shown when they arrive."""
import os
import subprocess
import threading
import time
from collections import deque
from datetime import datetime

import config
import ui_events

try:
    import psutil
except ImportError:   # telemetry shows a dash instead
    psutil = None

STARTED = time.time()
_said = deque(maxlen=8)   # [who, text]: the last few lines of the conversation
_lock = threading.Lock()
_cache = {}


def _on_event(kind, text=""):
    if kind not in ("you", "jarvis") or not str(text).strip():
        return
    who = "you" if kind == "you" else "klaus"
    with _lock:
        if who == "klaus" and _said and _said[-1][0] == "klaus":   # he speaks sentence by sentence
            _said[-1][1] = (_said[-1][1] + " " + str(text).strip())[-600:]
        else:
            _said.append([who, str(text).strip()[:600]])


ui_events.on(_on_event)


def _every(name, seconds, make):
    """make()'s value, made again only when it's older than `seconds`. None if it failed."""
    hit = _cache.get(name)
    if hit and time.time() - hit[0] < seconds:
        return hit[1]
    try:
        value = make()
    except Exception:
        value = None
    _cache[name] = (time.time(), value)
    return value


def _gpu():
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {}   # no console window
    out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3, **flags).stdout
    load, used, total, temp = (float(x) for x in out.splitlines()[0].split(","))
    return {"load": round(load), "mem_used_gb": round(used / 1024, 1), "mem_total_gb": round(total / 1024, 1),
            "temp_c": round(temp)}


_cpu_was = None


def _cpu():
    """Percent busy since the last look. (psutil.cpu_percent counts per thread, and each request to the
    page's server is a new thread: it always said 0.)"""
    global _cpu_was
    t = psutil.cpu_times()
    now = (sum(t[:3]) if os.name == "nt" else sum(t), t.idle)   # Windows: interrupt/dpc are inside system
    was, _cpu_was = _cpu_was, now
    if was is None or now[0] <= was[0]:
        return 0
    return round(max(0.0, min(100.0, 100 * (1 - (now[1] - was[1]) / (now[0] - was[0])))))


def _pc():
    if psutil is None:
        return None
    mem, disk = psutil.virtual_memory(), psutil.disk_usage(os.path.abspath(os.sep))
    return {"cpu": _cpu(), "mem_used_gb": round((mem.total - mem.available) / 2**30, 1),
            "mem_total_gb": round(mem.total / 2**30, 1), "disk_free_gb": round(disk.free / 1e9)}


_fetching = threading.Lock()


def _day():
    """Classes, what's due and cancellations. None until the first fetch is back."""
    hit = _cache.get("day")
    if (not hit or time.time() - hit[0] > 120) and _fetching.acquire(blocking=False):
        def fetch():
            try:
                import dashboard
                _cache["day"] = (time.time(), dashboard.as_json())
            except Exception as e:
                print(f"[ui] couldn't read the day: {type(e).__name__}: {e}")
                _cache["day"] = (time.time(), {"error": "Couldn't update"})
            finally:
                _fetching.release()
        threading.Thread(target=fetch, daemon=True, name="ui-day").start()
    return hit[1] if hit else None


def _coming_up():
    """Timers and alarms, then the next reminders: [{"label", "left" seconds}]."""
    from skills import reminders, timers
    now = time.time()
    with timers._lock:
        rows = [{"label": t["label"], "left": int(t["due"] - now)} for t in timers._timers.values()]
    for r in reminders._load():
        rows.append({"label": r["text"], "left": int(datetime.fromisoformat(r["due"]).timestamp() - now)})
    return sorted((r for r in rows if r["left"] >= 0), key=lambda r: r["left"])[:5]


def _use():
    """Today's requests: how many, how fast, how many needed no paid brain."""
    import stats_log
    from brain import usage
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    s = stats_log.summarize([e for e in stats_log.load(usage.requests_path(), 1) if e["t"] >= midnight])
    return {"requests": s["requests"], "median_ms": s["median_ms"], "tokens": s["tokens"], "free_pct": s["free_pct"]}


def _pi():
    import room_hub
    seen = getattr(room_hub, "seen_at", 0)
    return {"paired": bool(room_hub.hub_address()),
            "connected": bool(seen) and time.time() - seen < 3 * room_hub.HEARTBEAT_EVERY}


def _printer():
    import bambu
    return bambu.snapshot()


def snapshot() -> dict:
    with _lock:
        said = [list(x) for x in _said]
    return {"up_s": int(time.time() - STARTED), "mic": bool(getattr(config, "PC_MIC", True)),
            "model": (getattr(config, "OLLAMA_MODELS", None) or [""])[0], "said": said,
            "pc": _every("pc", 1.5, _pc), "gpu": _every("gpu", 2, _gpu), "pi": _every("pi", 2, _pi),
            "printer": _every("printer", 2, _printer),
            "use": _every("use", 10, _use), "next": _every("next", 1, _coming_up) or [], "day": _day()}


def do(data: dict) -> dict:
    """A button or a typed line on the page: the same as saying it. {"say": text} or {"action": stop | talk}."""
    say = str(data.get("say") or "").strip()[:500]
    if say:
        ui_events.inbox.put(("text", say))
        return {"ok": True}
    action = data.get("action")
    if action == "talk":
        ui_events.inbox.put(("talk", None))
        return {"ok": True}
    if action == "stop":   # what he's saying, or the long job he's in
        import sys
        ui_events.stop_speaking.set()
        ui_events.cancel.set()
        tts = sys.modules.get("audio.tts")
        if tts:
            tts.stop()
        return {"ok": True}
    return {"ok": False}
