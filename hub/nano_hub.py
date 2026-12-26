"""Klaus room hub: runs on the Raspberry Pi (or a Jetson Nano) with a USB speakerphone.

  1. Listens for "Klaus" or "Klaus" said on its own (short word, checked by Whisper) or "Hey Jarvis" (openWakeWord).
  2. Records what you say and turns it into text (Groq's free Whisper; the
     small local Whisper when the internet is down, if it's installed).
  3. Answers:
       PC Klaus is on   -> the PC answers (all its tools, memory and music)
       PC is off         -> the free cloud brains (keys copied from the PC when they paired; never Claude)
       no internet       -> fixed commands only (time, date, timers, the Govee light)
     "Lights on/off", "dim the light to 30", "make the light blue" are always done right
     here (govee.py), with no brain, whether the PC is on or not.
  4. Speaks the reply: Fish Audio when the PC has a Fish key; otherwise the PC's offline voice
     (Kokoro, e.g. "daniel" with the Jarvis effect, made right here); espeak-ng if neither works.

Kept to Python 3.8 (Ubuntu 18.04 on the Nano). Settings: ~/.jarvis-hub/hub.json
and these environment variables (all optional):
  HUB_MIC, HUB_SPEAKER   ALSA devices, e.g. plughw:CARD=EMEET  (default: the first EMEET/USB card)
  HUB_PC                 the PC's address, if finding it on the network doesn't work
  HUB_WAKE_THRESHOLD     0.5 (lower = wakes more easily)
  HUB_WAKE_ON_NAME       1 = wake the PC as soon as he calls me (0 = only when a request needs it)
  HUB_SPEECH_LEVEL       how loud speech must be to count (default: learnt from his voice, see SPEECH_FLOOR)
"""
import difflib
import hashlib
import io
import hmac
import json
import os
import queue
import random
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
import wave
from datetime import datetime, timedelta

import numpy as np
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import govee  # noqa: E402  (the Govee light; shared with PC Klaus)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import room_music as music  # noqa: E402  (YouTube audio through the speaker)
import hub_telegram  # noqa: E402  (answers Telegram while the PC is off)
import phone_api  # noqa: E402  (the iPhone: Siri Shortcut / web app)
import oled  # noqa: E402  (the little screen, if there is one)
import updater  # noqa: E402  (new releases from GitHub, rollback; shared with PC Klaus)
import stats_log  # noqa: E402  (one line per request, for the Stats page; shared with PC Klaus)
import hub_tasks  # noqa: E402  (what it does on its own: activity log, email watcher)
import alarm_clock  # noqa: E402  (the wake-up alarm: "real eyes, realize, real lies")
from audio import voice_id  # noqa: E402  (answers only his voice, once it has learnt it; shared with PC Klaus)

RATE = 16000
CHUNK = 1280                      # 80 ms: what openWakeWord wants
HUB_DIR = os.path.expanduser("~/.jarvis-hub")
voice_id.use_dir(os.path.join(HUB_DIR, "voiceid"))   # the Pi's own voiceprint, learnt with its own mic
STATE = os.path.join(HUB_DIR, "hub.json")
UPDATE_STATE = os.path.join(HUB_DIR, "update_state.json")
STATS_FILE = os.path.join(HUB_DIR, "requests.jsonl")
UPDATE_HOUR = 3  # nightly update check, 3 AM
UPDATE_ASK = re.compile(r"\b(update|upgrade) (yourself|the hub|the room hub|klaus)\b|\bcheck for updates?\b")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PC_PORT = 47330
HOME = (43.84, -79.09, "Pickering")  # weather for the free brains
GROQ_STT = "https://api.groq.com/openai/v1/audio/transcriptions"
FISH_URL = "https://api.fish.audio/v1/tts"
WAKE_REPLIES = ("Sir?", "Yes, sir?")  # short on purpose
# Free brains, tried in order (OpenAI-style). Claude is never used here: it's paid.
FREE = [
    ("GROQ_API_KEY", "https://api.groq.com/openai/v1/chat/completions", ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]),
    ("CEREBRAS_API_KEY", "https://api.cerebras.ai/v1/chat/completions", ["gpt-oss-120b"]),
    ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
     ["gemini-flash-latest", "gemini-flash-lite-latest"]),
    ("MISTRAL_API_KEY", "https://api.mistral.ai/v1/chat/completions", ["mistral-small-latest"]),
    ("GITHUB_MODELS_TOKEN", "https://models.github.ai/inference/chat/completions", ["openai/gpt-4.1-mini"]),
    ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", ["nvidia/nemotron-3.5-super-vl:free"]),
]
# Same idea as config.PERSONA and SYSTEM_PROMPT on the PC: opinions, one-line pushback, his facts joined up.
PERSONA = ("You have opinions of your own. If he asks for something and you see a clearly better way, or it "
           "clashes with his plans or what you know about him, say so in one short sentence and ask "
           "which he wants, then do what he decides; never nag. Connect the facts you know about him when it genuinely helps. "
           # Human-like (Dec 2): short version of config.PERSONA on the PC.
           "Talk like a person, not an assistant: dry British wit, warm, contractions, sometimes start with So, "
           "Right or Hmm, react before you answer, tease him lightly. Never say Understood, Certainly, How can I "
           "help, Let me know if, Anything else or old chap. Example tone: Him: I'm tired. You: Yeah, you sound it. "
           "and don't end every reply with a question. Vary your wording. If he's upset, be kind, no jokes.")
SYSTEM = ("You are KLAUS, his friendly room assistant, answering from the Raspberry Pi speaker in his room while "
          "his PC is off. Replies are spoken: one to three short sentences, no lists, markdown or emojis. Call him sir. "
          "You can't control the PC or music right now; if he asks, say the PC is off. His calendar and new "
          "emails are given below when he asks about them; if they aren't, say you couldn't read them. "
          "Never make things up. " + PERSONA + " Now: {now}.{extra}")
FOLLOW_UP = float(os.getenv("HUB_FOLLOW_UP", "8"))  # seconds he keeps listening after each reply
JUDGE = ("https://api.groq.com/openai/v1/chat/completions", "llama-3.1-8b-instant")  # free yes/no check
JUDGE_PROMPT = ("You decide if a sentence heard in his room was said TO Klaus, his voice assistant, or to "
                "someone else (a person in the room, a phone call, the TV). Klaus just said: \"{last}\". "
                "Answer with one word: yes or no.")
THINK_HARD = re.compile(r"\b(think (?:really |very )?hard|(?:ask|use) (?:claude|opus|sonnet|haiku))\b", re.I)
# Wake-on-LAN: the Pi stays on, the PC sleeps; anything the Pi can't do itself wakes the PC.
WAKE_PC_ASK = re.compile(r"\b(?:turn|switch|power|boot) (?:on|up) (?:my |the )?(?:pc|computer|desktop)\b|"
                         r"\b(?:turn|switch|power|boot) (?:my |the )?(?:pc|computer|desktop) (?:on|up)\b|"
                         r"\bwake (?:up )?(?:my |the )?(?:pc|computer|desktop)(?: up)?\b", re.I)
REPLY_WAKE_WAIT = 8  # a question while the PC sleeps, when a free brain on the Pi can answer instead
WAKE_WAIT = 180   # seconds to wait for Klaus on the PC after the wake packet (from shut down: boot, log in, start)


def magic_packet(mac):
    """The Wake-on-LAN packet for a MAC like aa:bb:cc:dd:ee:ff (6 x FF, then the MAC 16 times)."""
    raw = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", mac or ""))
    if len(raw) != 6:
        raise ValueError("not a MAC address: {!r}".format(mac))
    return b"\xff" * 6 + raw * 16


def send_wake(mac, addr=None):
    """Send the magic packet to the whole home network (and the PC's /24 broadcast)."""
    packet = magic_packet(mac)
    targets = ["255.255.255.255"]
    if addr and re.match(r"^\d+\.\d+\.\d+\.\d+$", addr):
        targets.append(addr.rsplit(".", 1)[0] + ".255")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in targets:
            for port in (9, 7):
                s.sendto(packet, (target, port))
    finally:
        s.close()


def arp_mac(addr, path="/proc/net/arp"):
    """The MAC the Pi last saw at this IP (the PC, while it's on), or None."""
    try:
        with open(path) as f:
            for line in f.read().splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 4 and cols[0] == addr and cols[3] != "00:00:00:00:00:00":
                    return cols[3].lower()
    except OSError:
        pass
    return None


OFFLINE = "I'm offline at the moment, sir. I can still tell you the time, set timers and switch the light."


def log(*a):
    print("[hub]", *a, flush=True)


# ---------- settings ----------

def load_state() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state: dict):
    os.makedirs(HUB_DIR, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE)


def fish_settings():
    """The Fish Audio key and voice from the PC's config.py (same Klaus voice)."""
    key, voice = os.getenv("FISH_API_KEY"), None
    try:
        with open(os.path.join(REPO, "config.py")) as f:
            src = f.read()
        if not key:
            m = re.search(r'FISH_API_KEY\s*=\s*os\.getenv\("FISH_API_KEY",\s*"([^"]+)"\)', src)
            key = m.group(1) if m else None
        m = re.search(r'FISH_VOICE_ID\s*=\s*"([^"]+)"', src)
        voice = m.group(1) if m else None
        m = re.search(r'FISH_MODEL\s*=\s*"([^"]+)"', src)
        model = m.group(1) if m else "s1"
    except OSError:
        model = "s1"
    return key, voice, model


# ---------- the PC ----------

