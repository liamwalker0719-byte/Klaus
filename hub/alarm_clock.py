"""Klaus's wake-up alarm, on the room hub (the Pi), so it rings even while the PC sleeps.

Set it by voice. It's saved (~/.jarvis-hub/alarm.json) and kept until you change it:
  "set my alarm for 7:30"              "wake me up at 6:45 on weekdays"
  "alarm at 8 on Monday and Friday"    "move my alarm to 7"
  "turn off my alarm" / "turn my alarm back on"      "when is my alarm?"
  "no alarm on weekends"  (takes those days off)      "no alarm tomorrow"  (skips one day)
  "set my alarm for 6 tomorrow" / "for 7 this week" / "this weekend"   (just those days, once)
  "set my alarm for 10 on the weekend"  (weekends at 10; the weekday time stays as it was)
  "cancel my alarm for Friday" / "for this week" / "for the weekend"  (skips just those)

When it rings it chimes and says "Rise and shine, sir." again and again until you say the
catchphrase, "real eyes, realize, real lies". Then it tells you your day: the weather, your
classes in order, and what's due in each.

Manual off: a push button on the Pi. One leg to GPIO17 (pin 11), the other to ground (pin 9).
It stops the alarm with no briefing. Another pin: HUB_ALARM_BUTTON_PIN in ~/.jarvis-hub/keys.env.

Standard library only (gpiozero, for the button, is optional). Python 3.8.
"""
import difflib
import json
import os
import re
from datetime import datetime, timedelta

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
EVERY_DAY, WEEKDAYS, WEEKENDS = list(range(7)), list(range(5)), [5, 6]
DEFAULT = {"time": "07:00", "days": EVERY_DAY, "on": False, "last": "",
           "at": {},     # weekday ("0"-"6"): its own time, when it differs from "time"
           "once": {},   # date ("2026-12-08"): a one-off alarm that day
           "skip": []}   # dates with no alarm
CATCHPHRASE = "real eyes, realize, real lies"
_CATCH = re.sub(r"[^a-z]", "", CATCHPHRASE)
RING_LINE = "Rise and shine, sir."
LISTEN_SECONDS = 8       # how long it listens for the catchphrase between "Rise and shine"s
MAX_MINUTES = 30         # gives up after this long (asleep, or not home)
LATE_MINUTES = 10        # still rings if the hub was restarting at the alarm time

_WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
              "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
              "fourty": 40, "forty five": 45, "fifty": 50}


# ---------- settings ----------

def load(path):
    try:
        with open(path) as f:
            s = json.load(f)
        s = dict(DEFAULT, **{k: v for k, v in s.items() if k in DEFAULT})
    except (OSError, ValueError, TypeError, AttributeError):
        s = dict(DEFAULT)
    s["at"], s["once"], s["skip"] = dict(s["at"] or {}), dict(s["once"] or {}), list(s["skip"] or [])
    return s


def save(path, s):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, path)


def say_time(hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return "{}:{:02d} {}".format(h % 12 or 12, m, "AM" if h < 12 else "PM").replace(":00 ", " ")


def say_days(days):
    days = sorted(set(days))
    if days == EVERY_DAY:
        return "every day"
    if days == WEEKDAYS:
        return "on weekdays"
    if days == WEEKENDS:
        return "on weekends"
    names = [DAYS[d].title() for d in days]
    return "on " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1])


def time_on(s, day):
    """The recurring alarm time on a weekday (0 = Monday)."""
    return (s.get("at") or {}).get(str(day), s["time"])


def _recurring(s):
    groups = {}
    for d in sorted(set(s["days"])):
        groups.setdefault(time_on(s, d), []).append(d)
    parts = ["{} {}".format(say_time(t), say_days(ds)) for t, ds in sorted(groups.items(), key=lambda kv: kv[1][0])]
    return " and ".join(parts) if parts else "no days"


def say_date(iso, today=None):
    today = today or datetime.now().date()
    d = datetime.strptime(iso, "%Y-%m-%d").date()
    if d == today:
        return "today"
    if d == today + timedelta(days=1):
        return "tomorrow"
    return DAYS[d.weekday()].title() if 0 < (d - today).days < 7 else "{} the {}".format(DAYS[d.weekday()].title(), d.day)


def describe(s, today=None):
    text = _recurring(s)
    once = sorted((s.get("once") or {}).items())
    if once:
        text += ", plus " + " and ".join("{} {}".format(say_time(t), say_date(d, today)) for d, t in once)
    skip = sorted(s.get("skip") or [])
    if skip:
        text += ", skipping " + " and ".join(say_date(d, today) for d in skip)
    return text


# ---------- understanding what he said ----------

