"""Control the computer by voice: open apps, volume, media keys, lock screen.

Windows uses the system's virtual media/volume keys (no extra packages).
On Linux (e.g. the Raspberry Pi) it uses amixer and playerctl when they're installed.
Apps are only opened from the APPS list in config.py or the Start menu (its shortcuts, and the
Microsoft Store apps it lists), so Klaus can't be talked into running arbitrary commands.
Closing asks the app's windows to close, as clicking X does (it can still ask to save first);
a website ("close YouTube") closes the browser tab it's showing in.
Opening something already running brings its window to the front instead of starting a second
copy, and after a launch Klaus checks a window really appeared, saying so if none did. (Both
ideas from FatihMakes' Mark-LVII assistant, github.com/FatihMakes/Mark-LVII, CC BY-NC 4.0;
written fresh here, no code copied.)
"""
import difflib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import config

IS_WINDOWS = sys.platform == "win32"

# Windows virtual-key codes
VK = {"volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
      "next": 0xB0, "previous": 0xB1, "stop": 0xB2, "play_pause": 0xB3}
VOLUME_STEP = 2  # each Windows volume key press moves the volume by 2%


def _press(key, times=1):
    import ctypes
    for _ in range(times):
        ctypes.windll.user32.keybd_event(VK[key], 0, 0, 0)
        ctypes.windll.user32.keybd_event(VK[key], 0, 2, 0)  # key up
        if times > 1:
            time.sleep(0.01)


def _run(cmd):
    if not shutil.which(cmd[0]):
        return False
    return subprocess.run(cmd, capture_output=True, timeout=5).returncode == 0


