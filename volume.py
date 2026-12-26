"""Understands volume requests, and which speaker they mean: the Pi's (the room hub) or the PC's.

Shared by PC Klaus (brain/offline.py) and the room hub (hub/nano_hub.py). Standard library only."""
import re

_PI = r"(?:(?:raspberry )?(?:pi|pie)(?:'?s)?|room(?: (?:hub|speaker)(?:'?s)?)?|hub(?:'?s)?)"
_PC = r"(?:p ?c(?:'?s)?|computer(?:'?s)?|desktop(?:'?s)?|laptop(?:'?s)?)"
_DEV = r"(?:" + _PI + r"|" + _PC + r")"
_THE = r"(?:the |my |your )?"
_NOUN = r"(?:volume|sound|audio|music|speakers?)"
_ON_DEV = r"(?: (?:on|of|for|from) " + _THE + _DEV + r")?"
# "the volume", "the pi", "the pi's volume", "the volume on the pi"
_NAMED = _THE + r"(?:" + _DEV + r"(?: " + _NOUN + r")?|" + _NOUN + _ON_DEV + r")"
_THING = r"(?:it|that|yourself|" + _NAMED + r")"
_VOL = r"(?:volume|sound)" + _ON_DEV

_NOT_VOLUME = re.compile(r"\b(?:alarms?|timers?|brightness|mic|mics|microphones?|degrees|temperature|blinds?)\b")
_UNMUTE = re.compile(r"\bunmute\b")
_MUTE = re.compile(r"\bmute\b")
_MAX = re.compile(r"\b(?:max(?:imum)?|full) " + _THE + r"(?:" + _DEV + r" )?volume\b|"
                  r"\bvolume" + _ON_DEV + r" (?:to |at |all the way )?(?:max(?:imum)?|full)\b|"
                  r"\b(?:turn " + _THING + r"|volume" + _ON_DEV + r") all the way up\b|\bturn " + _THING + r" (?:up )?to (?:the )?max(?:imum)?\b|"
                  r"\b(?:max|crank) (?:it|" + _NAMED + r")(?: up)?$")
_HALF = re.compile(r"\bhalf " + _THE + r"(?:" + _DEV + r" )?volume\b|\bvolume" + _ON_DEV + r" (?:to |at )?half\b|"
                   r"\b(?:set|put|turn) " + _NAMED + r" (?:(?:up|down) )?(?:to|at) half\b")
_LEVEL = re.compile(r"\bvolume" + _ON_DEV + r" (?:to |at )?(\d{1,3})\b|"
                    r"\b(?:set|put|turn) " + _NAMED + r" (?:to|at) (\d{1,3})\b")
_UP = re.compile(r"\bturn " + _THING + r" up\b|\bturn up " + _NAMED + r"\b|\b" + _VOL + r" up\b|\blouder\b|"
                 r"\b(?:raise|increase) " + _NAMED + r"\b")
_DOWN = re.compile(r"\bturn " + _THING + r" (?:all the way )?down\b|\bturn down " + _NAMED + r"\b|\b" + _VOL +
                   r" down\b|\bquieter\b|\bsofter\b|\b(?:lower|decrease|reduce) " + _NAMED + r"\b")
_TO = re.compile(r"\bto (\d{1,3})\b")
_BY = re.compile(r"\b(?:by|up|down) (\d{1,3})\b")


def _plain(text):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", (text or "").lower().replace("\u2019", "'"))).strip()


def device(text):
    """"pi", "pc", or None when he didn't say which (or named both)."""
    t = _plain(text)
    pi, pc = re.search(r"\b" + _PI + r"\b", t), re.search(r"\b" + _PC + r"\b", t)
    return None if bool(pi) == bool(pc) else ("pi" if pi else "pc")


def about_music(text):
    return bool(re.search(r"\bmusic\b", _plain(text)))


def vague(text):
    """Only "it" or "that", no word for the sound or a speaker: just after a light command, he means the lights."""
    return not re.search(r"\b(?:" + _DEV + r"|" + _NOUN + r"|louder|quieter|softer|mute|unmute)\b", _plain(text))


def parse(text):
    """{"action": up|down|set|mute|unmute, "amount" or "level", "device": pi|pc} or None if it isn't about
    the volume. amount and device are there only when he said them."""
    t = _plain(text)
    if not t or _NOT_VOLUME.search(t):
        return None
    found = None
    level = _LEVEL.search(t)
    if _UNMUTE.search(t):
        found = {"action": "unmute"}
    elif _MUTE.search(t):
        found = {"action": "mute"}
    elif _MAX.search(t):
        found = {"action": "set", "level": 100}
    elif _HALF.search(t):
        found = {"action": "set", "level": 50}
    elif level:
        found = {"action": "set", "level": min(100, int(level.group(1) or level.group(2)))}
    else:
        way = "up" if _UP.search(t) else "down" if _DOWN.search(t) else None
        if way:
            to, by = _TO.search(t), _BY.search(t)
            if to:
                found = {"action": "set", "level": min(100, int(to.group(1)))}
            else:
                found = {"action": way}
                if by:
                    found["amount"] = min(100, int(by.group(1)))
    if found:
        where = device(t)
        if where:
            found["device"] = where
    return found