class PC:
    def __init__(self, state):
        self.state = state
        self.addr = os.getenv("HUB_PC") or state.get("pc")
        self.port = PC_PORT

    def _url(self, path):
        return "http://{}:{}{}".format(self.addr, self.port, path)

    def find(self, wait=1.5):
        """Ask the home network where PC Klaus is (UDP broadcast)."""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(wait)
        try:
            s.sendto(b"JARVIS_HUB?", ("255.255.255.255", PC_PORT + 1))
            data, addr = s.recvfrom(256)
            if data.startswith(b"JARVIS_PC"):
                parts = data.split()
                self.addr, self.port = addr[0], int(parts[1]) if len(parts) > 1 else PC_PORT
                if self.state.get("pc") != self.addr:
                    self.state["pc"] = self.addr
                    save_state(self.state)
                    log("found PC Klaus at", self.addr)
                return True
        except (OSError, ValueError):
            pass
        finally:
            s.close()
        return False

    HEARTBEAT_OK = 40  # seconds: PC Klaus reports in every 15 s

    def heard_from(self, token, ip):
        """PC Klaus's heartbeat (POST /pc-alive on the phone API). It works even when the PC's
        firewall blocks the hub's pings, and it moves the hub to the PC's new address."""
        mine = self.state.get("token") or ""
        if not (mine and token) or not hmac.compare_digest(str(token), str(mine)):
            return False
        now = time.time()
        if ip and ip != self.addr:
            log("PC Klaus is now at", ip)
            self.addr = ip
            self.state["pc"] = ip
            save_state(self.state)
        self.heartbeat_at = self.seen_at = self.checked_at = now
        self.is_up, self.misses, self.reason = True, 0, "reported in"
        return True

    def _heartbeat_recent(self):
        return time.time() - getattr(self, "heartbeat_at", 0) < self.HEARTBEAT_OK

    def up(self) -> bool:
        """Is PC Klaus there? Answered from the last check (watch() keeps it fresh), so a request
        never waits 2-3 s to find out the PC is off."""
        if self._heartbeat_recent():
            return True
        if time.time() - getattr(self, "checked_at", 0) < 20:
            return getattr(self, "is_up", False)
        return self.check()

    def check(self) -> bool:
        """One missed ping over Wi-Fi isn't the PC being off: it's marked off after 2 misses in a row."""
        ok = self._heartbeat_recent() or self._up()
        now = time.time()
        if ok:
            self.misses, self.seen_at = 0, now
            self.learn_mac()
        else:
            self.misses = getattr(self, "misses", 0) + 1
        self.is_up = ok or (getattr(self, "is_up", False) and self.misses < 2)
        self.checked_at = now
        return self.is_up

    def watch(self):
        while True:
            try:
                if self.check():
                    self.refresh_keys()  # new keys on the PC (Gmail, iCloud...) reach the hub within 6 h
            except Exception as e:
                log("PC check failed: {}".format(e))
            time.sleep(10)

    def _up(self) -> bool:
        if self.addr:
            try:
                if requests.get(self._url("/ping"), timeout=2.5).ok:
                    self.reason = "answered ping"
                    return self.paired()
                self.reason = "ping to {} failed".format(self.addr)
            except requests.RequestException as e:
                self.reason = "no answer from {}:{} ({})".format(self.addr, self.port, type(e).__name__)
        else:
            self.reason = "PC address unknown"
        if self.find():
            return self.paired()
        if not self.addr:
            self.reason = "PC not found on the network (no reply to the broadcast)"
        return False

    def paired(self) -> bool:
        if self.state.get("token"):
            return True
        try:
            r = requests.post(self._url("/pair"), timeout=3,
                              json={"id": self.state["id"], "name": socket.gethostname()})
            if r.status_code == 200 and r.json().get("token"):
                self.state["token"] = r.json()["token"]
                self.state["keys"] = r.json().get("keys") or {}
                self.state["facts"] = r.json().get("facts") or []
                save_state(self.state)
                log("paired with PC Klaus; free brain keys saved for when it's off")
                return True
            log("PC Klaus won't pair:", r.text[:120])
        except (requests.RequestException, ValueError) as e:
            log("pairing failed:", e)
        return False

    def ask(self, text):
        """The PC's reply, or None if it couldn't answer."""
        try:
            r = requests.post(self._url("/ask"), json={"text": text}, timeout=(2, 120),
                              headers={"X-Hub-Token": self.state.get("token", "")})
            if r.status_code == 401:  # it forgot us (room_hub.json deleted): pair again
                self.state.pop("token", None)
                save_state(self.state)
                return None
            if r.ok:
                self.is_up, self.misses, self.seen_at = True, 0, time.time()
                self.refresh_keys()
                data = r.json()
                if data.get("ignored"):  # it was the PC's own voice we heard: say nothing
                    return ""
                return data.get("reply") or "Done."
        except (requests.RequestException, ValueError) as e:
            log("PC didn't answer:", e)
        return None

    def stats(self):
        """The PC's request log (last 30 days) for the Stats page; [] if it's off."""
        try:
            r = requests.post(self._url("/stats"), json={}, timeout=4,
                              headers={"X-Hub-Token": self.state.get("token", "")})
            return (r.json().get("entries") or []) if r.ok else []
        except (requests.RequestException, ValueError):
            return []

    def mac(self):
        return os.getenv("HUB_PC_MAC") or env_keys().get("HUB_PC_MAC") or self.state.get("pc_mac")

    def learn_mac(self):
        """Note the PC's MAC while it's on, for waking it later."""
        addr, state = getattr(self, "addr", None), getattr(self, "state", None)
        mac = addr and arp_mac(addr)
        if mac and state is not None and mac != state.get("pc_mac"):
            self.state["pc_mac"] = mac
            save_state(self.state)
            log("PC's network card is {} (for waking it)".format(mac))

    def wake(self, wait=None, step=3.0, said=None):
        """Wake the PC and wait for Klaus there to answer. True once he does."""
        mac = self.mac()
        if not mac:
            log("can't wake the PC: its MAC isn't known yet (it's learnt while the PC is on, or set HUB_PC_MAC)")
            return False
        try:
            send_wake(mac, self.addr)
        except (OSError, ValueError) as e:
            log("wake packet failed:", e)
            return False
        log("woke the PC ({}); waiting for it".format(mac))
        if said:
            said()
        start = last = time.time()
        end = start + (WAKE_WAIT if wait is None else wait)
        while time.time() < end:
            time.sleep(step)
            if self.check():
                log("PC is up after {:.0f}s".format(time.time() - start))
                return True
            if time.time() - last > 20:   # in case a packet was missed: send it again now and then
                last = time.time()
                try:
                    send_wake(mac, self.addr)
                except (OSError, ValueError):
                    pass
        log("the PC didn't answer within {:.0f}s".format(time.time() - start))
        return False

    def hear(self, samples, short=False):
        """His words heard by the PC's Whisper; None if the PC is off or can't (then Groq or the Pi's own)."""
        if not (getattr(self, "is_up", False) and self.state.get("token")):
            return None
        try:
            r = requests.post(self._url("/transcribe" + ("?short=1" if short else "")),
                              data=np.asarray(samples, dtype=np.int16).tobytes(), timeout=(2, 15),
                              headers={"X-Hub-Token": self.state.get("token", ""),
                                       "Content-Type": "application/octet-stream"})
            if r.ok:
                return (r.json().get("text") or "").strip()
        except (requests.RequestException, ValueError) as e:
            log("PC hearing failed:", e)
        return None

    def speak(self, text):
        """(pcm, rate) in his voice, made by the PC (fast) while it's on; None if it's off or can't."""
        if not (getattr(self, "is_up", False) and self.state.get("token")):
            return None
        try:
            r = requests.post(self._url("/speak"), json={"text": text}, timeout=(2, 20),
                              headers={"X-Hub-Token": self.state.get("token", "")})
            if r.ok and r.content and r.headers.get("X-Rate"):
                return r.content, int(r.headers["X-Rate"])
        except (requests.RequestException, ValueError) as e:
            log("PC voice failed:", e)
        return None

    def refresh_keys(self):
        # Every 6 hours; every 10 minutes while the voice key hasn't come (it was added later).
        wait = 6 * 3600 if "FISH_API_KEY" in (self.state.get("keys") or {}) else 600
        if time.time() - self.state.get("keys_at", 0) < wait:
            return
        try:
            r = requests.post(self._url("/keys"), json={}, timeout=3,
                              headers={"X-Hub-Token": self.state.get("token", "")})
            if r.ok:
                self.state["keys"] = r.json().get("keys") or {}
                self.state["facts"] = r.json().get("facts") or self.state.get("facts") or []
                self.state["keys_at"] = time.time()
                save_state(self.state)
        except (requests.RequestException, ValueError):
            pass


# ---------- answers without the PC ----------

_NUMS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
         "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
         "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90}
_UNITS = {"second": 1, "seconds": 1, "minute": 60, "minutes": 60, "hour": 3600, "hours": 3600}
_timers = []  # (when, label)


def _clean(text):
    t = re.sub(r"[^\w\s:']", " ", (text or "").lower())
    t = re.sub(r"^\s*(hey\s+)?(?:jarvis|klaus)\s+", "", t)
    return re.sub(r"\s+", " ", t).strip()


def duration(text):
    """Seconds in 'set a timer for five minutes' (None if there isn't one)."""
    total = 0
    pat = r"(\d+|" + "|".join(sorted(_NUMS, key=len, reverse=True)) + r")\s*(seconds?|minutes?|hours?)\b"
    for num, unit in re.findall(pat, text):
        total += (int(num) if num.isdigit() else _NUMS[num]) * _UNITS[unit]
    if re.search(r"\bhalf an hour\b", text):
        total += 1800
    return total or None


# Asking the clock, not "the time constant of an RC circuit" or "what day is my exam".
CLOCK_ASK = re.compile(r"\bwhat time is it\b|\btime is it\b|"
                       r"\b(?:what(?:'s| is)?|tell me|know|got|check) the time(?: now| right now| please| sir)?\s*[?.!]*$|"
                       r"^(?:the )?time(?: please)?\s*[?.!]*$")
DATE_ASK = re.compile(r"\bwhat(?:'s| is)? (?:the |today's )?date(?: today)?\s*[?.!]*$|\bwhat day is (?:it|today)\b|"
                      r"\bwhat(?:'s| is) today\s*[?.!]*$|\btoday's date\b")