# ---------- apps ----------
def _start_menu_shortcuts():
    roots = [os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
             os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
    found = {}
    for root in roots:
        for path in glob.glob(os.path.join(root, "**", "*.lnk"), recursive=True):
            found.setdefault(os.path.splitext(os.path.basename(path))[0].lower(), path)
    return found


_START_APPS = {"at": 0.0, "apps": {}}
START_APPS_SECONDS = 600   # look again after 10 minutes (he may have installed something)


def _start_apps():
    """Every app in the Start menu, Microsoft Store apps included (Spotify, WhatsApp, Netflix,
    Calculator...), which have no shortcut file: {name: "shell:AppsFolder\\<id>"}."""
    if not IS_WINDOWS:
        return {}
    if time.time() - _START_APPS["at"] < START_APPS_SECONDS:
        return _START_APPS["apps"]
    apps = {}
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                              "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                             capture_output=True, text=True, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        rows = json.loads(out or "[]")
        for row in rows if isinstance(rows, list) else [rows]:
            if row.get("Name") and row.get("AppID"):
                apps.setdefault(row["Name"].lower(), "shell:AppsFolder\\" + row["AppID"])
    except Exception as e:
        print(f"[apps] couldn't list the Start menu's apps: {e}")
    _START_APPS.update(at=time.time(), apps=apps)
    return apps


def _norm(name):
    return " ".join(name.lower().replace("-", " ").split())


def _app_name(name):
    """ "the Spotify app for me" -> "spotify"."""
    name = _norm(name)
    name = re.sub(r"^(?:the|my|your)\s+", "", name)
    name = re.sub(r"\s+(?:for me|please|now|real quick)$", "", name)
    return re.sub(r"\s+(?:app|application|program|window|windows)$", "", name)


def _sounds(text):
    """Roughly how it sounds: the vowels inside words and doubled letters dropped, so what
    speech-to-text spells "bamboo studio" sounds the same as "Bambu Studio"."""
    t = re.sub(r"[^a-z ]", "", text.lower())
    t = re.sub(r"\B[aeiouy]+", "", t)
    return " ".join(re.sub(r"(.)\1+", r"\1", t).split())


def _find(name, names):
    """The best of names for what he said: the same, then one containing it ("word" ->
    "microsoft word"), then one that sounds the same ("bamboo studio" -> "bambu studio"),
    then a close spelling ("spottify" -> "spotify"). None if nothing fits."""
    names = [n for n in names if "uninstall" not in n]
    if name in names:
        return name
    hits = sorted((n for n in names if re.search(rf"\b{re.escape(name)}\b", n)), key=len)
    if hits:
        return hits[0]
    sound = _sounds(name)
    if len(sound.replace(" ", "")) >= 3:
        hits = sorted((n for n in names if re.search(rf"(?:^| ){re.escape(sound)}(?: |$)", _sounds(n))), key=len)
        if hits:
            return hits[0]
    close = difflib.get_close_matches(name, names, n=1, cutoff=0.82)
    if close:
        return close[0]
    # "fusion 360" -> "autodesk fusion", "office 365" -> "office": the name without its version
    bare = re.sub(r"\s*\b\d+\b\s*", " ", name).strip()
    if bare != name and len(bare) >= 4:
        return _find(bare, names)
    return None


def knows_app(name) -> bool:
    """An app (or a website) this PC has by that name: used to trust "open X" said
    mid-conversation without his name, which could otherwise be overheard talk."""
    from skills import quick_actions
    name = _app_name(name or "")
    if not name:
        return False
    if name in {_norm(k) for k in config.APPS} or quick_actions.browser_key(name) or name in quick_actions.SITES:
        return True
    if not IS_WINDOWS:
        return False
    return _find(name, list({**_start_apps(), **_start_menu_shortcuts()})) is not None


def open_app(a):
    name = _app_name(a.get("name", ""))
    if not name:
        return "No app name given."
    if re.fullmatch(r"(?:the |your |my )?(?:jarvis'?s? |microsoft |ms )?(?:white ?board|drawing board|board)(?: app)?", name):
        from skills import whiteboard
        return whiteboard.whiteboard_step({"action": "open"})
    if re.fullmatch(r"(?:the |your |my )?(?:klaus'?s? )?(?:ui|u i|interface|core|orb)(?: window)?", name):
        import klaus_ui
        return klaus_ui.open_window()
    apps = {_norm(k): v for k, v in config.APPS.items()}
    target = apps.get(name)
    from skills import quick_actions
    key = quick_actions.browser_key(name)
    if target is None and key and quick_actions.browser_path(key):
        target = quick_actions.browser_path(key)
    from skills.quick_actions import SITES, open_website
    label = name   # what the app is called in the Start menu, when that's what matched
    if target is None and IS_WINDOWS:
        shortcuts = _start_menu_shortcuts()
        found = shortcuts.get(name)
        if found is None:   # the Store apps too, then near matches in either list
            store = _start_apps()
            found = store.get(name)
            if found is None and name not in SITES:   # "youtube" is a website unless an app is called exactly that
                both = {**store, **shortcuts}
                best = _find(name, list(both))
                found = both[best] if best else None
                label = best or name
        target = found
    if target is None:
        if name in SITES:  # "youtube" is a website, not an installed app
            if IS_WINDOWS and _raise_tab(name):
                return f"{name.capitalize()} was already open; I brought it to the front."
            return open_website({"site": name})
        return f"I don't know an app called {name} on this PC. Add it to APPS in config.py."
    before = None
    if IS_WINDOWS:
        try:
            windows = _windows()
            running = _app_windows(name, windows) or (_app_windows(label, windows) if label != name else [])
            for w in running:   # already open: bring it forward rather than start a second copy
                if _raise(w["hwnd"]):
                    return f"{name.capitalize()} was already open; I brought it to the front."
            before = {w["hwnd"] for w in windows}
        except Exception as e:
            print(f"[apps] couldn't look at the open windows: {e}")
    try:
        if IS_WINDOWS:
            os.startfile(target)
        else:
            subprocess.Popen(target if isinstance(target, list) else [target],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return f"Couldn't open {name}: {e}"
    if before is not None:
        threading.Thread(target=_check_opened, args=(name, label, before), daemon=True,
                         name="check-opened").start()
    return f"Opened {name}."


OPEN_WAIT = 20   # seconds an app gets to show a window before Klaus says he can't see it


def _check_opened(name, label, before, wait=OPEN_WAIT, step=0.5):
    """After a launch: watch for the app's window. Silence if it shows (it's on his screen);
    a short spoken note if nothing has after OPEN_WAIT seconds, instead of a "done" that wasn't."""
    words = [w for w in re.findall(r"[a-z0-9]+", f"{name} {label}") if len(w) > 2]
    end = time.time() + wait
    while time.time() < end:
        time.sleep(step)
        try:
            new = [w for w in _windows() if w["hwnd"] not in before]
        except Exception:
            return
        if _app_windows(name, new) or _app_windows(label, new) or \
                any(any(word in w["title"].lower() for word in words) for w in new):
            return
    from skills import timers
    print(f"[apps] no window for {name} after {wait}s")
    timers.announce(f"Sir, I don't see {name} on screen yet. It may still be loading, "
                    "or it isn't installed under that name.")


# ---------- closing apps ----------
BROWSER_EXES = {"chrome", "msedge", "brave", "firefox", "opera", "opera_gx", "vivaldi", "arc"}
# What he calls an app -> its program's name, where they differ.
EXE_NAMES = {"word": "winword", "microsoft word": "winword", "powerpoint": "powerpnt", "excel": "excel",
             "outlook": "outlook", "vs code": "code", "vscode": "code", "visual studio code": "code",
             "edge": "msedge", "microsoft edge": "msedge", "chrome": "chrome", "google chrome": "chrome",
             "teams": "ms-teams", "file explorer": "explorer", "files": "explorer", "explorer": "explorer",
             "task manager": "taskmgr", "paint": "mspaint", "obs": "obs64", "cmd": "cmd",
             "command prompt": "cmd", "terminal": "windowsterminal", "powershell": "powershell",
             "bambu": "bambu studio", "bambu studio": "bambu studio", "apple music": "applemusic",
             "music": "applemusic"}
NEVER_CLOSE = {"python", "pythonw", "dwm", "csrss", "winlogon", "searchhost", "startmenuexperiencehost",
               "shellexperiencehost", "textinputhost", "lockapp", "systemsettingsbroker"}
_TITLE_TAIL = re.compile(r"\s+[-–—|]\s+(?:google chrome|microsoft​? edge|brave|mozilla firefox|"
                         r"opera|vivaldi|arc)$", re.I)


def _windows():
    """The open windows you can see on the taskbar: [{"hwnd", "pid", "exe", "title", "class"}]."""
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    found = []
    exes = {}

    def exe_of(pid):
        if pid not in exes:
            name = ""
            h = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    name = os.path.splitext(os.path.basename(buf.value))[0].lower()
                kernel32.CloseHandle(h)
            exes[pid] = name
        return exes[pid]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):   # hidden, or owned by another window
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:   # WS_EX_TOOLWINDOW: not on the taskbar
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        found.append({"hwnd": hwnd, "pid": pid.value, "exe": exe_of(pid.value), "title": title.value,
                      "class": cls.value})
        return True

    user32.EnumWindows(each, 0)
    return found


def _compact(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _app_windows(name, windows):
    """The windows of the app he named (never a browser's, unless he named the browser)."""
    from skills import quick_actions
    want = {_compact(name), _compact(EXE_NAMES.get(name, name))}
    key = quick_actions.browser_key(name)
    if key:
        want.add(_compact(EXE_NAMES.get(key, key)))
    target = {_norm(k): v for k, v in config.APPS.items()}.get(name)
    if isinstance(target, str) and target.lower().endswith(".exe"):
        want.add(_compact(os.path.splitext(os.path.basename(target))[0]))
    hits = []
    for w in windows:
        exe = w["exe"]
        if exe in NEVER_CLOSE or w["pid"] == os.getpid():
            continue
        if exe == "explorer" and w["class"] != "CabinetWClass":   # the taskbar and desktop are Explorer too
            continue
        title = _TITLE_TAIL.sub("", w["title"]).lower()
        tail = _compact(re.split(r"\s+[-–—|]\s+", title)[-1])
        if exe in BROWSER_EXES and not key:
            continue   # a website in a browser is a tab: see _close_tab
        if _compact(exe) in want or tail in want or (exe == "applicationframehost" and _compact(title) in want):
            hits.append(w)
    return hits


def _raise(hwnd) -> bool:
    """Bring a window to the front (restored if minimised). True if it got there."""
    import ctypes
    from skills import whiteboard
    user32 = ctypes.windll.user32
    whiteboard._raise(user32, hwnd, pin=False)
    time.sleep(0.1)
    return user32.GetForegroundWindow() == hwnd


def _site_windows(site, windows):
    """Browser windows whose showing tab is the site."""
    word = _compact(site)
    return [w for w in windows if w["exe"] in BROWSER_EXES and word in _compact(_TITLE_TAIL.sub("", w["title"]))]


def _raise_tab(site) -> bool:
    """ "Open YouTube" with YouTube already the tab showing in a browser window: bring that forward."""
    try:
        return any(_raise(w["hwnd"]) for w in _site_windows(site, _windows()))
    except Exception as e:
        print(f"[apps] couldn't look at the open windows: {e}")
        return False


def _ask_to_close(hwnd):
    import ctypes
    ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE: as if he clicked X


def _press_keys(*vks):
    import ctypes
    user32 = ctypes.windll.user32
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)


def _close_tab(site, windows):
    """Close the browser tab showing the site (Ctrl+W in its window). Only the tab each browser
    window is showing has its title on the window, so a site in a tab behind can't be found."""
    closed = 0
    for w in _site_windows(site, windows):
        if not _raise(w["hwnd"]):
            continue   # never send Ctrl+W to whatever else has the keyboard
        _press_keys(0x11, 0x57)   # Ctrl+W
        closed += 1
    return closed


def close_app(a):
    name = _app_name(a.get("name", ""))
    if not name:
        return "Which app should I close?"
    if re.fullmatch(r"(?:jarvis'?s? |klaus'?s? )?(?:white ?board|drawing board|board)", name):
        from skills import whiteboard
        return whiteboard.whiteboard_step({"action": "close"})
    if not IS_WINDOWS:
        return "I can only close apps on Windows."
    if re.fullmatch(r"(?:klaus|jarvis|yourself|you)", name):
        return "To turn me off, say \"shut down\"."
    windows = _windows()
    hits = _app_windows(name, windows)
    if hits:
        for w in hits:
            _ask_to_close(w["hwnd"])
        time.sleep(1.0)
        still = {w["hwnd"] for w in _windows()} & {w["hwnd"] for w in hits}
        if still:
            return f"I asked {name} to close; it's still open, maybe asking you to save something."
        return f"Closed {name}."
    from skills.quick_actions import SITES
    site = name.removesuffix(" tab").strip()
    if site in SITES or "." in site:
        closed = _close_tab(site.split(".")[0], windows)
        if closed:
            return f"Closed the {site} tab." if closed == 1 else f"Closed {closed} {site} tabs."
        return (f"I couldn't see {site} open. I can only close it when it's the tab showing in the browser "
                "window.")
    return f"{name.capitalize()} isn't open."


# ---------- volume ----------
def set_volume(a):
    action = (a.get("action") or "").lower()
    level = a.get("level")
    if (a.get("device") or "").lower() == "pi":
        import room_hub
        return room_hub.hub_volume({k: a[k] for k in ("action", "amount", "level") if a.get(k) is not None}) \
            or "I couldn't reach the Pi, sir."
    # The replies aren't volume commands themselves: the room mic once heard "Volume down 10%"
    # from the speaker and did it again and again.
    if IS_WINDOWS:
        if action in ("mute", "unmute"):
            _press("volume_mute")
            return "Toggled the PC's sound, sir."
        if action in ("up", "down"):
            steps = max(1, int(a.get("amount", 10)) // VOLUME_STEP)
            _press("volume_" + action, steps)
            return f"{'Raised' if action == 'up' else 'Lowered'} the PC by {steps * VOLUME_STEP}%, sir."
        if action == "set" and level is not None:
            level = max(0, min(100, int(level)))
            _press("volume_down", 50)  # to zero, then up to the level
            _press("volume_up", round(level / VOLUME_STEP))
            return f"PC at {level}%, sir."
        return "Say up, down, mute, or set with a level."
    # Linux / Pi
    if action in ("mute", "unmute"):
        ok = _run(["amixer", "-q", "sset", "Master", "toggle"])
    elif action in ("up", "down"):
        ok = _run(["amixer", "-q", "sset", "Master", f"{int(a.get('amount', 10))}%{'+' if action == 'up' else '-'}"])
    elif action == "set" and level is not None:
        ok = _run(["amixer", "-q", "sset", "Master", f"{max(0, min(100, int(level)))}%"])
    else:
        return "Say up, down, mute, or set with a level."
    return "Done." if ok else "Volume control isn't available here (needs amixer)."


# ---------- media ----------
def media(a):
    action = (a.get("action") or "").lower().replace(" ", "_")
    if action in ("play", "pause", "resume"):
        action = "play_pause"
    if action not in ("play_pause", "next", "previous", "stop"):
        return "Say play, pause, next, previous or stop."
    if IS_WINDOWS:
        _press(action)
        return "Done."
    cmd = {"play_pause": "play-pause", "next": "next", "previous": "previous", "stop": "stop"}[action]
    return "Done." if _run(["playerctl", cmd]) else "Media control isn't available here (needs playerctl)."


def lock_screen(a=None):
    if IS_WINDOWS:
        import ctypes
        ctypes.windll.user32.LockWorkStation()
        return "Locked."
    return "Done." if _run(["loginctl", "lock-session"]) else "Can't lock the screen here."


SKILLS = [
    {
        "name": "open_app",
        "description": "Open an installed app on the user's computer by name, e.g. Brave, Chrome, Spotify, Apple Music, Notepad, Calculator, VS Code. Websites (YouTube, Gmail, Netflix...) use open_website instead. Use it every time he asks, even if it was opened earlier: you can't see what's open, so never say it's already open.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        "run": open_app,
    },
    {
        "name": "close_app",
        "description": "Close an app on the user's computer by name (Spotify, Discord, Word, Chrome...), as if he "
                       "clicked its X, or close a website's browser tab (\"close YouTube\"). Use it every time he "
                       "asks: you can't see what's open, so never say it's already closed.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        "run": close_app,
    },
    {
        "name": "set_volume",
        "description": "Change the speaker volume of his PC, or of the Raspberry Pi (the room speaker / hub).",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["up", "down", "set", "mute", "unmute"],
                           "description": "on the PC, mute and unmute both toggle"},
                "device": {"type": "string", "enum": ["pc", "pi"], "description": "Which speaker (default pc)"},
                "amount": {"type": "integer", "description": "Percent for up/down (default 10)"},
                "level": {"type": "integer", "description": "0-100, for set"},
            },
            "required": ["action"],
        },
        "run": set_volume,
    },
    {
        "name": "media",
        "description": "Control whatever music or video is playing (Spotify, YouTube, etc.).",
        "parameters": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}},
            "required": ["action"],
        },
        "run": media,
    },
    {
        "name": "lock_screen",
        "description": "Lock the computer.",
        "parameters": {"type": "object", "properties": {}},
        "run": lock_screen,
    },
]
