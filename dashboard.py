"""What the Rainmeter desktop widget shows (rainmeter/Klaus): today's classes, what's due on
Canvas, and a clear alert when a class is cancelled.

klaus_ui.py serves it while Klaus runs, as plain text for Rainmeter's WebParser:
    http://localhost:47400/dashboard/today   today's classes and events, one per line
    http://localhost:47400/dashboard/due     Canvas work due in the next 7 days, one per line
    http://localhost:47400/dashboard/alert   one line if a class today or tomorrow is cancelled, else empty
    http://localhost:47400/dashboard.json    all of it, for anything else

Reads the same calendar links as Klaus (CALENDAR_ICS_URLS: Google's secret iCal address) and
the Canvas calendar feed (CANVAS_CALENDAR_FEED). Each part is cached a few minutes, and an error
shows as a short line instead of breaking the widget.
"""
import re
import threading
import time
from datetime import datetime, timedelta

import config

CACHE_SECONDS = 300
DUE_DAYS = 7
MAX_LINES = 8
CANCELLED = re.compile(r"\b(cancel+ed|no class|class cancel+ed)\b", re.I)

_cache = {}
_lock = threading.Lock()


def _cached(name, make):
    with _lock:
        hit = _cache.get(name)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        value = make()
    except Exception as e:   # never break the widget: show why instead
        print(f"[dashboard] {name}: {type(e).__name__}: {e}")
        value = {"error": _why(e)}
    with _lock:
        _cache[name] = (time.time(), value)
    return value


def _why(e):
    text = str(e)
    if text.startswith("No calendar"):
        return "Calendar not connected"
    if text.startswith("Canvas not connected"):
        return "Canvas not connected"
    if "packages missing" in text:
        return "Calendar packages missing"
    return "Couldn't update (" + type(e).__name__ + ")"


def _time(dt):
    return (dt.strftime("%I:%M %p").lstrip("0")).replace(":00 ", " ")


def events(start, end):
    """[{"start", "end", "title", "where", "all_day", "cancelled"}] from his calendars, sorted."""
    from skills import calendar_events as cal
    if not config.CALENDAR_ICS_URLS and not cal._icloud_signed_in():
        raise RuntimeError("No calendar: add CALENDAR_ICS_URLS to .env")
    if cal.icalendar is None:
        raise RuntimeError("calendar packages missing: pip install icalendar recurring-ical-events")
    out, seen = [], set()
    for _, calendar in cal._sources(start, end):
        for ev in cal.recurring_ical_events.of(calendar).between(start, end):
            begin = ev.get("DTSTART").dt
            finish = ev.get("DTEND").dt if ev.get("DTEND") else begin
            title = str(ev.get("SUMMARY", "(no title)"))
            if (title, str(begin)) in seen:
                continue
            seen.add((title, str(begin)))
            status = str(ev.get("STATUS", "") or "").upper()
            out.append({"start": cal._local(begin), "end": cal._local(finish), "title": title,
                        "where": str(ev.get("LOCATION", "") or ""), "all_day": not isinstance(begin, datetime),
                        "cancelled": status == "CANCELLED" or bool(CANCELLED.search(title))})
    return sorted(out, key=lambda e: (e["start"], not e["all_day"]))


def _day(now=None):
    now = now or datetime.now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def today(now=None):
    """Today's events: [{"time", "title", "where", "done", "cancelled"}]."""
    now = now or datetime.now()
    start, end = _day(now)
    rows = []
    for e in events(start, end):
        if e["all_day"]:
            continue   # Canvas deadlines and the like: they're in "due"
        rows.append({"time": _time(e["start"]), "title": re.sub(CANCELLED, "", e["title"]).strip(" -:()") or e["title"],
                     "where": e["where"], "done": e["end"] <= now, "cancelled": e["cancelled"]})
    return rows


def due(now=None, days=DUE_DAYS):
    """Canvas work due soon: [{"when", "title", "course"}]."""
    from skills import canvas
    if not (canvas.feed_url() or canvas.base_url()):
        raise RuntimeError("Canvas not connected: add CANVAS_CALENDAR_FEED to .env")
    now = now or datetime.now()
    rows = []
    for dt, name, course in canvas.due_list(days):
        if dt.date() == now.date():
            when = "Today " + _time(dt)
        elif dt.date() == now.date() + timedelta(days=1):
            when = "Tmrw " + _time(dt)
        else:
            when = dt.strftime("%a %b ") + str(dt.day)
        rows.append({"when": when, "title": name, "course": _short(course)})
    return rows


def _short(course):
    """"MECE 2320U Thermodynamics (Fall 2026)" -> "MECE 2320U": the course code is enough on a widget."""
    m = re.match(r"\s*([A-Z]{2,5}\s?-?\d{3,4}[A-Z]?)\b", course or "")
    return m.group(1) if m else (course or "")[:18]


def alerts(now=None):
    """Cancelled classes today or tomorrow, as short lines."""
    now = now or datetime.now()
    start, _ = _day(now)
    out = []
    for e in events(start, start + timedelta(days=2)):
        if e["cancelled"] and e["end"] > now:
            day = "today" if e["start"].date() == now.date() else "tomorrow"
            title = re.sub(CANCELLED, "", e["title"]).strip(" -:()") or e["title"]
            out.append("{} {} {} is cancelled".format(title, day, _time(e["start"])))
    return out


# ---------- the text Rainmeter reads ----------

def today_text(now=None):
    rows = _cached("today", lambda: today(now))
    if isinstance(rows, dict):
        return rows["error"]
    if not rows:
        return "No classes today"
    lines = []
    for r in rows[:MAX_LINES]:
        mark = "x " if r["cancelled"] else ("- " if r["done"] else "")
        lines.append("{:<9}{}{}".format(r["time"], mark, r["title"]))
    return "\n".join(lines)


def due_text(now=None):
    rows = _cached("due", lambda: due(now))
    if isinstance(rows, dict):
        return rows["error"]
    if not rows:
        return "Nothing due this week"
    return "\n".join("{:<16}{}{}".format(r["when"], r["title"][:30], "  " + r["course"] if r["course"] else "")
                     for r in rows[:MAX_LINES])


def alert_text(now=None):
    rows = _cached("alerts", lambda: alerts(now))
    if isinstance(rows, dict):
        return ""
    return "  |  ".join(rows)


def as_json():
    return {"today": _cached("today", today), "due": _cached("due", due), "alerts": _cached("alerts", alerts),
            "updated": datetime.now().isoformat(timespec="seconds")}


def refresh():
    with _lock:
        _cache.clear()