def ordinal(n):
    return "{}{}".format(n, "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def fixed_command(text, speak=None, now=None, keys=None):
    """The commands that work with no brain at all. The reply, or None."""
    t = _clean(text)
    alarm = alarm_clock.handle(text, ALARM_FILE)
    if alarm:
        return alarm
    light = govee.handle(text, (keys or {}).get("GOVEE_API_KEY"))
    if light:
        return light
    now = now or datetime.now()
    if CLOCK_ASK.search(t):
        return "It's {}, sir.".format(now.strftime("%I:%M %p").lstrip("0"))
    if DATE_ASK.search(t):
        return "It's {} the {} of {}, sir.".format(now.strftime("%A"), ordinal(now.day), now.strftime("%B"))
    if re.search(r"\b(cancel|stop|clear)\b.*\btimers?\b", t):
        n = len(_timers)
        del _timers[:]
        return "Timer cancelled, sir." if n else "There's no timer running, sir."
    if re.search(r"\btimer\b", t) or re.match(r"(remind me|wake me) in\b", t):
        secs = duration(t)
        if not secs:
            return None
        when = now + timedelta(seconds=secs)
        _timers.append((when, t))
        if speak:
            threading.Thread(target=_ring, args=(when, speak), daemon=True).start()
        return "Timer set for {}, sir.".format(_say_duration(secs))
    if re.fullmatch(r"(are you there|you there|hello|hi|testing)", t):
        return "At your service, sir."
    return None


# ---------- the room speaker's volume ----------
# Said to the hub, "turn down the volume" means the speaker in the room; naming the PC ("turn down
# the PC volume", "computer volume up") passes it on to the PC, as before.
_PC_WORDS = re.compile(r"\b(?:pc|computer|desktop|laptop|windows)\b")
_VOLUME_WORDS = re.compile(r"\b(?:volume|louder|quieter|softer|mute|unmute|speakers?)\b")
_SPEAKER = r"(?:speakers?|room|pi|hub)"
SPEAKER_STEP = 10   # % per "turn it down", like the PC


def speaker_volume_request(text):
    """("up" | "down" | "mute" | "unmute" | "set", level) for the room speaker, or None: not about the
    volume, or about the PC's."""
    t = _clean(text)
    if not _VOLUME_WORDS.search(t) or _PC_WORDS.search(t):
        return None
    if re.search(r"\b(?:mic|microphone)\b", t):
        return None
    if re.search(r"\bunmute\b", t):
        return "unmute", None
    if re.search(r"\bmute\b", t):
        return "mute", None
    if re.search(r"\b(?:max(?:imum)?|full) (?:the )?volume\b|\bvolume (?:to |at |all the way )?(?:max(?:imum)?|full|100)\b"
                 r"|\bvolume all the way up\b", t):
        return "set", 100
    if re.search(r"\bhalf (?:the )?volume\b|\bvolume (?:to |at )?half\b", t):
        return "set", 50
    m = re.search(r"\bvolume (?:to |at )?(\d{1,3})\b|\b(?:set|put|turn) (?:the )?(?:" + _SPEAKER +
                  r" )?volume (?:to|at) (\d{1,3})\b", t)
    if m:
        return "set", min(100, int(m.group(1) or m.group(2)))
    if re.search(r"\b(?:louder|volume up|turn (?:it|that|the volume|the " + _SPEAKER + r"(?: volume)?) up|"
                 r"turn up the (?:volume|" + _SPEAKER + r")|(?:raise|increase) the (?:" + _SPEAKER + r" )?volume)\b", t):
        return "up", None
    if re.search(r"\b(?:quieter|softer|volume down|turn (?:it|that|the volume|the " + _SPEAKER + r"(?: volume)?) down|"
                 r"turn down the (?:volume|" + _SPEAKER + r")|(?:lower|decrease) the (?:" + _SPEAKER + r" )?volume)\b", t):
        return "down", None
    return None


def _run(cmd):
    """A command's output ("" if it failed)."""
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout.decode()
    except (OSError, subprocess.SubprocessError):
        return ""


def _alsa_control(card):
    """The speaker's volume control on an ALSA card (the Pi's jack calls it "PCM")."""
    names = re.findall(r"Simple mixer control '([^']+)'", _run(["amixer"] + (["-c", card] if card else []) + ["scontrols"]))
    for want in ("PCM", "Master", "Speaker", "Headphone", "Digital"):
        if want in names:
            return want
    return names[0] if names else None


def _percent(output):
    m = re.search(r"(\d{1,3})%", output or "")
    return int(m.group(1)) if m else None


def change_speaker_volume(device, action, level=None):
    """Turn the room speaker up, down, to a level, or mute it. The spoken reply."""
    if device == "pulse":
        sink = _pulse_sink or "@DEFAULT_SINK@"
        if action in ("mute", "unmute"):
            _run(["pactl", "set-sink-mute", sink, "1" if action == "mute" else "0"])
        else:
            now = _percent(_run(["pactl", "get-sink-volume", sink]))
            now = 100 if now is None else now
            new = level if action == "set" else now + (SPEAKER_STEP if action == "up" else -SPEAKER_STEP)
            _run(["pactl", "set-sink-mute", sink, "0"])
            _run(["pactl", "set-sink-volume", sink, "{}%".format(max(0, min(100, new)))])
        got = _percent(_run(["pactl", "get-sink-volume", sink]))
    else:
        m = re.search(r"CARD=([^,]+)", device or "")
        card = m.group(1) if m else None
        control = _alsa_control(card)
        if not control:
            return "I can't find a volume control for the speaker, sir."
        change = {"mute": ["mute"], "unmute": ["unmute"], "up": ["{}%+".format(SPEAKER_STEP), "unmute"],
                  "down": ["{}%-".format(SPEAKER_STEP), "unmute"], "set": ["{}%".format(level), "unmute"]}[action]
        got = _percent(_run(["amixer"] + (["-c", card] if card else []) + ["-M", "sset", control] + change))
    if action == "mute":
        return "Speaker muted, sir."
    if got is None:
        return "I couldn't change the speaker volume, sir."
    log("speaker volume", got)
    return "Speaker volume {}%, sir.".format(got)


def _say_duration(secs):
    parts = []
    for name, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        n, secs = divmod(secs, size)
        if n:
            parts.append("{} {}{}".format(n, name, "s" if n != 1 else ""))
    return " and ".join(parts)


def _ring(when, speak):
    while datetime.now() < when:
        time.sleep(0.5)
    if any(w == when for w, _ in _timers):
        _timers[:] = [x for x in _timers if x[0] != when]
        speak("Sir, your timer is done.")


def _weather_note(text):
    if not re.search(r"\b(weather|temperature|rain|snow|cold|warm|hot|forecast|umbrella|jacket)\b", text.lower()):
        return ""
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=5, params={
            "latitude": HOME[0], "longitude": HOME[1], "timezone": "auto",
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max", "forecast_days": 2})
        return " Weather in {} (Celsius, from Open-Meteo): {}".format(HOME[2], json.dumps(r.json().get("current"))
                                                                     + json.dumps(r.json().get("daily")))
    except (requests.RequestException, ValueError):
        return ""


CAL_WORDS = re.compile(r"\b(calendar|schedule|agenda|events?|plans?|busy|free|meetings?|appointments?|"
                       r"class(es)?|due|tomorrow|today|tonight|this week|next week|weekend)\b")
MAIL_WORDS = re.compile(r"\b(e-?mails?|inbox|gmail|mail)\b")


def config_calendar_urls():
    """The calendar links built into config.py (used when keys.env / the PC don't give any)."""
    try:
        with open(os.path.join(REPO, "config.py"), encoding="utf-8") as f:
            m = re.search(r'CALENDAR_ICS_URLS\s*=\s*os\.getenv\(\s*"CALENDAR_ICS_URLS",\s*"([^"]*)"', f.read())
        return m.group(1).split() if m else []
    except OSError:
        return []


def _icloud(keys):
    """(dav, home url, calendars [(url, name)]) for his iCloud account (CalDAV)."""
    import xml.etree.ElementTree as ET
    from urllib.parse import urljoin
    auth = (keys["ICLOUD_USERNAME"], keys["ICLOUD_APP_PASSWORD"])
    ns = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}

    def dav(method, url, body, depth):
        h = {"Content-Type": "application/xml; charset=utf-8", "Depth": depth}
        r = requests.request(method, url, data=body.encode(), auth=auth, timeout=15, headers=h)
        r.raise_for_status()
        return ET.fromstring(r.content)
    root = "https://caldav.icloud.com/"
    tree = dav("PROPFIND", root, '<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop>'
                                 '</d:propfind>', "0")
    principal = urljoin(root, tree.find(".//d:current-user-principal/d:href", ns).text.strip())
    tree = dav("PROPFIND", principal, '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                                      '<d:prop><c:calendar-home-set/></d:prop></d:propfind>', "0")
    home = urljoin(principal, tree.find(".//c:calendar-home-set/d:href", ns).text.strip())
    tree = dav("PROPFIND", home, '<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:displayname/></d:prop>'
                                 '</d:propfind>', "1")
    cals = [(urljoin(home, r.findtext("d:href", "", ns).strip()), r.findtext(".//d:displayname", "", ns) or "")
            for r in tree.findall("d:response", ns) if r.find(".//d:resourcetype/c:calendar", ns) is not None]
    return dav, ns, cals


def icloud_events(keys, start, end):
    """Every iCloud calendar's events (ics texts) via CalDAV, when ICLOUD_USERNAME/ICLOUD_APP_PASSWORD are set.
    Same as the PC, so every calendar is seen, not just the shared link."""
    dav, ns, cals = _icloud(keys)
    query = ('<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><c:calendar-data/>'
             '</d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
             '<c:time-range start="{:%Y%m%dT%H%M%SZ}" end="{:%Y%m%dT%H%M%SZ}"/></c:comp-filter></c:comp-filter>'
             '</c:filter></c:calendar-query>').format(start, end)
    out = []
    for url, _ in cals:
        try:
            for item in dav("REPORT", url, query, "1").findall("d:response", ns):
                ics = item.findtext(".//c:calendar-data", "", ns)
                if ics.strip():
                    out.append(ics)
        except Exception as e:  # a reminders list and the like
            log("iCloud calendar skipped: {}".format(e))
    return out


def icloud_add(keys, start, minutes, title):
    """Add one event to his iCloud calendar (ICLOUD_CALENDAR, else the first). What to say."""
    if not (keys.get("ICLOUD_USERNAME") and keys.get("ICLOUD_APP_PASSWORD")):
        raise LookupError("I need ICLOUD_USERNAME and ICLOUD_APP_PASSWORD in the PC's .env to add events")
    _, _, cals = _icloud(keys)
    want = (keys.get("ICLOUD_CALENDAR") or "").lower()
    cals = [c for c in cals if not re.search(r"remind|task|inbox|outbox", c[0] + c[1], re.I)] or cals
    url, name = next((c for c in cals if want and c[1].lower() == want), cals[0])
    uid = uuid.uuid4().hex
    fmt = "%Y%m%dT%H%M%S"
    end = start + timedelta(minutes=minutes)
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Klaus//Room hub//EN\r\nBEGIN:VEVENT\r\n"
           "UID:{uid}@klaus\r\nDTSTAMP:{now}Z\r\nDTSTART:{s}\r\nDTEND:{e}\r\nSUMMARY:{t}\r\n"
           "DESCRIPTION:Added by Klaus (room hub)\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").format(
        uid=uid, now=time.strftime(fmt, time.gmtime()), s=start.strftime(fmt), e=end.strftime(fmt),
        t=title.replace("\n", " ").replace(",", "\\,").replace(";", "\\;")[:120])
    r = requests.put(url.rstrip("/") + "/" + uid + ".ics", data=ics.encode(), timeout=15,
                     auth=(keys["ICLOUD_USERNAME"], keys["ICLOUD_APP_PASSWORD"]),
                     headers={"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
    r.raise_for_status()
    return name


def week_events(keys, now=None, days=8):
    """His events from now's midnight for `days` days: [{"start", "end", "title", "all_day"}], sorted
    (None if no calendar is set up).
    iCloud (every calendar) when signed in, else the calendar links; Canvas deadlines too."""
    urls = ((keys.get("CALENDAR_ICS_URLS") or "").split() or config_calendar_urls()) \
        + (keys.get("CANVAS_CALENDAR_FEED") or "").split()
    if not urls and not keys.get("ICLOUD_APP_PASSWORD"):
        return None  # no calendar set up
    try:
        import icalendar
        import recurring_ical_events
    except ImportError:
        log("calendar needs: pip install icalendar recurring-ical-events (run the installer again)")
        return None
    now = now or datetime.now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=days)
    events, texts = [], []
    if keys.get("ICLOUD_USERNAME") and keys.get("ICLOUD_APP_PASSWORD"):
        try:
            from datetime import timezone
            texts = icloud_events(keys, start.astimezone(timezone.utc) - timedelta(days=1),
                                  end.astimezone(timezone.utc) + timedelta(days=1))
            urls = (keys.get("CANVAS_CALENDAR_FEED") or "").split()  # iCloud already has the rest
        except Exception as e:
            log("iCloud sign-in failed ({}: {}); using the calendar links".format(type(e).__name__, e))
    for url in urls:
        try:
            r = requests.get(re.sub(r"^webcal://", "https://", url), timeout=10)
            r.raise_for_status()
            texts.append(r.content)
        except Exception as e:
            log("calendar link failed: {}: {}".format(type(e).__name__, e))

    def local(dt):
        if not isinstance(dt, datetime):
            return datetime(dt.year, dt.month, dt.day), True
        return (dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt), False
    for text_ics in texts:
        try:
            cal = icalendar.Calendar.from_ical(text_ics)
            for ev in recurring_ical_events.of(cal).between(start, end):
                s_, all_day = local(ev.get("DTSTART").dt)
                e_ = local(ev.get("DTEND").dt)[0] if ev.get("DTEND") else s_ + timedelta(hours=0 if all_day else 1)
                events.append({"start": s_, "end": max(e_, s_), "title": str(ev.get("SUMMARY", "(no title)")),
                               "all_day": all_day})
        except Exception as e:
            log("calendar link failed: {}: {}".format(type(e).__name__, e))
    log("calendar: {} events in the next {} days from {} calendars".format(len(events), days - 1, len(texts)))
    return sorted(events, key=lambda e: e["start"])


def calendar_note(text, keys, now=None):
    """His events for the next week, read from his calendar links (only when he asks about them)."""
    if not CAL_WORDS.search(text.lower()):
        return ""
    events = week_events(keys, now)
    if events is None:
        return ""
    if not events:
        return " His calendar has nothing in the next 7 days."
    said = [e["start"].strftime("%a %d %b") + " (all day)" if e["all_day"] else e["start"].strftime("%a %d %b %I:%M %p")
            for e in events]
    return " His calendar for the next 7 days: " + "; ".join(
        "{}: {}".format(w, e["title"]) for w, e in zip(said, events[:25])) + "."


def email_note(text, keys):
    """His newest unread Gmail (sender + subject), only when he asks about email. Read-only."""
    addr, pw = keys.get("GMAIL_ADDRESS"), (keys.get("GMAIL_APP_PASSWORD") or "").replace(" ", "")
    if not (addr and pw) or not MAIL_WORDS.search(text.lower()):
        return ""
    import email
    import email.header
    import imaplib

    def dec(v):
        return "".join(p.decode(c or "utf-8", "replace") if isinstance(p, bytes) else p
                       for p, c in email.header.decode_header(v or ""))
    try:
        imap = imaplib.IMAP4_SSL("imap.gmail.com", timeout=15)
        imap.login(addr, pw)
        imap.select("INBOX", readonly=True)
        _, data = imap.search(None, "UNSEEN")
        ids = data[0].split()[-8:]
        items = []
        for num in reversed(ids):
            _, parts = imap.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            msg = email.message_from_bytes(parts[0][1])
            sender = re.sub(r"\s*<.*>", "", dec(msg.get("From"))).strip('" ')
            items.append("from {}: {}".format(sender, dec(msg.get("Subject"))))
        imap.logout()
    except Exception as e:
        log("Gmail failed: {}: {}".format(type(e).__name__, e))
        return ""
    if not items:
        return " He has no unread email."
    return " His newest unread emails ({} unread shown): {}.".format(len(items), "; ".join(items))


KEYS_FILE = os.path.join(HUB_DIR, "keys.env")
ALARM_FILE = os.path.join(HUB_DIR, "alarm.json")  # the wake-up alarm, kept until he changes it


def env_keys(path=None):
    """Keys in ~/.jarvis-hub/keys.env (GROQ_API_KEY=gsk_...): a copy of the PC's .env works as-is."""
    out = {}
    try:
        with open(path or KEYS_FILE, encoding="utf-8-sig") as f:  # a .env saved on Windows may start with a BOM
            for line in f:
                k, _, v = line.strip().partition("=")
                k = re.sub(r"^export\s+", "", k)
                v = v.strip().strip('"').strip("'")
                if k.strip() and v and not k.startswith("#"):
                    out[k.strip()] = v
    except OSError:
        pass
    return out


# Routines: one phrase sets the lights and the music together (Hub.macro).
SLEEP_VIDEO = "https://www.youtube.com/watch?v=LPpYmqb8ug4"
MACROS = (
    ("sleep", r"\b(?:i'?m|i am|im)?\s*(?:going|gonna|off|heading) (?:to )?(?:sleep|bed)\b|\bgood ?night\b|"
              r"\bbed ?time\b|\btime for bed\b"),
    ("morning", r"^(?:good )?morning(?: sir)?$|\bgood morning\b"),
    ("mood", r"\bset the mood\b|\bmood (?:lighting|mode)\b|\bromantic mode\b"),
    ("focus", r"\b(?:focus|study|homework|work) (?:mode|time)\b|\btime to (?:study|focus|work)\b"),
    ("party", r"\bparty (?:mode|time)\b|\blet'?s party\b"),
    ("movie", r"\bmovie (?:mode|time|night)\b"),
    ("leaving", r"\b(?:i'?m|i am|im) (?:leaving|heading out|going out|off now)\b"),
    ("home", r"\b(?:i'?m|i am|im) (?:home|back)\b"),
)


_FACT_STOP = {"the", "a", "an", "and", "or", "to", "of", "in", "on", "is", "it", "my", "me", "i", "you", "for",
              "what", "what's", "do", "does", "can", "with", "at", "be", "he", "his", "sir", "klaus"}


def relevant_facts(facts, about, limit=8):
    """The few saved facts about him that share words with what he said (never the whole list)."""
    words = set(re.findall(r"[a-z0-9']+", (about or "").lower())) - _FACT_STOP
    scored = []
    for i, f in enumerate(facts):
        hits = len(words & set(re.findall(r"[a-z0-9']+", str(f).lower())))
        if hits:
            scored.append((-hits, -i, str(f)))
    return [f for _, _, f in sorted(scored)[:limit]]


def split_commands(text):
    """"Turn the lights on and set them to 50%" -> ["turn the lights on", "set them to 50%"]."""
    parts = re.split(r"\s*(?:,\s*)?\b(?:and then|and also|and|then|also|after that)\b\s*,?\s*", text or "", flags=re.I)
    return [p.strip(" ,.") for p in parts if p.strip(" ,.")] or [text]


def which_macro(text):
    t = _clean(text)
    for name, pat in MACROS:
        if re.search(pat, t):
            return name
    return None


class FreeBrain:
    """The free cloud brains, for when the PC is off. Keeps a short conversation."""

    def __init__(self, state):
        self.state = state
        self.history = []
        self.rest = {}
        self.last_used = 0.0
        self.used = {}  # model: [tokens in, out] for the request being answered (estimates)

    def keys(self):
        keys = dict(self.state.get("keys") or {})
        keys.update(env_keys())
        for name, _, _ in FREE:
            if os.getenv(name):
                keys[name] = os.getenv(name)
        return keys

    def think(self, text):
        keys = self.keys()
        now = datetime.now().strftime("%A %d %B %Y, %I:%M %p")
        extra = _weather_note(text) + calendar_note(text, keys) + email_note(text, keys)
        known = relevant_facts(self.state.get("facts") or [], text + " " + " ".join(
            m["content"] for m in self.history[-2:]))
        if known:
            extra += " Things you know about him: " + " | ".join(known)
        if time.time() - self.last_used > 300:  # a new conversation: forget the old one
            self.history = []
        self.last_used = time.time()
        messages = [{"role": "system", "content": SYSTEM.format(now=now, extra=extra)}]
        messages += self.history[-10:] + [{"role": "user", "content": text}]
        for key_name, url, models in FREE:
            if not keys.get(key_name):
                continue
            for model in models:
                if time.time() < self.rest.get(model, 0):
                    continue
                body = {"model": model, "messages": messages, "max_tokens": 400}
                if "gpt-oss" in model or "gemini" in model:
                    body["reasoning_effort"] = "low"
                try:
                    r = requests.post(url, json=body, timeout=(4, 20),
                                      headers={"Authorization": "Bearer " + keys[key_name]})
                    if r.status_code != 200:
                        raise RuntimeError("{} {}".format(r.status_code, r.text[:120]))
                    reply = (r.json()["choices"][0]["message"].get("content") or "").strip()
                    if not reply:
                        raise RuntimeError("empty reply")
                except Exception as e:
                    log("brain {} failed: {}".format(model, e))
                    self.rest[model] = time.time() + (300 if "429" in str(e) else 60)
                    continue
                reply = re.sub(r"[*#`_]", "", reply)
                self.used[model] = [sum(len(m["content"]) for m in messages) // 4, len(reply) // 4]
                self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
                return reply
        return None


_VERSION = []


def _version():
    """The release the hub is running (git tag), read once."""
    if not _VERSION:
        try:
            _VERSION.append(updater.git("describe", "--tags", "--always", timeout=5) or "")
        except Exception:
            _VERSION.append("")
    return _VERSION[0]


def _device_health():
    """Nano temperature, memory and disk, from /proc and /sys (missing ones are left out)."""
    out = {}
    try:
        temps = []
        for name in os.listdir("/sys/class/thermal"):
            try:
                with open("/sys/class/thermal/{}/temp".format(name)) as f:
                    temps.append(int(f.read().strip()) / 1000.0)
            except (OSError, ValueError):
                pass
        if temps:
            out["temp_c"] = round(max(temps), 1)
    except OSError:
        pass
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, _, v = line.partition(":")
                info[k] = int(v.split()[0])
        out["mem_pct"] = round(100 - 100.0 * info["MemAvailable"] / info["MemTotal"])
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        pass
    try:
        st = os.statvfs(HUB_DIR if os.path.isdir(HUB_DIR) else "/")
        out["disk_free_gb"] = round(st.f_bavail * st.f_frsize / 1e9, 1)
    except (OSError, AttributeError):
        pass
    try:
        out["load"] = round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        pass
    return out


def online() -> bool:
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=2).close()
        return True
    except OSError:
        return False


# ---------- sound ----------

def _card_can(index, kind):
    """Can ALSA card `index` record ("capture") or play ("playback")? True if we can't tell."""
    try:
        pcms = os.listdir("/proc/asound/card{}".format(index))
    except OSError:
        return True
    end = "c" if kind == "capture" else "p"
    return any(re.fullmatch(r"pcm\d+" + end, p) for p in pcms)


def find_card(kind=None):
    """The EMEET (or first USB) sound card's ALSA name. kind "capture" or "playback" picks one that can:
    a USB microphone can't play, so the speaker then goes to the Pi's headphone jack."""
    try:
        with open("/proc/asound/cards") as f:
            cards = f.read()
    except OSError:
        return None
    usb = jack = None
    for m in re.finditer(r"^\s*(\d+)\s+\[(\S+)\s*\]:\s*(.*)$", cards, re.M):
        index, name, desc = m.group(1), m.group(2), m.group(3)
        if kind and not _card_can(index, kind):
            continue
        if "emeet" in (name + desc).lower():
            return name
        if usb is None and "usb" in desc.lower():
            usb = name
        if jack is None and re.search(r"headphones|bcm2835", (name + " " + desc).lower()):
            jack = name
    return usb or (jack if kind == "playback" else None)


_pulse_sink = None   # the speaker PulseAudio plays on, once pulse_devices() picked it


def pulse_devices():
    """When the desktop's PulseAudio is running it holds the EMEET ("Device or resource busy"),
    so go through it: point its default speaker and mic at the EMEET and use ALSA's "pulse" device."""
    try:
        sinks = subprocess.run(["pactl", "list", "short", "sinks"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=5).stdout.decode()
        sources = subprocess.run(["pactl", "list", "short", "sources"], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=5).stdout.decode()
    except (OSError, subprocess.SubprocessError):
        return None
    if not sinks.strip():
        return None

    def pick(listing, skip_monitor=False, wants=("emeet", "usb")):
        names = [line.split("\t")[1] for line in listing.splitlines() if "\t" in line]
        if skip_monitor:
            names = [n for n in names if not n.endswith(".monitor")]
        for want in wants:
            for n in names:
                if want in n.lower():
                    return n
        return None
    # A USB mic has no speaker: then the Pi's headphone jack (bcm2835), not HDMI.
    sink = pick(sinks, wants=("emeet", "usb", "bcm2835", "headphones", "analog"))
    source = pick(sources, skip_monitor=True)
    if sink:
        global _pulse_sink
        _pulse_sink = sink
        os.environ["PULSE_SINK"] = sink
    if source:
        os.environ["PULSE_SOURCE"] = source
    # The desktop can leave the speakerphone muted or at 0% (then he's silent and hears only
    # silence, which Whisper turns into "you"): unmute both and turn them up.
    for kind, name in (("sink", sink), ("source", source)):
        if name:
            for args in (["set-{}-mute".format(kind), name, "0"], ["set-{}-volume".format(kind), name, "100%"]):
                try:
                    subprocess.run(["pactl"] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass
    log("using PulseAudio: speaker {} | mic {}".format(sink or "default", source or "default"))
    return "pulse", "pulse"


def devices():
    if os.getenv("HUB_MIC") or os.getenv("HUB_SPEAKER") or not pulse_devices():
        mic, speaker = find_card("capture"), find_card("playback")
        return (os.getenv("HUB_MIC", "plughw:CARD={}".format(mic) if mic else "default"),
                os.getenv("HUB_SPEAKER", "plughw:CARD={}".format(speaker) if speaker else "default"))
    return "pulse", "pulse"


class Mic:
    """16 kHz mono from arecord, read in 80 ms chunks."""

    def __init__(self, device):
        self.device = device
        self.proc = None
        self.open()

    def open(self):
        self.proc = subprocess.Popen(["arecord", "-q", "-D", self.device, "-f", "S16_LE", "-r", str(RATE),
                                      "-c", "1", "-t", "raw"], stdout=subprocess.PIPE)

    def read(self):
        data = self.proc.stdout.read(CHUNK * 2)
        if len(data) < CHUNK * 2:
            self.fails = getattr(self, "fails", 0) + 1
            if self.fails in (1, 5) or self.fails % 60 == 0:
                log("the microphone stopped (unplugged or busy); trying again")
            self.proc.kill()
            if self.fails >= 3:
                # At boot the sound card or PulseAudio may not have been ready when we picked the
                # devices: start over (systemd restarts us in 5 s) so they're picked again.
                log("still no microphone: restarting to look for the speakerphone again")
                os._exit(3)
            time.sleep(min(10, self.fails))
            self.open()
            return np.zeros(CHUNK, dtype=np.int16)
        if getattr(self, "fails", 0):
            log("microphone is back")
            self.fails = 0
        return np.frombuffer(data, dtype=np.int16)

    def drain(self, seconds):
        for _ in range(int(seconds * RATE / CHUNK)):
            self.read()


def loudness(chunk):
    return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))


# How loud a chunk must be to count as him talking. 400 suits the EMEET speakerphone; a cheap USB
# mic can be much quieter, so each "Hey Jarvis" (spotted by the model, with no loudness bar)
# teaches the hub how loud he is, and the bar moves to a share of that. Saved in hub.json.
SPEECH_FLOOR = 400.0
FLOOR_MIN, FLOOR_MAX, FLOOR_SHARE = 60.0, 400.0, 0.3


def learn_floor(voice_level):
    """The bar for this mic, from how loud he was saying the wake word. (The room's hum, times 3,
    stays a second bar on top: see record().)"""
    return max(FLOOR_MIN, min(FLOOR_MAX, voice_level * FLOOR_SHARE))


def record(mic, noise, start_wait=5.0, max_seconds=15.0):
    """What he says next, until he stops talking. None if he says nothing."""
    level = max(SPEECH_FLOOR, noise * 3)
    chunks, heard, quiet, waited = [], False, 0.0, 0.0
    step = CHUNK / RATE
    while True:
        c = mic.read()
        loud = loudness(c) > level
        if heard:
            chunks.append(c)
            quiet = 0.0 if loud else quiet + step
            if quiet > 0.65 or len(chunks) * step > max_seconds:
                break
        elif loud:
            heard = True
            chunks.append(c)
        else:
            waited += step
            chunks = (chunks + [c])[-3:]  # a little from just before he started
            if waited > start_wait:
                return None
    return np.concatenate(chunks)


def to_wav(samples, rate=RATE):
    buf = io.BytesIO()
    w = wave.open(buf, "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(rate)
    w.writeframes(samples.astype(np.int16).tobytes())
    w.close()
    return buf.getvalue()


_local_whisper = None


PC_HEAR = None   # set by the Hub: the PC's Whisper, used first while the PC is on (local and accurate)


def transcribe(samples, keys, short=False):
    """His words: the PC's Whisper while it's on, else Groq's, else the Pi's tiny one.
    short: a word or two said alone (checked for his name)."""
    if PC_HEAR is not None:
        try:
            text = PC_HEAR(samples, short)
            if text and text.strip():
                return text
            if text is not None:
                log("PC transcription was empty; retrying on the Pi")
                keys = {}  # retry locally, including when the PC heard only noise
        except Exception as e:
            log("PC didn't hear it:", e)
    if keys.get("GROQ_API_KEY"):
        try:
            r = requests.post(GROQ_STT, timeout=(3, 15), headers={"Authorization": "Bearer " + keys["GROQ_API_KEY"]},
                              files={"file": ("speech.wav", to_wav(samples), "audio/wav")},
                              data={"model": "whisper-large-v3-turbo"})
            if r.ok:
                return (r.json().get("text") or "").strip()
            log("Groq Whisper:", r.status_code, r.text[:100])
        except (requests.RequestException, ValueError) as e:
            log("Groq Whisper failed:", e)
    global _local_whisper
    try:
        if _local_whisper is None:
            from faster_whisper import WhisperModel
            _local_whisper = WhisperModel("tiny.en", device="cpu", compute_type="int8")
        segs, _ = _local_whisper.transcribe(samples.astype(np.float32) / 32768.0, language="en", beam_size=1)
        return " ".join(s.text for s in segs).strip()
    except Exception as e:
        log("no local speech-to-text ({}: {}); it can only hear with a Groq key".format(type(e).__name__, e))
        return ""


# Calling him by name: "Klaus" / "Klaus" (and "Jarvis") said on its own, like on the PC.
_EN = (r"(?:klaus|claus|klause|clause|claws|klaws|klous|klouse|clouse|klaas|klauss|jarvis|jervis|javis)")
# Whisper also writes "Hey Klaus" as "Hey, close." These count only after hey/hi/ok, so that
# "close the blinds" or "class starts at nine" never wakes him.
_GREETED = r"(?:close|closs|klose|class|clouds)"
_GREETING = r"(?:hey|hi|ok|okay|yo)"
NAME = re.compile(r"^(?:" + _GREETING + r"\s+)?(" + _EN + r")$|^" + _GREETING + r"\s+(" + _GREETED + r")$")


def name_then_request(text):
    """("rest of the sentence") when he starts with his name: "Klaus, turn the lights off" -> "turn the lights
    off". "" when it's only the name, None when it doesn't start with the name."""
    t = re.sub(r"[^a-z0-9%' ]", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:i'?m|um|uh|oh) ", "", t)
    m = re.match(r"(?:(?:hey|hi|ok|okay|yo)\s+)?(?:" + _EN + r")(?: (?:" + _EN + r"))*\b",
                 t) or re.match(_GREETING + r"\s+" + _GREETED + r"\b", t)
    if not m:
        n = _fuzzy_prefix(t)
        return t[n:].strip() if n else None
    return t[m.end():].strip()


def sounds_like_name(words):
    """Whisper's near misses of "Klaus" ("klaws", "kla us"): one or two words, glued."""
    w = "".join(words)
    if not 4 <= len(w) <= 9 or not w.isalpha():
        return False
    return any(difflib.SequenceMatcher(None, w, n).ratio() >= 0.76 for n in ("klaus",))


def _fuzzy_prefix(t):
    """Length of a fuzzy "Klaus" at the start of t (after hey/hi/ok), or 0."""
    words = t.split()
    start = 1 if words[:1] and words[0] in ("hey", "hi", "ok", "okay", "yo") else 0
    for n in (2, 1):
        if len(words) >= start + n and sounds_like_name(words[start:start + n]):
            return len(" ".join(words[:start + n]))
    return 0


def request_then_name(text):
    """("good morning") for "Good morning, Klaus": a short request that ends with his name. Else None."""
    t = re.sub(r"[^a-z0-9%' ]", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    m = re.search(r"\b(?:" + _EN + r")$", t)
    cut = m.start() if m else None
    if cut is None:
        words = t.split()
        for n in (2, 1):
            if len(words) > n and sounds_like_name(words[-n:]):
                cut = len(" ".join(words[:-n]))
                break
    if cut is None or not t[:cut].strip():
        return None
    return re.sub(r"\b(?:hey|hi|ok|okay)$", "", t[:cut].strip()).strip() or None


def is_name(text):
    t = re.sub(r"[^a-z\u0620-\u064a\u0430-\u044f ]", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    return bool(NAME.match(t)) or (0 < len(t.split()) <= 3 and _fuzzy_prefix(t) == len(t))


# What Whisper "hears" in silence or noise: never a request.
NOISE_TEXT = re.compile(r"^(?:thank you|thanks for watching|you|bye|oh|uh|um|hmm|okay|ok|so|yeah|"
                        r"subtitles by.*|\.+)$")


def addressed(text, last_reply=""):
    """False for noise, Whisper's silence phrases, and his own reply heard back from the speaker."""
    t = re.sub(r"[^\w\s']", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    if len(t.replace(" ", "")) < 2 or NOISE_TEXT.match(t):
        return False
    said = re.sub(r"[^\w\s']", " ", (last_reply or "").lower()).split()
    words = t.split()
    if said and len(words) >= 5:  # a run of his own reply, word for word: his voice coming back
        m = difflib.SequenceMatcher(None, words, said, autojunk=False).find_longest_match(0, len(words), 0, len(said))
        if m.size / len(words) > 0.7:
            return False
    return True  # short answers like "set it for 7" are him, even if they repeat a suggestion


SUGGESTS = re.compile(r"\b(?:instead|suggest|recommend|would you like|shall i|should i|want me to|"
                      r"how about|or would|better (?:to|if|idea)|i'd (?:go|say|rather))\b", re.I)


def invites_answer(reply):
    """His reply asked something or suggested something: his answer is coming."""
    r = (reply or "").strip()
    return r.endswith("?") or bool(SUGGESTS.search(r))


CARRY_ON = re.compile(r"^(?:and|also|then|what about|how about|ok(?:ay)? and|actually|wait|oh and|one more)\b")


def talking_to_me(text, last_reply="", keys=None, ask=None):
    """During the follow-up window: was this said to Klaus, or to someone else in the room?
    Free rules first; only when they can't tell, a one-word yes/no from Groq's small free model."""
    if not addressed(text, last_reply):
        return False
    t = _clean(text)
    if name_then_request(text) is not None or request_then_name(text) is not None:
        return True  # used his name
    if invites_answer(last_reply):
        return True  # answering his question or suggestion
    if CARRY_ON.match(t):
        return True  # "and the weather?"
    verdict = (ask or _judge)(text, last_reply, keys or {})
    if verdict is None:  # no key or no internet: short follow-ups are usually for him
        return len(t.split()) <= 8
    return verdict


def _judge(text, last_reply, keys):
    key = keys.get("GROQ_API_KEY")
    if not key:
        return None
    body = {"model": JUDGE[1], "max_tokens": 2, "temperature": 0,
            "messages": [{"role": "system", "content": JUDGE_PROMPT.format(last=(last_reply or "")[:200])},
                         {"role": "user", "content": text[:300]}]}
    try:
        r = requests.post(JUDGE[0], json=body, timeout=(3, 4), headers={"Authorization": "Bearer " + key})
        word = r.json()["choices"][0]["message"]["content"].strip().lower()
    except Exception as e:
        log("talking-to-me check failed:", e)
        return None
    log("talking to me? {} ({!r})".format(word, text))
    return word.startswith("y")


class NameSpotter:
    """Finds a short phrase said on its own (a pause, 0.25-4 s of speech, a pause): the shape of
    someone calling "Klaus", or a quick command with his name ("good morning, Klaus").
    feed() returns its audio when it ends."""
    PAUSE = 5        # chunks of quiet (0.4 s) before and after
    MIN, MAX = 3, 100  # 0.24 s to 8 s of speech ("Klaus, set my alarm for 7:30 on weekdays and lights off")

    def __init__(self):
        self.speech, self.quiet, self.after, self.too_long = [], self.PAUSE, 0, False
        self.before = None

    def feed(self, chunk, speaking):
        if speaking:
            if not self.speech:
                self.too_long = self.quiet < self.PAUSE  # no pause before: part of a sentence
            self.speech.append(chunk)
            self.after = 0
            if len(self.speech) > self.MAX:
                self.too_long = True
            return None
        self.quiet += 1
        if not self.speech:
            self.before = chunk
            return None
        self.after += 1
        if self.after < self.PAUSE:
            self.speech.append(chunk)
            return None
        word = None
        if not self.too_long and len(self.speech) - self.after + 1 >= self.MIN:
            word = np.concatenate(([self.before] if self.before is not None else []) + self.speech)
        self.speech, self.quiet, self.after, self.too_long = [], self.after, 0, False
        return word


# The PC's offline voice, made on the Pi: Kokoro (kokoro-onnx, MIT) with the same voice and
# effect as config.py's OFFLINE_VOICE and VOICE_FX. The small model (~90 MB): the Pi 4 is slow.
KOKORO_DIR = os.path.join(HUB_DIR, "voices")
KOKORO_FILES = ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin")


def local_voice():
    """The PC's offline voice: (Kokoro voice id, speed boost, effect(audio, rate)), or None."""
    try:
        import config
        from audio import voice_fx
        voice = config.OFFLINE_VOICES.get(config.OFFLINE_VOICE, config.OFFLINE_VOICE)
    except Exception as e:
        log("no PC voice settings ({}: {})".format(type(e).__name__, e))
        return None
    if "-" in voice or "_" not in voice:   # a Piper voice ("en_GB-alan-medium"): not made here
        return None
    return voice, voice_fx.speed_boost(), voice_fx.apply


KOKORO_THREADS = 2   # of the Pi's 4 cores: the other two keep listening for the wake word


def load_kokoro(model, voices):
    from kokoro_onnx import Kokoro
    try:
        import onnxruntime as rt
        opts = rt.SessionOptions()
        opts.intra_op_num_threads, opts.inter_op_num_threads = KOKORO_THREADS, 1
        session = rt.InferenceSession(model, sess_options=opts, providers=["CPUExecutionProvider"])
        return Kokoro.from_session(session, voices)
    except (ImportError, AttributeError, TypeError):
        return Kokoro(model, voices)


def split_sentences(text):
    parts = re.split(r"(?<=[.!?;])\s+", (text or "").strip())
    return [p for p in parts if p.strip()]


class Voice:
    def __init__(self, device, keys=None, pc=None):
        self.device = device
        self.pc = pc   # while the PC is on it makes the voice (the Pi 4 needs ~5 s a sentence)
        self._own_key, self.voice, self.model = fish_settings()
        self._keys = keys   # the keys the PC shared when they paired (the Fish key lives in its .env now)
        self.fish_failed_at = 0
        self.replies, self.last_reply = {}, None   # text: (pcm, rate)
        self._kokoro, self._kokoro_tried, self._kokoro_lock = None, False, threading.Lock()

    @property
    def key(self):
        if self._own_key:
            return self._own_key
        try:
            return (self._keys() if self._keys else {}).get("FISH_API_KEY") or None
        except Exception:
            return None

    @key.setter
    def key(self, value):
        self._own_key = value

    def say(self, text):
        log("Klaus:", text)
        oled.show("speaking", text)
        if self.key and time.time() < self.fish_failed_at:
            pass  # Fish failed a moment ago: local voice until it's time to try again
        elif self.key:
            try:
                if self._fish_stream(text):
                    return
            except (requests.RequestException, OSError, subprocess.SubprocessError) as e:
                log("Fish Audio failed:", e)
            self.fish_failed_at = time.time() + getattr(self, "fish_backoff", 300)
        if self._say_from_pc(text) or self._say_kokoro(text):
            return
        try:
            out = subprocess.run(["espeak-ng", "-v", "en-gb", "-s", "165", "--stdout", text],
                                 stdout=subprocess.PIPE, timeout=60).stdout
            subprocess.run(["aplay", "-q", "-D", self.device], input=out, timeout=120)
        except (OSError, subprocess.SubprocessError) as e:
            log("couldn't speak:", e)

    def _say_from_pc(self, text):
        pc = getattr(self, "pc", None)
        got = pc.speak(text) if pc is not None else None
        if not got:
            return False
        try:
            self._play(*got)
            return True
        except (OSError, subprocess.SubprocessError) as e:
            log("couldn't play the PC's voice:", e)
            return False

    def kokoro(self):
        """(model, voice, speed, effect) for the PC's offline voice, or None (not installed: espeak)."""
        if not hasattr(self, "_kokoro_lock"):   # made without __init__ (tests)
            self._kokoro, self._kokoro_tried, self._kokoro_lock = None, False, threading.Lock()
        with self._kokoro_lock:
            if not self._kokoro_tried:
                self._kokoro_tried = True
                settings = local_voice()
                model, voices = (os.path.join(KOKORO_DIR, f) for f in KOKORO_FILES)
                if settings and os.path.exists(model) and os.path.exists(voices):
                    try:
                        self._kokoro = (load_kokoro(model, voices),) + settings
                        log("voice: Kokoro {} (the PC's offline voice)".format(settings[0]))
                    except Exception as e:
                        log("Kokoro voice didn't load ({}: {}); using espeak".format(type(e).__name__, e))
                elif settings:
                    log("Kokoro voice not installed (re-run install_nano.sh); using espeak")
            return self._kokoro

    def kokoro_pcm(self, text):
        """(int16 pcm bytes, rate) in the PC's offline voice, or None."""
        k = self.kokoro()
        if k is None:
            return None
        model, voice, speed, effect = k
        samples, rate = model.create(text, voice=voice, speed=min(2.0, speed),
                                     lang="en-gb" if voice.startswith("b") else "en-us")
        audio = (np.clip(np.asarray(samples, dtype=np.float32), -1, 1) * 32767).astype(np.int16)
        audio, rate = effect(audio, rate)
        return audio.tobytes(), rate

    def _say_kokoro(self, text):
        """Speak sentence by sentence: the next one is made while this one plays (the Pi needs the head start)."""
        if self.kokoro() is None:
            return False
        sentences = split_sentences(text)
        made = queue.Queue(maxsize=2)

        def make():
            try:
                for sentence in sentences:
                    made.put(self.kokoro_pcm(sentence))
            except Exception as e:
                log("Kokoro failed ({}: {})".format(type(e).__name__, e))
            made.put(None)

        threading.Thread(target=make, daemon=True, name="kokoro").start()
        player, started = None, time.time()
        try:
            while True:
                got = made.get(timeout=120)
                if got is None:
                    break
                pcm, rate = got
                if player is None:
                    log("Kokoro: first sentence ready in {:.1f}s".format(time.time() - started))
                    player = subprocess.Popen(["aplay", "-q", "-D", self.device, "-f", "S16_LE", "-r", str(rate),
                                               "-c", "1", "-t", "raw"], stdin=subprocess.PIPE)
                player.stdin.write(pcm)
                player.stdin.flush()
        except (queue.Empty, OSError, subprocess.SubprocessError) as e:
            log("Kokoro playback failed:", e)
        finally:
            if player is not None:
                try:
                    player.stdin.close()
                except OSError:
                    pass
                try:
                    player.wait(timeout=300)
                except subprocess.SubprocessError:
                    player.kill()
        return player is not None

    def _fish_stream(self, text):
        """Speak while Fish is still making the audio (starts ~1 s sooner than waiting for all of it)."""
        with requests.post(FISH_URL, timeout=(4, 8), stream=True,
                           headers={"Authorization": "Bearer " + self.key, "model": self.model},
                           json={"text": text, "reference_id": self.voice, "format": "pcm",
                                 "sample_rate": 44100, "latency": "balanced"}) as r:
            if not r.ok or "json" in r.headers.get("content-type", ""):
                if r.status_code in (401, 402, 403):  # key or credits: no point trying every reply
                    log("Fish Audio said {} (key or credits used up?): using the local voice for 30 min. {}".format(
                        r.status_code, r.text[:120]))
                    self.fish_backoff = 1800
                else:
                    log("Fish Audio:", r.status_code, r.text[:100])
                    self.fish_backoff = 300
                return False
            player, buf = None, b""
            try:
                for chunk in r.iter_content(4096):
                    if player is None:
                        buf += chunk
                        if len(buf) < 44100:  # half a second banked so it doesn't stutter
                            continue
                        player = subprocess.Popen(["aplay", "-q", "-D", self.device, "-f", "S16_LE", "-r", "44100",
                                                   "-c", "1", "-t", "raw"], stdin=subprocess.PIPE)
                        chunk, buf = buf, b""
                    player.stdin.write(chunk)
                if player is None:
                    if not buf:
                        return False
                    self._play(buf, 44100)
                    return True
            finally:
                if player is not None:
                    try:
                        player.stdin.close()
                    except OSError:
                        pass
                    player.wait(timeout=300)
            return True

    def _play(self, pcm, rate):
        subprocess.run(["aplay", "-q", "-D", self.device, "-f", "S16_LE", "-r", str(rate), "-c", "1", "-t", "raw"],
                       input=pcm, timeout=300)

    def _fish_pcm(self, text):
        r = requests.post(FISH_URL, timeout=(4, 30), headers={"Authorization": "Bearer " + self.key, "model": self.model},
                          json={"text": text, "reference_id": self.voice, "format": "pcm",
                                "sample_rate": 44100, "latency": "balanced"})
        return r.content if r.ok and r.content else None

    def prepare_replies(self):
        """Make "Yes, sir?" and friends once in the Klaus voice and keep them on disk."""
        folder = os.path.join(HUB_DIR, "wake_replies")
        os.makedirs(folder, exist_ok=True)
        fish = bool(self.key)
        pc = getattr(self, "pc", None)
        if not fish and pc is not None:   # give the PC a moment to be found: it makes them in no time
            for _ in range(30):
                if getattr(pc, "is_up", False):
                    break
                time.sleep(1)
        from_pc = not fish and pc is not None and getattr(pc, "is_up", False)
        local = None if fish else self.kokoro()
        if local is not None:
            voice_name = "kokoro-" + local[1]
        else:
            voice_name = self.voice   # Fish (the name is kept as it was, so made replies stay)
        for text in WAKE_REPLIES:
            path = os.path.join(folder, hashlib.sha1("{}|{}".format(voice_name, text).encode()).hexdigest()[:16] + ".pcm")
            rate = 44100
            if local is not None:
                path, rate = path[:-4] + ".24k.pcm", 24000
            if not os.path.exists(path) and (fish or local is not None):
                try:
                    if fish:
                        pcm = self._fish_pcm(text)
                    else:
                        got = (from_pc and pc.speak(text)) or self.kokoro_pcm(text)
                        pcm, rate = got   # Kokoro makes 24 kHz on both; the effect keeps it
                    if pcm:
                        with open(path + ".tmp", "wb") as f:
                            f.write(pcm)
                        os.replace(path + ".tmp", path)
                except Exception as e:
                    log("wake reply not made ({})".format(e))
            if os.path.exists(path):
                with open(path, "rb") as f:
                    self.replies[text] = (f.read(), rate)
        log("{} wake replies ready".format(len(self.replies)))

    def reply(self):
        """Answer the wake word with a short "Sir?" (cached Klaus voice, else espeak-ng, else a beep)."""
        text = random.choice([t for t in WAKE_REPLIES if t != self.last_reply] or list(WAKE_REPLIES))
        self.last_reply = text
        try:
            if text in self.replies:
                self._play(*self.replies[text])
                return
            out = subprocess.run(["espeak-ng", "-v", "en-gb", "-s", "165", "--stdout", text],
                                 stdout=subprocess.PIPE, timeout=10).stdout
            if out:
                subprocess.run(["aplay", "-q", "-D", self.device], input=out, timeout=10)
                return
        except (OSError, subprocess.SubprocessError):
            pass
        self.chime()

    def chime(self):
        t = np.arange(int(RATE * 0.12)) / RATE
        tone = np.concatenate([np.sin(2 * np.pi * 880 * t), np.sin(2 * np.pi * 1320 * t)]) * 6000
        try:
            self._play(tone.astype(np.int16).tobytes(), RATE)
        except (OSError, subprocess.SubprocessError):
            pass


# ---------- the loop ----------

LIGHT_FOLLOW = 90   # seconds after a light command when "turn blue" / "off" / "dim it" still means the lights


def light_follow_up(text):
    """The light command in a short follow-up that doesn't say "lights" ("turn blue", "make it red",
    "off", "dim it to 20"), or None."""
    bare = re.sub(r"^(?:and |then |also |now |ok |okay )*(?:can you |could you |please )?"
                  r"(?:set|turn|make|change|put|dim|go|switch)?\s*(?:it|them|those|that)?\s*(?:to |into )?",
                  "", _clean(text).strip(" .!?,"))
    if not bare or len(bare.split()) > 3:
        return None
    return govee.parse("turn the lights " + bare) or govee.parse("set the lights " + bare)


class Hub:
    def __init__(self):
        self.started = time.time()
        self.state = load_state()
        if not self.state.get("id"):
            self.state["id"] = uuid.uuid4().hex
            save_state(self.state)
        self.pc = PC(self.state)
        self.brain = FreeBrain(self.state)
        mic_dev, spk_dev = devices()
        log("microphone", mic_dev, "| speaker", spk_dev)
        self.voice = Voice(spk_dev, self.brain.keys, self.pc)
        global PC_HEAR
        PC_HEAR = self.pc.hear
        self.mic = Mic(mic_dev)
        self.noise = 300.0
        global SPEECH_FLOOR
        try:
            SPEECH_FLOOR = float(os.getenv("HUB_SPEECH_LEVEL") or self.state.get("speech_floor") or SPEECH_FLOOR)
        except ValueError:
            pass
        log("speech counts above loudness {:.0f} (say \"Hey Jarvis\" to fit it to this mic)".format(SPEECH_FLOOR))
        self.activity = hub_tasks.ActivityLog(HUB_DIR)
        self.calendar = hub_tasks.CalendarHelper(HUB_DIR, self.activity, self.brain.keys, week_events, icloud_add,
                                                 self.ping)
        self.alarm_due = threading.Event()    # the wake-up alarm's time came: the main loop rings it
        self.alarm_stop = threading.Event()   # the manual-off button was pressed
        self.alarm_button = None

    def fit_floor(self, voice_level):
        """He just said "Hey Jarvis" this loud: fit the speech bar to this mic and save it."""
        global SPEECH_FLOOR
        if os.getenv("HUB_SPEECH_LEVEL"):
            return
        new = learn_floor(voice_level)
        if abs(new - SPEECH_FLOOR) > 0.15 * SPEECH_FLOOR:
            log("speech level fitted to this mic: {:.0f} -> {:.0f} (his voice {:.0f})".format(
                SPEECH_FLOOR, new, voice_level))
            SPEECH_FLOOR = new
            self.state["speech_floor"] = round(new)
            save_state(self.state)

    def ping(self, text):
        """A Telegram message to him (important email and the like)."""
        keys = self.brain.keys()
        token = keys.get("TELEGRAM_BOT_TOKEN")
        for chat in hub_telegram.allowed_ids(keys) if token else ():
            try:
                hub_telegram.send(token, chat, text)
            except Exception as e:
                log("telegram ping failed: {}".format(e))

    def report(self):
        """What it did on its own since he last asked."""
        said = hub_tasks.report(self.activity, self.brain.keys())
        ask = self.calendar.question()
        if ask and said.startswith("Nothing new"):
            return ask
        return (said + " " + ask).strip()

    def update_now(self, restart_in=0):
        """Install the newest release (no pip: re-run install_nano.sh for new packages), then restart.
        What to say, or None if there's nothing new."""
        state = updater.load(UPDATE_STATE)
        note = updater.update(state, pip=False)
        if not note:
            return None
        state["note"] = note
        updater.save(UPDATE_STATE, state)
        threading.Timer(restart_in, updater.restart).start()
        return "Updating now, sir. Back in a moment."

    def nightly_updates(self):
        last = None
        while True:
            time.sleep(300)
            now = datetime.now()
            if now.hour == UPDATE_HOUR and last != now.date():
                last = now.date()
                try:
                    self.update_now()
                except Exception as e:
                    log("update failed: {}".format(e))

    def answer(self, text):
        """Answer one request and log it for the Stats page (PC-answered ones are logged on the PC)."""
        t0, self.brain.used, self.via_pc = time.time(), {}, False
        reply = self._answer(text)
        if not self.via_pc:
            entry = {"t": t0, "dev": "hub", "q": (text or "")[:120], "models": dict(self.brain.used),
                     "ms": int((time.time() - t0) * 1000)}
            if not entry["models"]:
                entry["nomodel"] = True
            stats_log.record(STATS_FILE, entry)
        return reply

    def stats(self, days=7):
        """For the phone's Stats page: the hub's requests plus the PC's (when it's on)."""
        since = time.time() - days * 86400
        pc = [e for e in self._pc_entries() if isinstance(e, dict) and e.get("t", 0) >= since]
        s = stats_log.summarize(stats_log.merge(stats_log.load(STATS_FILE, days), pc))
        s["live"] = self.live()
        return s

    def _pc_entries(self):
        """The PC's request log, fetched at most every 15 s (the page refreshes often)."""
        got = getattr(self, "_pc_cache", None)
        if not got or time.time() - got[0] > 15:
            got = self._pc_cache = (time.time(), self.pc.stats())
        return got[1]

    def live(self):
        """Right-now status for the Stats page: cheap reads only (no network calls)."""
        now = time.time()
        timers = sorted((w, label) for w, label in _timers if w > now)
        pc = getattr(self, "pc", None)
        seen = getattr(pc, "seen_at", 0)
        out = {"hub_up_s": int(now - getattr(self, "started", now)),
               "pc_online": self._pc_up(), "pc_seen_s": int(now - seen) if seen else None,
               "pc_reason": getattr(pc, "reason", "") if pc else "", "pc_addr": getattr(pc, "addr", None) if pc else None,
               "version": _version(),
               "timers": [[label, int(w - now)] for w, label in timers[:5]],
               "playing": music.now_playing() or ""}
        out.update(_device_health())
        return out

    def _pc_up(self):
        pc = getattr(self, "pc", None)
        recent = getattr(pc, "_heartbeat_recent", None)
        return bool(pc and ((recent and recent()) or getattr(pc, "is_up", False)))

    def _answer(self, text):
        if UPDATE_ASK.search(_clean(text)):
            return self.update_now(restart_in=6) or "I'm already up to date, sir."
        calendar = getattr(self, "calendar", None)
        reply = calendar and calendar.answer(_clean(text))  # his yes/no to adding study time
        if reply:
            return reply
        if calendar and hub_tasks.PLAN_ASK.search(_clean(text)):
            return calendar.suggest()
        if hub_tasks.REPORT_ASK.search(_clean(text)):
            return self.report()
        if WAKE_PC_ASK.search(text or ""):
            if self.pc.up():
                return "Your PC is already on, sir."
            if not self.pc.mac():
                return ("I don't know your PC's network card yet, sir. Turn it on once while I'm running "
                        "and I'll remember it.")
            return ("Your PC is up, sir." if self.pc.wake(said=lambda: self.voice.say("Turning on your PC, sir."))
                    else "I sent the wake signal, but your PC hasn't answered yet, sir.")
        whole = self.macro(text) or (music.handle(text) if music.PLAY.match(music._words(text)) else None)
        if whole:  # "play rock and roll" is one song, not two commands
            return whole
        parts = split_commands(text)
        replies, rest, light = [], [], False
        for part in parts:
            reply, light = self._local(part, light)
            if reply:
                replies.append(reply)
            else:
                rest.append(part)
        if rest:
            replies.append(self._remote(text if len(rest) == len(parts) else " and ".join(rest)))
        return " ".join(replies)

    def _local(self, part, after_light=False):
        """(reply, was it the light) for one command the hub can do itself; (None, False) if not."""
        reply = self.macro(part) or music.handle(part)
        if reply:
            return reply, False
        volume = speaker_volume_request(part)   # the room speaker; "the PC volume" goes on to the PC
        if volume:
            return change_speaker_volume(getattr(self.voice, "device", None), *volume), False
        key = self.brain.keys().get("GOVEE_API_KEY")
        found = govee.parse(part)
        if not found and (after_light or time.time() - getattr(self, "light_at", 0) < LIGHT_FOLLOW):
            found = light_follow_up(part)   # "turn the lights on and set to 50%", or "now blue" just after
        if found:
            self.light_at = time.time()
            return govee.run(found, key), True
        return fixed_command(part, speak=self.voice.say, keys=self.brain.keys()), False

    def wake_early(self):
        """He called me and the PC is off: start waking it now, so it's coming up while he talks.
        HUB_WAKE_ON_NAME=0: wake it only when a request needs it."""
        if (os.getenv("HUB_WAKE_ON_NAME") or env_keys().get("HUB_WAKE_ON_NAME") or "1") == "0":
            return
        waking = getattr(self, "waking", None)
        if (waking is not None and waking.is_alive()) or self.pc.up() or not self.pc.mac():
            return
        log("called while the PC is off: waking it")
        self.waking = threading.Thread(target=self.pc.wake, daemon=True, name="wake-pc")
        self.waking.start()

    def _wake_wait(self):
        """How long a question waits for a sleeping PC: briefly when a free brain on the Pi can answer
        instead, else the full WAKE_WAIT, because then the PC is the only brain there is."""
        keys = getattr(getattr(self, "brain", None), "keys", None)
        backup = keys is not None and any(keys().get(name) for name, _, _ in FREE)
        return REPLY_WAKE_WAIT if backup and online() else WAKE_WAIT

    def _remote(self, text):
        up = self.pc.up()
        waking = getattr(self, "waking", None)
        if not up and waking is not None and waking.is_alive():   # woken when he called me: wait for it
            self.voice.say("Your PC is waking up, sir. One moment.")
            waking.join(self._wake_wait())
            up = self.pc.up()
        elif not up and getattr(self.pc, "mac", lambda: None)():   # the PC does the thinking: wake it
            up = self.pc.wake(wait=self._wake_wait(),
                              said=lambda: self.voice.say("Waking your PC, sir. One moment."))
        if up:
            reply = self.pc.ask(text)
            if reply is not None:
                self.via_pc = True
                return reply
        if online():
            reply = self.brain.think(text)
            keys = getattr(self.brain, "keys", None)
            if not reply and keys is not None and not any(keys().get(name) for name, _, _ in FREE):
                return ("Your PC isn't answering, sir, and I have no free brain key, so I can't answer that one. "
                        "I can still do the time, timers, your alarm and the lights.")
            reply = reply or "Sorry sir, the free brains are all busy. Try me again in a minute."
            if THINK_HARD.search(text):  # Claude Code lives on the PC
                reply = "Your PC is off, so I can't think hard with Claude. My best with the free brain: " + reply
            return reply
        return OFFLINE

    def macro(self, text):
        """A routine ("set the mood", "I'm going to sleep now"...): the reply, or None."""
        name = which_macro(text)
        if not name:
            return None
        key = self.brain.keys().get("GOVEE_API_KEY")

        def light(*steps):
            for action, value in steps:
                try:
                    govee.control(action, value, key)
                except Exception as e:
                    log("light: {}".format(e))
        log("routine:", name)
        if name == "sleep":
            light(("off", None))
            music.play(SLEEP_VIDEO)
            return "Good night, sir. Sleep well."
        if name == "mood":
            light(("colour", "red"), ("brightness", 15))
            music.play("slow jams r&b playlist")
            return "Setting the mood, sir."
        if name == "focus":
            light(("kelvin", 6500), ("brightness", 100))
            music.play("lofi hip hop study mix")
            return "Focus mode, sir. Good luck."
        if name == "party":
            light(("colour", "purple"), ("brightness", 100))
            music.play("party hits mix")
            return "Party mode, sir!"
        if name == "movie":
            music.stop_music()
            light(("colour", "blue"), ("brightness", 5))
            return "Enjoy the movie, sir."
        if name == "leaving":
            music.stop_music()
            light(("off", None))
            return self._brief("I'm heading out. In one or two short sentences: the weather now and whether I need "
                               "a jacket or umbrella.", "See you later, sir.")
        if name == "home":
            light(("on", None), ("kelvin", 2700), ("brightness", 70))
            welcome = self._brief("I just got home. Welcome me back in one short sentence and mention anything on "
                                  "my calendar for the rest of today.", "Welcome home, sir.")
            news = self.report()
            return welcome if news.startswith("Nothing new") else welcome + " " + news
        # morning
        light(("on", None), ("kelvin", 4000), ("brightness", 100))
        return self._brief("Good morning! Give me a short morning briefing: today's weather, my calendar events "
                           "today and my unread emails. Three or four sentences.", "Good morning, sir.")

    def _brief(self, ask, fallback):
        try:
            if self.pc.up():
                reply = self.pc.ask(ask)
                if reply:
                    return reply
            if online():
                return self.brain.think(ask) or fallback
        except Exception as e:
            log("briefing: {}".format(e))
        return fallback

    # ---------- the wake-up alarm ----------

    def alarm_watch(self):
        """Every few seconds: is it time to wake him? (The main loop does the ringing, since it owns the mic.)"""
        while True:
            try:
                if alarm_clock.due(alarm_clock.load(ALARM_FILE)):
                    alarm_clock.mark_rang(ALARM_FILE)
                    log("alarm: time to wake him")
                    self.alarm_due.set()
            except Exception as e:
                log("alarm check failed: {}".format(e))
            time.sleep(5)

    def ring(self):
        """"Rise and shine, sir." until he says the catchphrase (then his day) or presses the button."""
        self.alarm_stop.clear()
        music.stop_music()
        end = time.time() + alarm_clock.MAX_MINUTES * 60
        try:
            while time.time() < end:
                if self.alarm_stop.is_set():
                    break
                oled.show("speaking", alarm_clock.RING_LINE)
                self.voice.chime()
                self.voice.say(alarm_clock.RING_LINE)
                self.mic.drain(0.6)  # skip the tail of his own voice from the speaker
                oled.show("listening")
                listen_until = time.time() + alarm_clock.LISTEN_SECONDS
                while time.time() < listen_until and not self.alarm_stop.is_set():
                    samples = record(self.mic, self.noise, start_wait=max(0.5, listen_until - time.time()),
                                     max_seconds=6)
                    if samples is None or self.alarm_stop.is_set():
                        break
                    heard = transcribe(samples, self.brain.keys())
                    log("alarm heard:", repr(heard))
                    if alarm_clock.is_catchphrase(heard):
                        log("alarm: catchphrase, good morning")
                        self.voice.say("Good morning, sir.")
                        self.voice.say(self.wake_briefing())
                        return
            if self.alarm_stop.is_set():
                log("alarm: stopped with the button")
                self.voice.say("Alarm off, sir.")
            else:
                log("alarm: no answer for {} minutes, stopping".format(alarm_clock.MAX_MINUTES))
        finally:
            self.alarm_stop.clear()
            oled.show("idle")

    def wake_briefing(self):
        """Weather, today's classes and what's due: from the PC when it's on, else a free brain, else his calendar."""
        keys = self.brain.keys()
        try:
            fallback = alarm_clock.offline_briefing(week_events(keys))
        except Exception as e:
            log("alarm briefing calendar: {}".format(e))
            fallback = "Have a good day, sir."
        return self._brief(alarm_clock.briefing_request(), fallback)

    def converse(self, first=None):
        """After his name: a real conversation. He keeps listening FOLLOW_UP seconds after each reply,
        and answers whatever in that window was said to him (talking_to_me) until it goes quiet.
        first: something he already said (a short request just after the last answer)."""
        oled.show("listening")
        try:
            self.wake_early()
        except Exception as e:
            log("couldn't start waking the PC:", e)
        if first is None:
            self.voice.reply()
            oled.show("listening")
        wait = 7.0
        try:
            self._converse(first, wait)
        finally:
            self.last_talk = time.time()
            oled.show("idle")

    def _converse(self, first, wait):
        """The first request (he said our name), then follow-ups while he keeps talking to us.
        Chatter to someone else is skipped without stretching the window."""
        asked_to_repeat = False
        following = False  # True after our first reply: from then on, check who he's talking to
        deadline = time.time() + wait
        while True:
            if first:
                text, first = first, None
            else:
                left = deadline - time.time()
                if left < 0.5:
                    return
                samples = record(self.mic, self.noise, start_wait=left)
                if samples is None:
                    return
                if not voice_id.is_owner(samples):
                    log("(voice ID: not his voice, ignored)")
                    continue
                keys = self.brain.keys()
                if not keys.get("GROQ_API_KEY"):
                    self.pc.up()  # not paired yet: pairing brings the Groq key used to hear him
                    keys = self.brain.keys()
                    if not keys.get("GROQ_API_KEY"):
                        log("no Groq key yet: start PC Klaus so the hub can pair, or put GROQ_API_KEY=gsk_... in "
                            + KEYS_FILE)
                t0 = time.time()
                oled.show("thinking")
                text = transcribe(samples, keys)
                oled.show("thinking", text)
                log("You:", text, "({:.1f}s to hear)".format(time.time() - t0))
            if not text and not following and not asked_to_repeat:
                # A wake and a recorded phrase, but neither recognizer got any words.
                self.voice.say("I didn't catch that. Say it once more?")
                self.mic.drain(0.2)
                oled.show("listening")
                asked_to_repeat = True
                deadline = time.time() + wait
                continue
            last = getattr(self, "last_reply", "")
            if following and not talking_to_me(text, last, self.brain.keys()):
                log("(not for me, still listening)")
                continue
            if not following and not addressed(text, last):
                log("(not for me)")
                return
            rest = name_then_request(text)
            if rest == "":  # just his name again: he's still there, greet and listen
                self.voice.reply()
                deadline = time.time() + 6.0
                continue
            if rest:
                text = rest
            if voice_id.FORGET.match(text):
                self.voice.say(voice_id.forget_reply())
                deadline = time.time() + 6.0
                continue
            if voice_id.LEARN.match(text):
                self.voice.say(voice_id.learn(self.voice.say,
                                              lambda: record(self.mic, self.noise, start_wait=8.0)))
                deadline = time.time() + 6.0
                continue
            if music.playing() and music.BARE_STOP.match(music._words(text)):
                self.voice.say(music.stop())
                return
            if re.fullmatch(r"(that's all|thanks?( you)?|never mind|stop|cancel|goodbye)\W*", text.lower().strip()):
                self.voice.say("Very good, sir.")
                return
            t0 = time.time()
            reply = self.answer(text)
            log("(answered in {:.1f}s)".format(time.time() - t0))
            if not reply:  # nothing to say (we heard the PC talking): keep listening for him
                log("(heard PC Klaus's own voice, still listening)")
                following = True
                continue
            self.last_reply = reply
            self.voice.say(reply)
            self.mic.drain(0.8)  # skip the tail of his own voice from the speaker
            following = True
            oled.show("listening")
            # after a question or a suggestion, give him time to think it over
            deadline = time.time() + FOLLOW_UP * (2 if invites_answer(reply) else 1)

    def run(self):
        from openwakeword.model import Model
        import openwakeword.utils
        try:
            openwakeword.utils.download_models(["hey_jarvis"])
        except Exception as e:
            log("couldn't download the wake word model ({}); using the copy on disk".format(e))
        # "Hey Klaus" / "Hey Klaus" once trained (wakewords/README.md): put the .onnx
        # files in ~/.jarvis-hub or the repo's wakewords folder. "Hey Jarvis" until then.
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        custom = [p for name in ("hey_klaus.onnx",)
                  for p in (os.path.join(HUB_DIR, name), os.path.join(here, "wakewords", name)) if os.path.exists(p)]
        model = Model(wakeword_models=["hey_jarvis"] + custom, inference_framework="onnx")
        threshold = float(os.getenv("HUB_WAKE_THRESHOLD", "0.5"))
        spotter = NameSpotter()
        threading.Thread(target=self.pc.watch, daemon=True).start()  # find/pair with the PC, keep checking
        threading.Thread(target=self.voice.prepare_replies, daemon=True).start()
        log("Hey Klaus detector:", "trained model + short phrases" if custom else "short phrases only",
            "(Hey Jarvis detector is active)")
        note = updater.pop_note(UPDATE_STATE)

        def hello():   # in the background: making it on the Pi takes seconds, and the mic must keep being read
            self.voice.say("Room hub online, sir.")
            if note:
                self.voice.say(note)
        threading.Thread(target=hello, daemon=True, name="hello").start()
        threading.Thread(target=self.nightly_updates, daemon=True).start()
        for k, v in env_keys().items():  # HUB_OLED_SH1106=1 and friends can live in keys.env
            if k.startswith("HUB_OLED"):
                os.environ.setdefault(k, v)
        oled.start(song=music.now_playing, log=log)
        threading.Thread(target=hub_telegram.loop, daemon=True,
                         args=(self.brain.keys, self.pc.up, self.answer, log, GROQ_STT)).start()
        watcher = hub_tasks.EmailWatcher(HUB_DIR, self.activity, self.brain.keys, self.ping, log)
        threading.Thread(target=watcher.loop, daemon=True, name="email-watch").start()
        threading.Thread(target=self.calendar.loop, daemon=True, name="calendar").start()
        govee.warm(self.brain.keys().get("GOVEE_API_KEY"))   # find the lights now, so the first command is quick
        phone_api.start(self.brain.keys(), os.path.join(HUB_DIR, "phone_token"), self.answer, log,
                        stats=self.stats, live=self.live, pc_alive=self.pc.heard_from)
        self.alarm_button = alarm_clock.start_button(self.alarm_stop.set, log,
                                                     env_keys().get("HUB_ALARM_BUTTON_PIN"))
        threading.Thread(target=self.alarm_watch, daemon=True, name="alarm").start()
        recent = []
        while True:
            if self.alarm_due.is_set():
                self.alarm_due.clear()
                try:
                    self.ring()
                except Exception as e:
                    log("alarm error: {}: {}".format(type(e).__name__, e))
                spotter = NameSpotter()
                model.reset()
                self.mic.drain(0.2)
            chunk = self.mic.read()
            level = loudness(chunk)
            # Estimate the background without letting a loud word mask the next quiet one.
            noise_sample = min(level, max(SPEECH_FLOOR, 2 * self.noise))
            rate = 0.1 if noise_sample < self.noise else 0.005
            self.noise += rate * (noise_sample - self.noise)
            recent = (recent + [level])[-20:]   # the last 1.6 s: the wake word, when the model spots it
            scores = model.predict(chunk)
            woken = max(scores.values() or [0]) >= threshold
            if woken:
                self.fit_floor(max(recent))
            rest = None
            word = spotter.feed(chunk, level > max(SPEECH_FLOOR, self.noise * 3))
            if word is not None and not woken and not voice_id.is_owner(word):
                log("(voice ID: someone else said a short phrase, ignored)")
                word = None
            if word is not None and not woken:
                heard = transcribe(word, self.brain.keys(), short=True)
                if heard:
                    log("short word heard: {!r} ({:.1f}s, level {:.0f})".format(
                        heard, len(word) / RATE, float(np.abs(word).max())))
                rest = name_then_request(heard)
                if rest is None:
                    rest = request_then_name(heard)  # "Good morning, Klaus"
                woken = is_name(heard) or rest is not None
            if woken:
                spotter = NameSpotter()
                log("woken")
                music.duck(True)  # music down while he talks to us
                try:
                    self.converse(first=rest or None)
                except Exception as e:
                    log("error: {}: {}".format(type(e).__name__, e))
                    self.voice.say("Sorry sir, something went wrong.")
                finally:
                    music.duck(False)
                model.reset()
                self.mic.drain(0.2)


if __name__ == "__main__":
    if "--say" in sys.argv:  # test the speaker:  python nano_hub.py --say hello
        Voice(devices()[1]).say(" ".join(sys.argv[sys.argv.index("--say") + 1:]) or "Testing, sir.")
    else:
        updater.on_start(UPDATE_STATE, pip=False)  # may roll back a release that keeps crashing
        Hub().run()
