"""The volume of the Pi's own speaker (the room hub's voice and music).

PulseAudio's pactl when it's running, else ALSA's amixer. The level is saved in
~/.jarvis-hub/volume.json, so a restart doesn't put it back to 100%.

The replies never contain words that are themselves a volume command: when the mic
heard "Volume down 10%" back from the speaker, it turned itself down again and again."""
import json
import os
import re
import subprocess

FILE = os.path.join(os.path.expanduser("~/.jarvis-hub"), "volume.json")
STEP = 10
LOWEST = 10   # as far as "turn it down" goes: at 0 he couldn't be heard any more ("set it to 0" and "mute" still can)
MIXERS = ("Master", "PCM", "Headphone", "Speaker", "Digital")
card = None   # the ALSA card of the speaker, when PulseAudio isn't used


def _run(args):
    """The command's output, or None if it failed."""
    try:
        r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode(errors="replace") if r.returncode == 0 else None


def _sink():
    return os.environ.get("PULSE_SINK") or "@DEFAULT_SINK@"


def _amixer(*value):
    """Set (or, with no value, read) the card's volume control: amixer's output, or None. -M: the percent as heard."""
    for name in MIXERS:
        out = _run(["amixer"] + (["-c", card] if card else []) + ["-M", "sset" if value else "sget", name] + list(value))
        if out is not None:
            return out
    return None


def saved():
    try:
        with open(FILE) as f:
            return max(0, min(100, int(json.load(f)["level"])))
    except (OSError, ValueError, KeyError, TypeError):
        return 100


def at_start():
    """The level to start with: what he last chose, but never silent."""
    return max(LOWEST, saved())


def level():
    """How loud it really is now (what was saved, if that can't be read)."""
    for read in (lambda: _run(["pactl", "get-sink-volume", _sink()]), _amixer):
        m = re.search(r"(\d+)%", read() or "")
        if m:
            return min(100, int(m.group(1)))
    return saved()


def _set(value):
    return (_run(["pactl", "set-sink-volume", _sink(), "{}%".format(value)]) is not None
            or _amixer("{}%".format(value)) is not None)


def _mute(on):
    return (_run(["pactl", "set-sink-mute", _sink(), "1" if on else "0"]) is not None
            or _amixer("mute" if on else "unmute") is not None)


def _save(value):
    try:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with open(FILE, "w") as f:
            json.dump({"level": value}, f)
    except OSError:
        pass


def run(args):
    """Do what volume.parse() understood; the reply to speak."""
    action, failed = args.get("action"), "I couldn't change the Pi's speaker, sir."
    if action in ("mute", "unmute"):
        return ("Pi muted, sir." if action == "mute" else "Pi unmuted, sir.") if _mute(action == "mute") else failed
    if action == "set":
        if args.get("level") is None:
            return "Which level, sir?"
        new = max(0, min(100, int(args["level"])))
    elif action in ("up", "down"):
        now, step = level(), int(args.get("amount") or STEP)
        new = min(100, now + step) if action == "up" else min(now, max(LOWEST, now - step))
    else:
        return failed
    if not _set(new):
        return failed
    _mute(False)
    _save(new)
    return "Pi at {}%, sir.".format(new)


_before_alarm = None


def loud_for_alarm():
    """The wake-up alarm must be heard even if he turned the Pi down or muted it."""
    global _before_alarm
    _before_alarm = level()
    _mute(False)
    _set(100)


def after_alarm():
    if _before_alarm is not None:
        _set(max(LOWEST, _before_alarm))