def _clean(text):
    t = (text or "").lower().replace("a.m.", "am").replace("p.m.", "pm").replace("o'clock", "")
    t = re.sub(r"[^a-z0-9:\s']", " ", t)
    for words, n in sorted(_WORD_NUMS.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(r"\b" + words + r"\b", str(n), t)
    t = re.sub(r"\b(\d{1,2}) (\d)\b", lambda m: "{} {:02d}".format(m.group(1), int(m.group(2))), t)  # "7 05"
    t = re.sub(r"\bhalf past (\d{1,2})\b", r"\1:30", t)
    t = re.sub(r"\bquarter past (\d{1,2})\b", r"\1:15", t)
    t = re.sub(r"\bquarter to (\d{1,2})\b", lambda m: "{}:45".format((int(m.group(1)) - 1) or 12), t)
    t = re.sub(r"\bnoon\b", "12:00 pm", t)
    t = re.sub(r"\bmidnight\b", "12:00 am", t)
    return re.sub(r"\s+", " ", t).strip()


def parse_time(t):
    """(hour, minute) in 24-hour time from cleaned text, or None. No am/pm means morning (it's a
    wake-up alarm), except 12 (noon) and 13-23."""
    m = re.search(r"\b(\d{1,2})(?:[:.](\d{2})|\s(\d{2}))?\s?(am|pm)?\b", t)
    if not m:
        return None
    h, mins, ampm = int(m.group(1)), int(m.group(2) or m.group(3) or 0), m.group(4)
    if ampm == "pm" and h < 12:
        h += 12
    elif ampm == "am" and h == 12:
        h = 0
    if h > 23 or mins > 59:
        return None
    return h, mins


def parse_days(t):
    """The days named in cleaned text, or None."""
    if re.search(r"\b(every ?day|daily|each day|all week|seven days)\b", t):
        return list(EVERY_DAY)
    if re.search(r"\b(weekdays?|week days|school days|work days|monday to friday|mondays? (?:through|thru|to) fridays?)\b", t):
        return list(WEEKDAYS)
    if re.search(r"\bweekends?\b", t):
        return list(WEEKENDS)
    found = [i for i, d in enumerate(DAYS) if re.search(r"\b" + d + r"s?\b", t)]
    return found or None


def _span(t):
    """"tomorrow", "week" (the rest of this week) or "weekend" (the coming one), or None."""
    if re.search(r"\btomorrow\b", t):
        return "tomorrow"
    if re.search(r"\b(?:this|the|for the) weekend\b", t) and not re.search(r"\bweekends\b|\bevery\b", t):
        return "weekend"
    if re.search(r"\b(?:this|the rest of the) week\b(?! ?days?)", t):
        return "week"
    return None


def _one_day(t):
    """The weekday of "Friday" said once ("cancel my alarm for Friday"); None for "Fridays" or "every Friday"."""
    if re.search(r"\bevery\b|\beach\b", t):
        return None
    found = [i for i, d in enumerate(DAYS) if re.search(r"\b" + d + r"\b", t)]
    return found[0] if len(found) == 1 else None


def dates_for(span, now=None):
    """The dates (ISO) a span covers, from now on."""
    now = now or datetime.now()
    today = now.date()
    if span == "tomorrow":
        return [(today + timedelta(days=1)).isoformat()]
    if span in DAYS:   # the next one (today, if it's that day)
        ahead = (DAYS.index(span) - today.weekday()) % 7
        return [(today + timedelta(days=ahead)).isoformat()]
    if span == "weekend":
        sat = today + timedelta(days=(5 - today.weekday()) % 7) if today.weekday() != 6 else today
        return [d.isoformat() for d in (sat, sat + timedelta(days=1)) if d >= today]
    end = today + timedelta(days=6 - today.weekday())   # "this week": through Sunday
    if today.weekday() == 6:
        end = today + timedelta(days=7)                  # said on Sunday: the coming week
    return [(today + timedelta(days=i)).isoformat() for i in range(1, (end - today).days + 1)]


def _span_words(span, dates, today=None):
    if span == "week":
        return "each day for the rest of this week"
    if span == "weekend":
        return "this weekend"
    return say_date(dates[0], today)


def _tidy(s, today):
    """Drop one-offs and skips from past days; fold per-day times that match the main one."""
    s["once"] = {d: t for d, t in (s.get("once") or {}).items() if d >= today}
    s["skip"] = sorted(d for d in set(s.get("skip") or []) if d >= today)
    times = [time_on(s, d) for d in s["days"]]
    if times:
        s["time"] = max(set(times), key=times.count)
    s["at"] = {str(d): t for d, t in zip(s["days"], times) if t != s["time"]}


def command(text):
    """What an alarm sentence asks for: ("set", (h, m) or None, days or None), ("off",),
    ("off_days", days), ("on",), ("query",); None if it isn't about the wake-up alarm."""
    t = _clean(text)
    if not re.search(r"\balarms?\b|\bwake me\b|\bwake up call\b", t):
        return None
    if re.search(r"\b(timer|wake me (?:up )?in|remind me)\b", t):   # "wake me in 20 minutes" is a timer
        return None
    when = parse_time(t)
    span = _span(t)
    if span == "weekend" and not re.search(r"\bthis weekend\b", t) and not re.search(
            r"\b(?:turn|switch|shut) (?:\w+ ){0,3}off\b|\bcancel\b|\bno (?:\w+ )?alarm\b|\bskip\b", t):
        span = None   # "set it for 10 on the weekend" is every weekend; cancelling "the weekend" is just this one
    days = None if span else parse_days(t)
    off = re.search(r"\b(?:turn|switch|shut) (?:\w+ ){0,3}off\b|\bdisable\b|\bcancel\b|\bno (?:\w+ )?alarm\b|"
                    r"\bdon'?t wake\b|\bstop (?:the |my )?alarm\b|\balarm off\b|\bskip\b", t)
    if off and not when and span:
        return ("skip",) if span == "tomorrow" else ("skip_span", span)
    if off and not when:
        one = _one_day(t)
        if one is not None:
            return ("skip_span", DAYS[one])
        return ("off_days", days) if days and days != EVERY_DAY else ("off",)
    if span and (when or re.search(r"\b(?:set|make|put)\b", t)):
        return ("once", when, span)
    if when or days:
        if days and re.search(r"\bonly\b", t):
            return ("set_only", when, days)
        return ("set", when, days)
    if re.search(r"\b(?:turn|switch|put) (?:\w+ ){0,3}on\b|\benable\b|\bback on\b", t):
        return ("on",)
    if re.search(r"\b(when|what time|what's|whats|is) .*alarm\b|\balarm (?:set|on)\b", t):
        return ("query",)
    return None


def handle(text, path, now=None):
    """The spoken reply if this is about the wake-up alarm (and the change saved), else None."""
    cmd = command(text)
    if not cmd:
        return None
    now = now or datetime.now()
    today = now.date()
    s = load(path)
    _tidy(s, today.isoformat())
    if cmd[0] in ("set", "set_only"):
        _, when, days = cmd
        hhmm = "{:02d}:{:02d}".format(*when) if when else None
        if days and hhmm and s["on"] and cmd[0] == "set":
            # "10 on the weekend" while the weekday alarm is on: add those days, keep the others' times
            for d in days:
                s.setdefault("at", {})[str(d)] = hhmm
            s["days"] = sorted(set(s["days"]) | set(days))
        else:
            if hhmm:
                s["time"], s["at"] = hhmm, {}
            if days:
                s["days"] = days
                s["at"] = {k: v for k, v in (s.get("at") or {}).items() if int(k) in days}
        s["on"] = True
        s["last"] = ""   # a new time can ring today
        _tidy(s, today.isoformat())
        save(path, s)
        return "Alarm set for {}, sir. I'll keep it until you change it.".format(describe(s, today))
    if cmd[0] == "once":
        _, when, span = cmd
        dates = dates_for(span, now)
        for d in dates:
            day = datetime.strptime(d, "%Y-%m-%d").weekday()
            s["once"][d] = "{:02d}:{:02d}".format(*when) if when else time_on(s, day)
            s["skip"] = [x for x in s["skip"] if x != d]
        save(path, s)
        times = sorted(set(s["once"][d] for d in dates))
        if not dates:
            return "There's no day left for that, sir."
        return "Alarm set for {} {}, sir. Just {}.".format(
            say_time(times[0]) if len(times) == 1 else "your usual times", _span_words(span, dates, today),
            "that once" if len(dates) == 1 else "those days")
    if cmd[0] == "off":
        s["on"], s["once"] = False, {}
        save(path, s)
        return "Alarm off, sir. Say \"turn my alarm back on\" when you want it again."
    if cmd[0] == "off_days":
        left = [d for d in s["days"] if d not in cmd[1]]
        if not left:
            s["on"] = False
            save(path, s)
            return "Alarm off, sir."
        s["days"] = left
        _tidy(s, today.isoformat())
        save(path, s)
        return "Done, sir. Your alarm is now {}.".format(describe(s, today)) if s["on"] else \
            "Done, sir. When you turn it back on it'll be {}.".format(describe(s, today))
    if cmd[0] in ("skip", "skip_span"):
        span = "tomorrow" if cmd[0] == "skip" else cmd[1]
        dates = dates_for(span, now)
        for d in dates:
            s["once"].pop(d, None)
            if d not in s["skip"]:
                s["skip"].append(d)
        save(path, s)
        if span == "tomorrow":
            return "No alarm tomorrow, sir. It's back the day after."
        return "No alarm {}, sir. It's back after that.".format(
            "for the rest of this week" if span == "week" else _span_words(span, dates, today)
            if span == "weekend" else "on " + say_date(dates[0], today))
    if cmd[0] == "on":
        s["on"] = True
        save(path, s)
        return "Alarm on, sir: {}.".format(describe(s, today))
    if s["on"]:
        return "Your alarm is set for {}, sir.".format(describe(s, today))
    if s["once"]:
        return "Your regular alarm is off, sir, but there's one at {}.".format(
            " and ".join("{} {}".format(say_time(t), say_date(d, today)) for d, t in sorted(s["once"].items())))
    return "Your alarm is off, sir. It was {}.".format(describe(s, today))


# ---------- ringing ----------

def due(s, now=None):
    """True when the alarm should start ringing now (and hasn't rung today)."""
    now = now or datetime.now()
    today = now.date().isoformat()
    if s.get("last") == today or today in (s.get("skip") or []):
        return False
    hhmm = (s.get("once") or {}).get(today)
    if not hhmm:
        if not s.get("on") or now.weekday() not in s.get("days", []):
            return False
        hhmm = time_on(s, now.weekday())
    h, m = (int(x) for x in hhmm.split(":"))
    at = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return at <= now < at + timedelta(minutes=LATE_MINUTES)


def mark_rang(path, now=None):
    s = load(path)
    s["last"] = (now or datetime.now()).date().isoformat()
    save(path, s)


def is_catchphrase(text):
    """Did he say "real eyes, realize, real lies"? Speech-to-text writes it many ways
    ("Realize, realise, real lies", "real eyes realize really is"...), so compare the letters."""
    letters = re.sub(r"[^a-z]", "", (text or "").lower().replace("realise", "realize"))
    if len(letters) < 12:
        return False
    best = difflib.SequenceMatcher(None, letters, _CATCH).ratio()
    n = len(_CATCH)
    for i in range(0, max(1, len(letters) - n + 1)):   # said with other words around it
        best = max(best, difflib.SequenceMatcher(None, letters[i:i + n], _CATCH).ratio())
    return best >= 0.8


def briefing_request():
    return ("It's my wake-up briefing; you've already said good morning, so go straight in. In one sentence, "
            "today's weather (high, low, and any rain or snow). Then my classes today in order with their start "
            "times, from my calendar. Then for each class, anything due today or in the next three days "
            "(assignments, quizzes and tests on my calendar, from Canvas); if nothing's due, say so in a few words. "
            "Spoken, no lists or markdown, under 45 seconds.")


def offline_briefing(events, now=None):
    """A plain briefing from his calendar when no brain is reachable."""
    now = now or datetime.now()
    if events is None:
        return "I couldn't reach your calendar this morning, sir."
    today = [e for e in events if e["start"].date() == now.date() and not e.get("all_day")]
    soon = [e for e in events if e.get("all_day") or re.search(r"\b(due|assignment|quiz|test|exam|lab)\b",
                                                                  e["title"].lower())]
    soon = [e for e in soon if now.date() <= e["start"].date() <= now.date() + timedelta(days=3)]
    parts = []
    if today:
        parts.append("Today you have " + ", ".join(
            "{} at {}".format(e["title"], say_time(e["start"].strftime("%H:%M"))) for e in today[:8]) + ".")
    else:
        parts.append("Nothing on your calendar today.")
    if soon:
        parts.append("Coming up: " + ", ".join(
            "{} {}".format(e["title"], "today" if e["start"].date() == now.date() else e["start"].strftime("%A"))
            for e in soon[:6]) + ".")
    return " ".join(parts)


def start_button(on_press, log=print, pin=None):
    """Watch the manual-off push button (GPIO, wired to ground). None if there's no GPIO here."""
    pin = int(pin if pin is not None else os.getenv("HUB_ALARM_BUTTON_PIN", "17"))
    try:
        from gpiozero import Button
    except ImportError:
        log("alarm button: gpiozero isn't installed (run the hub installer again on the Pi)")
        return None
    try:
        button = Button(pin, pull_up=True, bounce_time=0.05)
        button.when_pressed = on_press
        log("alarm button on GPIO{}".format(pin))
        return button
    except Exception as e:   # not a Pi, or the pin is busy
        log("alarm button not available on GPIO{}: {}".format(pin, e))
        return None
