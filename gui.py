"""KLAUS corner widget: a small orb of particles that sits on top of your
other windows in the top-right corner of the screen, and a text panel that
looks like the violet core page (ui/klaus.html).

    python gui.py          (or: python main.py --gui)

- Click the orb to talk (no wake word needed); click again while he's
  speaking to stop him. "Hey Klaus" keeps working as usual.
- Drag the orb to move it.
- While you talk to him a panel fades in next to the orb with what you
  said, his reply and a box to type in. It fades away again when he's done.
  Drag the panel to put it anywhere on any screen; it opens there from then
  on. Right-click > "Put the text panel back by the orb" undoes that.
- Right-click the orb for: type a message, Settings (voice, colours, size,
  text box, wake word, microphone and more; saved for next time), move back
  to the corner, "Listen on this PC's mic" (untick it to talk only through the Pi hub's
  desk mic; clicking the orb then opens the text box), quit. Click the panel to open the
  text box; Esc closes it.
- From any app: Ctrl+Alt+J types to him (again puts the box away), Ctrl+Alt+H
  shows or hides the whole text panel. Change them in Settings > Look.

The orb is an Ultron-style shell of glowing dots and line fragments around a
bright swirling core, inside thin HUD rings: deep violet standing by, brighter violet
with a few gold sparks listening, magenta (fast swirl, glitches) thinking and bright lavender
speaking, pulsing with the voice. Colours live in theme.py.

Uses tkinter, which comes with Python on Windows and is one apt package on a
Pi (sudo apt install python3-tk). If it can't open, the reason is printed in
the terminal.
"""
if __name__ == "__main__":  # newest release first (may restart); see updater.py
    import updater
    updater.on_start()

import startup  # noqa: F401  (first, so its clock starts at launch)
import math
import os
import queue
import random
import sys
import threading
import time
import traceback

try:
    import tkinter as tk
except ImportError:  # pragma: no cover - depends on the Python install
    print("[gui] tkinter isn't available in this Python.\n"
          "      Windows: reinstall Python from python.org and tick 'tcl/tk and IDLE'.\n"
          "      Raspberry Pi: sudo apt install python3-tk")
    raise

import config
import theme
import ui_events
from orb_motion import Roamer

IS_WINDOWS = sys.platform == "win32"
# On Windows this colour is see-through, so the orb's dots float straight on
# the desktop with nothing behind them. Elsewhere it shows as a dark background.
KEY = "#010203" if IS_WINDOWS else theme.BG
PANEL, PANEL_EDGE = theme.PANEL, theme.EDGE
TEXT, MUTED = theme.TEXT, theme.MUTED
SANS = theme.SANS
MONO = theme.MONO

ORB = 128            # size of the round orb, in pixels
PANEL_W = 340        # the text panel (a card like ui/klaus.html)
PANEL_H = 200
PAD = 18             # the card's inner margin
RULE_Y = 42          # the hairline under "KLAUS" (the task's progress bar runs along it)
FIELD_H = 32         # the text box strip at the bottom
MARGIN = (24, 24)    # distance from the right and top of the screen
COLLAPSE_AFTER = 7   # seconds of quiet before the panel tucks away
SHELL_DOTS = 120     # glowing dots on the shell
FRAGMENTS = 44       # short line fragments on the shell (the "glitchy" bits)
RIM_ARCS = 24        # short glowing arcs around the edge
FPS = 60             # Settings > Reduce animations: 30, and no slides, fades or ripples
CALM_FPS = 30
PANEL_ANIM = 0.24    # seconds for the text panel to fade in or out

# status -> (label, colour, spin, swirl, resting ripple)
SILVER = theme.rgb(theme.ORB["idle"])   # resting colour (name kept for older code)
HOT = theme.rgb(theme.HOT)
GOLD = theme.rgb(theme.GOLD)
# Gold sparks: while listening a few dots, fragments and the core flicker gold;
# the rest of the orb keeps its violet.
SPARK = {"listening": 1.0}
EMBER_DARK = (24, 4, 40)   # the darkest shade the orb fades to
STATES = {
    "starting": ("Starting up", theme.rgb(theme.ORB["starting"]), 0.2, 0.0, 0.01),
    "idle": ("Standing by", SILVER, 0.2, 0.0, 0.02),
    "listening": ("Listening", theme.rgb(theme.ORB["listening"]), 0.4, 0.0, 0.04),
    "thinking": ("Thinking", theme.rgb(theme.ORB["thinking"]), 1.4, 1.0, 0.05),
    "speaking": ("Speaking", theme.rgb(theme.ORB["speaking"]), 0.45, 0.0, 0.04),
    "off": ("Off", theme.rgb(theme.ORB["off"]), 0.03, 0.0, 0.0),
}
ACTIVE = ("listening", "thinking", "speaking")


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(c))) for c in rgb)


def _mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _smooth(t):
    """Ease in and out: slow at both ends, so movement never starts or stops with a jerk."""
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


class Orb:
    """Ultron-style orb on a Canvas: a shell of glowing dots and short line
    fragments around a bright swirling core (three gyro rings and a hot
    centre), framed by thin broken HUD rings. About 200 plain Canvas items
    moved each frame, the same work as the old dot orb, so it stays light."""

    def __init__(self, canvas, cx, cy, radius):
        self.c, self.cx, self.cy, self.r = canvas, cx, cy, radius
        self.colour = SILVER
        self.colours = {}    # status -> colour chosen in Settings
        self.energy = 0.0
        self.angle = 0.0
        self.surge = 0.0     # the core flares now and then (stronger while thinking)
        self.spark = 0.0     # 0..1: how much of the gold sparks show (listening)
        self.t0 = self.last = time.perf_counter()
        self.motion = list(STATES["starting"][2:])
        rnd = random.Random(7)   # the same orb every launch
        # Soft glow: two faint rings just outside the shell that swell with his voice.
        self.glow = [canvas.create_oval(0, 0, 0, 0, outline=_hex(SILVER), width=1)]
        # The broken, glowing rim: short arcs scattered around the silhouette.
        self.rim = []
        for i in range(RIM_ARCS):
            f = rnd.uniform(0.93, 1.08)
            self.rim.append((rnd.uniform(0, 360), rnd.uniform(5, 24), f, rnd.choice((1, 1, -1)),
                             rnd.uniform(0, math.tau), rnd.uniform(1.0, 3.5),
                             canvas.create_arc(0, 0, 0, 0, start=0, extent=10, style="arc",
                                               outline=_hex(SILVER), width=rnd.choice((1, 1, 2)))))
        # HUD frame: three broken arcs turning one way, four short ticks the other.
        rr, ri = radius * 1.42, radius * 1.27
        self.hud = [canvas.create_arc(cx - rr, cy - rr, cx + rr, cy + rr, start=0, extent=e, style="arc",
                                      outline=_hex(SILVER), width=w)
                    for e, w in ((84, 2), (46, 1), (118, 2))]
        self.hud_gaps = (0, 112, 186)
        self.ticks = [canvas.create_arc(cx - ri, cy - ri, cx + ri, cy + ri, start=0, extent=14, style="arc",
                                        outline=_hex(SILVER), width=1) for _ in range(4)]
        # The core: three tilted gyro rings (smoothed polylines) and a hot centre.
        self.core_rings = []
        for tilt, size, speed in ((0.35, 0.55, 1.0), (1.15, 0.42, -1.6), (2.2, 0.3, 2.4)):
            self.core_rings.append((canvas.create_line(0, 0, 0, 0, smooth=True, fill=_hex(SILVER), width=1),
                                    tilt, size, speed))
        self.halo = canvas.create_oval(0, 0, 0, 0, outline=_hex(SILVER), width=2)
        self.heart = canvas.create_oval(0, 0, 0, 0, outline="", fill=_hex(HOT))
        # The shell: dots on a golden spiral plus line fragments, some along the
        # surface (latitude streaks) and some pointing out (shards).
        self.points, self.dots = [], []
        golden = math.pi * (3 - math.sqrt(5))
        for i in range(SHELL_DOTS):
            y = 1 - 2 * (i + 0.5) / SHELL_DOTS
            ring = math.sqrt(1 - y * y)
            theta = golden * i
            self.points.append((ring * math.cos(theta), y, ring * math.sin(theta),
                                rnd.uniform(0, math.tau), rnd.uniform(0.6, 1.4)))
            self.dots.append(canvas.create_oval(0, 0, 0, 0, outline="", fill=_hex(SILVER)))
        self.frags = []
        for _ in range(FRAGMENTS):
            y = rnd.uniform(-0.95, 0.95)
            ring, theta = math.sqrt(1 - y * y), rnd.uniform(0, math.tau)
            radial = rnd.random() < 0.3
            self.frags.append((ring * math.cos(theta), y, ring * math.sin(theta), radial,
                               rnd.uniform(0.1, 0.22) if radial else rnd.uniform(0.12, 0.35),
                               rnd.uniform(0, math.tau), rnd.uniform(1.5, 4.0),
                               canvas.create_line(0, 0, 0, 0, fill=_hex(SILVER), width=1)))
        self.turns = [0.0] * SHELL_DOTS   # each dot's own angle, so swirling starts and stops smoothly

    def _project(self, x, y, z, a, scale):
        """Spin a shell point by a around the vertical axis, tip it towards
        the viewer a little and put it on the canvas: (x, y, depth 0..1)."""
        ca, sa = math.cos(a), math.sin(a)
        x2, z2 = x * ca - z * sa, x * sa + z * ca
        y2, z3 = y * 0.9394 - z2 * 0.3429, y * 0.3429 + z2 * 0.9394   # cos/sin of 0.35
        depth = (z3 + 1) / 2
        persp = scale / (1.5 - 0.5 * depth)
        return self.cx + x2 * persp, self.cy + y2 * persp, depth

    def frame(self, status, level=0.0):
        _, target, *goal = STATES.get(status, STATES["idle"])
        target = self.colours.get(status, target)
        now = time.perf_counter()
        dt, self.last = min(0.1, max(0.001, now - self.last)), now
        t = now - self.t0
        ease = lambda rate: 1 - math.exp(-rate * dt)   # the same feel at 30 or 60 frames a second
        self.colour = _mix(self.colour, target, ease(4.0))
        self.motion = [m + (g - m) * ease(3.0) for m, g in zip(self.motion, goal)]
        spin, swirl, ripple = self.motion
        self.energy += (level - self.energy) * ease(18.0 if level > self.energy else 5.0)
        energy = self.energy
        step = spin * dt * (1 + energy)
        self.angle += step
        # Now and then the core surges (sin^8 bursts); thinking makes it busier.
        burst = max(0.0, math.sin(t * (0.9 + 1.6 * swirl))) ** 8
        self.surge += (burst - self.surge) * ease(6.0)
        self.spark += (SPARK.get(status, 0.0) - self.spark) * ease(4.0)
        spark = self.spark
        c, cx, cy, r = self.c, self.cx, self.cy, self.r
        breathe = 1 + 0.02 * math.sin(t * 1.3) + 0.1 * energy
        colour = self.colour
        hot = _mix(colour, HOT, 0.55 + 0.35 * max(energy, self.surge))
        busy = status in ACTIVE

        # glow
        for g in self.glow:
            gr = r * breathe * (1.2 + 0.22 * energy + 0.015 * math.sin(t * 2))
            c.coords(g, cx - gr, cy - gr, cx + gr, cy + gr)
            c.itemconfigure(g, outline=_hex(_mix(EMBER_DARK, colour, 0.08 + 0.5 * energy)))
        # rim
        deg0 = math.degrees(self.angle)
        rim_hot = _mix(colour, HOT, 0.25 + 0.3 * energy)
        for start, extent, f, way, phase, rate, arc in self.rim:
            rr = r * breathe * f * (1 + ripple * 0.6 * math.sin(t * rate + phase))
            c.coords(arc, cx - rr, cy - rr, cx + rr, cy + rr)
            flick = 0.5 + 0.5 * math.sin(t * rate * 1.7 + phase)
            c.itemconfigure(arc, start=(start + way * deg0 * 0.8) % 360, extent=extent * (0.6 + 0.4 * flick),
                            outline=_hex(_mix(_mix(colour, EMBER_DARK, 0.5), rim_hot, flick)))
        # HUD frame
        deg = math.degrees(self.angle)
        line = _hex(_mix(EMBER_DARK, colour, 0.8 if busy else 0.45))
        for arc, gap in zip(self.hud, self.hud_gaps):
            c.itemconfigure(arc, start=(gap - deg * 1.5) % 360, outline=line)
        tick = _hex(_mix(EMBER_DARK, colour, 0.6 if busy else 0.3))
        for i, arc in enumerate(self.ticks):
            c.itemconfigure(arc, start=(i * 90 + deg * 3) % 360, outline=tick)
        # core: gyro rings and the hot centre
        for item, tilt, size, speed in self.core_rings:
            a = t * speed * (0.4 + spin) + tilt
            ct, st = math.cos(tilt), math.sin(tilt)
            pts = []
            for k in range(13):
                u = k * math.tau / 12
                x, z = math.cos(u) * size, math.sin(u) * size
                y, z = -z * st, z * ct                      # tilt the ring
                px, py, _ = self._project(x, y, z, a, r * breathe * (1 + 0.15 * self.surge))
                pts += (px, py)
            c.coords(item, *pts)
            c.itemconfigure(item, fill=_hex(_mix(colour, hot, 0.6)), width=2 if size > 0.5 else 1)
        hr = r * (0.2 + 0.05 * energy + 0.06 * self.surge)
        c.coords(self.halo, cx - hr, cy - hr, cx + hr, cy + hr)
        c.itemconfigure(self.halo, outline=_hex(_mix(colour, hot, 0.4)))
        cr = r * (0.07 + 0.05 * energy + 0.05 * self.surge + 0.01 * math.sin(t * 5))
        c.coords(self.heart, cx - cr, cy - cr, cx + cr, cy + cr)
        c.itemconfigure(self.heart, fill=_hex(_mix(hot, GOLD, spark * (0.35 + 0.35 * math.sin(t * 4)))))

        # shell dots. No backing disc, so far-side dots are a dimmer ember (not
        # black) and big dots get a thin dark rim, to show on light windows too.
        amp = ripple + energy * 0.28
        dim = _mix(colour, EMBER_DARK, 0.55)
        scale = r * breathe
        turns = self.turns
        for i, ((x, y, z, phase, speed), dot) in enumerate(zip(self.points, self.dots)):
            turns[i] += step * (1 + swirl * (speed - 1))
            a = turns[i] + swirl * y * 1.5 * math.sin(t * 0.7)
            wobble = 1 + amp * math.sin(t * 3 * speed + phase) + amp * 0.5 * math.sin(t * 7 + y * 6)
            px, py, depth = self._project(x, y, z, a, scale * wobble)
            size = 0.55 + 1.2 * depth + 0.6 * energy * depth
            col = _mix(dim, _mix(colour, HOT, 0.3 * depth), 0.2 + 0.8 * depth)
            if spark and i % 7 == 0:   # one dot in seven sparkles gold
                col = _mix(col, GOLD, spark * depth * (0.55 + 0.45 * math.sin(t * 5 + phase)))
            c.coords(dot, px - size, py - size, px + size, py + size)
            c.itemconfigure(dot, fill=_hex(col),
                            outline=_hex(_mix(col, (6, 0, 12), 0.45)) if size > 1.5 else "")
        # shell fragments: flicker, and glitch outwards while he thinks
        glitch = 0.01 + 0.12 * swirl
        for n, (x, y, z, radial, length, phase, rate, item) in enumerate(self.frags):
            a = self.angle * 1.2
            out = 1 + (random.uniform(0.05, 0.3) if random.random() < glitch else 0)
            x1, y1, d = self._project(x, y, z, a, scale * out)
            if radial:
                x2, y2, _ = self._project(x, y, z, a, scale * out * (1 + length))
            else:
                x2, y2, _ = self._project(x, y, z, a + length, scale * out)
            flick = 0.55 + 0.45 * math.sin(t * rate + phase)
            c.coords(item, x1, y1, x2, y2)
            fcol = _mix(dim, _mix(colour, HOT, 0.2), d * flick)
            if spark and n % 5 == 0:   # and one fragment in five
                fcol = _mix(fcol, GOLD, spark * d * flick)
            c.itemconfigure(item, fill=_hex(fcol),
                            width=2 if d > 0.75 else 1)


def _round_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def _rgb(hexcolour, fallback):
    try:
        h = hexcolour.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except (AttributeError, ValueError):
        return fallback


class JarvisWidget:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.status = "starting"
        self.mic_level = 0.0
        self.expanded = None
        self.last_activity = 0.0
        self.you_text, self.jarvis_text, self.jarvis_turn_open = "", "", False
        self.drag = None
        self.pdrag = None                      # dragging the text panel
        self.typing = False
        self.canvas = self.entry = self.hit = self.orbwin = None
        self.settings_window = None
        self.reveal = 0.0                      # panel fade: 0 hidden .. 1 shown
        self.task = None                       # {"label", "step", "total", "done", "ok", "at"}
        self.last_tick = time.perf_counter()
        self.started = time.time()

        root.overrideredirect(True)          # no title bar
        root.attributes("-topmost", True)    # stays above other windows
        root.configure(bg=KEY)
        if IS_WINDOWS:
            root.attributes("-transparentcolor", KEY)

        self.menu = tk.Menu(root, tearoff=0, bg=PANEL, fg=TEXT, activebackground=PANEL_EDGE,
                            activeforeground=TEXT, bd=0)
        self.menu.add_command(label="Type a message", command=self.open_typing)
        self.menu.add_command(label="Settings...", command=self.open_settings)
        self.menu.add_command(label="Move back to the corner", command=self.to_corner)
        self.menu.add_command(label="Put the text panel back by the orb", command=self.panel_by_orb)
        # Off: only the Pi hub's desk mic hears him (no double answers while he sits at the PC).
        self.pc_mic = tk.BooleanVar(value=bool(getattr(config, "PC_MIC", True)))
        self.menu.add_checkbutton(label="Listen on this PC's mic", variable=self.pc_mic,
                                  command=self.toggle_pc_mic)
        if IS_WINDOWS:
            import autostart
            self.autostart = tk.BooleanVar(value=autostart.is_on())
            self.menu.add_checkbutton(label="Start with Windows", variable=self.autostart,
                                      command=lambda: print("[gui] " + autostart.set_on(self.autostart.get())))
        self.menu.add_separator()
        self.menu.add_command(label="Quit Klaus", command=lambda: os._exit(0))

        self.load_settings()
        self.right, self.top = self._start_position()
        self.roamer = Roamer()
        self.orb_xy = (self.right - self.size, self.top)   # the orb's own window (top-left); it roams
        self._build()
        self.set_status("starting")
        self.set_expanded(False, force=True)
        ui_events.on(lambda kind, text: self.events.put((kind, text)))
        self._start_hotkeys()
        root.after(self._frame_ms(), self.tick)

    # ----- settings -----
    def load_settings(self):
        from brain import settings
        self.prefs = settings.app()
        self.size = settings.ORB_SIZES.get(self.prefs["orb_size"], ORB)
        self.colours = {name: _rgb(self.prefs[f"{key}_color"], STATES[name][1])
                        for name, key in (("idle", "orb"), ("listening", "listening"),
                                          ("thinking", "thinking"), ("speaking", "speaking"))}
        self.text_colour = self.prefs["text_color"]
        pos = self.prefs.get("panel_position")
        self.panel_pos = tuple(pos) if pos else None   # None: beside the orb
        self.calm = bool(self.prefs.get("reduce_motion"))

    def _frame_ms(self):
        """60 frames a second while something moves; 30 while he stands by (the
        slow idle drift looks the same and it halves the work)."""
        busy = (self.status in ACTIVE or self.task or 0 < self.reveal < 1
                or not getattr(getattr(self, "roamer", None), "resting", True))
        return 1000 // (FPS if busy and not self.calm else CALM_FPS)

    def _corner(self, corner=None):
        """(right edge, top) of the orb in one corner of the screen."""
        corner = corner or self.prefs["corner"]
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        right = MARGIN[0] + self.size if "left" in corner else sw - MARGIN[0]
        top = sh - self.size - MARGIN[1] - 48 if "bottom" in corner else MARGIN[1]  # 48: above the taskbar
        return right, top

    def _start_position(self):
        pos = self.prefs.get("position")
        return tuple(pos) if pos else self._corner()

    def apply_settings(self, moved_corner=False):
        """After Save in the Settings window: redraw with the new look."""
        old_size = self.size
        self.load_settings()
        if moved_corner or self.size != old_size:
            if moved_corner or not self.prefs.get("position"):
                self.right, self.top = self._corner()
            self.orb_xy = (self.right - self.size, self.top)
            self.roamer.place(*self.orb_xy)
        self._rebuild()
        self._start_hotkeys()
        if self.status in STATES:
            self.set_status(self.status)

    def _start_hotkeys(self):
        """Ctrl+Alt+J: type to him; Ctrl+Alt+H: show/hide the text (Settings > Look)."""
        import config
        import hotkeys
        # pynput calls back on its own thread: hand the action to tick(), which runs on Tk's.
        hotkeys.start(self.prefs, lambda action: self.events.put(("hotkey", action)),
                      getattr(config, "DICTATION_KEY", ""))

    def open_settings(self):
        if self.settings_window and self.settings_window.alive():
            self.settings_window.show()
            return
        import settings_window
        self.settings_window = settings_window.SettingsWindow(self.root, self)

    # ----- layout -----
    def _flips(self):
        """The panel opens towards the middle of the screen, so it's never cut
        off: to the right of the orb on the left half, below it on the top half."""
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        cx, cy = self.right - self.size / 2, self.top + self.size / 2
        return cx < sw / 2, cy > sh / 2

    def _rebuild(self):
        for w in (self.canvas, self.entry, self.hit, self.orbwin):
            if w is not None:
                try:
                    w.destroy()
                except tk.TclError:
                    pass
        self.canvas = self.entry = self.hit = self.orbwin = None
        self._build()
        self.set_expanded(self.expanded, force=True)
        self._show_text(quiet=True)

    def _build(self):
        S = self.size
        self.flip_x, self.flip_y = self._flips()
        W, H = self.W, self.H = PANEL_W, PANEL_H
        self.canvas = c = tk.Canvas(self.root, width=W, height=H, bg=KEY, highlightthickness=0)
        c.pack(fill="both", expand=True)
        # A card like the violet core page (ui/klaus.html): its dark background and
        # thin border, KLAUS over a hairline with the status and its dot on the
        # right, and the text box in the strip the page uses for its state buttons.
        # On Windows the corners outside the card are see-through.
        self.card = _round_rect(c, 1, 1, W - 2, H - 2, 14, fill=theme.CORE_BG, outline=theme.CORE_LINE)
        self.title_item = c.create_text(PAD, 24, anchor="w", text="K L A U S", font=(SANS, 12, "bold"),
                                        fill=theme.CORE_TEXT)
        self.status_item = c.create_text(W - PAD, 24, anchor="e", font=(MONO, 8), fill=theme.CORE_MUTED)
        self.dot = c.create_oval(0, 0, 0, 0, fill=theme.CORE_DOT, outline="")
        self.rule = c.create_line(PAD, RULE_Y, W - PAD, RULE_Y, fill=theme.CORE_LINE)
        self.you_item = c.create_text(PAD, RULE_Y + 12, anchor="nw", width=W - 2 * PAD, font=(SANS, 9),
                                      fill=theme.CORE_MUTED)
        self.jarvis_item = c.create_text(PAD, RULE_Y + 12, anchor="nw", width=W - 2 * PAD, font=(SANS, 10),
                                         fill=self.text_colour)
        fy = H - PAD - FIELD_H
        self.field = _round_rect(c, PAD, fy, W - PAD, fy + FIELD_H, 9, fill=theme.CORE_FIELD,
                                 outline=theme.CORE_FIELD_EDGE)
        self.entry = tk.Entry(self.root, font=(SANS, 10), bg=theme.CORE_FIELD, fg=self.text_colour,
                              insertbackground=self.text_colour, relief="flat", bd=0, highlightthickness=0)
        self.entry.bind("<Return>", lambda e: self.send())
        self.entry.bind("<Escape>", lambda e: self.close_typing())
        self.entry.bind("<FocusIn>", lambda e: self._field_edge(theme.CORE_FOCUS))
        self.entry.bind("<FocusOut>", lambda e: self._field_edge(theme.CORE_FIELD_EDGE))
        self.entry_xy = (PAD + 12, fy + FIELD_H / 2)
        self.entry_item = c.create_window(*self.entry_xy, anchor="w", window=self.entry,
                                          width=W - 2 * PAD - 24, height=22)
        self.hint_item = c.create_text(PAD + 12, fy + FIELD_H / 2, anchor="w", text="TYPE TO KLAUS",
                                       font=(MONO, 8), fill=theme.CORE_MUTED)
        # The task chip: a spinner where the status dot is and a progress bar along the hairline.
        self.spinner = c.create_arc(0, 0, 0, 0, start=0, extent=110, style="arc", width=2,
                                    outline=theme.CORE_DOT, state="hidden")
        self.tick_mark = c.create_text(0, 24, anchor="center", text="", font=(SANS, 10, "bold"), fill=theme.OK)
        self.bar_track = c.create_line(PAD, RULE_Y, W - PAD, RULE_Y, fill=theme.CORE_FIELD_EDGE, width=2,
                                       state="hidden")
        self.bar = c.create_line(PAD, RULE_Y, PAD, RULE_Y, fill=theme.CORE_DOT, width=2, state="hidden")
        self.chip_items = [self.spinner, self.bar_track, self.bar]
        self.panel_items = [self.card, self.title_item, self.status_item, self.dot, self.rule, self.you_item,
                            self.jarvis_item, self.field, self.entry_item, self.hint_item, self.tick_mark]
        # Drag the panel to move it; a click (no drag) opens the text box.
        c.bind("<ButtonPress-1>", self._panel_press)
        c.bind("<B1-Motion>", self._panel_move)
        c.bind("<ButtonRelease-1>", self._panel_release)
        # The orb has its own small window, so it can glide around the screen
        # while the text panel stays put.
        self.orbwin = ow = tk.Toplevel(self.root)
        ow.overrideredirect(True)
        ow.attributes("-topmost", True)
        ow.configure(bg=KEY)
        if IS_WINDOWS:
            ow.attributes("-transparentcolor", KEY)
        oc = self.orb_canvas = tk.Canvas(ow, width=S, height=S, bg=KEY, highlightthickness=0)
        oc.pack()
        self.orb = self._make_orb(oc, S)
        self.orb.colours = self.colours
        oc.bind("<ButtonPress-1>", self._press)
        oc.bind("<B1-Motion>", self._move)
        oc.bind("<ButtonRelease-1>", self._release)
        for w in (oc, c):
            w.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
            w.bind("<Button-2>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))  # macOS right-click
        self.hit = self._hit_area() if IS_WINDOWS else None

    def _make_orb(self, canvas, S):
        """The violet core of ui/klaus.html (Settings > Orb look), else the classic particle orb.
        The core needs Pillow; without it the classic orb shows."""
        if self.prefs.get("orb_style", "violet core") == "violet core":
            try:
                import core_orb
                return core_orb.CoreOrb(canvas, S / 2, S / 2, S * 0.28)
            except Exception as e:
                print(f"[gui] the violet core can't be drawn here ({type(e).__name__}: {e}); using the classic orb")
        return Orb(canvas, S / 2, S / 2, S * 0.28)

    def _field_edge(self, colour):
        try:
            self.canvas.itemconfigure(self.field, outline=colour)
        except tk.TclError:
            pass

    def set_text(self, item, **kw):
        self.canvas.itemconfigure(item, **kw)

    def move_text(self, item, x, y):
        self.canvas.coords(item, x, y)

    def _place_dot(self):
        """The status dot sits just before the status words, as on the core page."""
        b = self.canvas.bbox(self.status_item)
        if b:
            cx, cy, r = b[0] - 10, (b[1] + b[3]) / 2, 3
            self.canvas.coords(self.dot, cx - r, cy - r, cx + r, cy + r)

    def _round_hit(self, S):
        """Cut the click area down to a disc the size of the orb, so even its
        1/255 shade can't show as a square around him on a light page."""
        if getattr(self, "_hit_round", None) == S or not IS_WINDOWS:
            return
        try:
            import ctypes
            self.hit.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.hit.winfo_id()) or self.hit.winfo_id()
            r = int(S * getattr(self.orb, "HIT", 0.34))   # the core's whole disc catches clicks
            c = S // 2
            region = ctypes.windll.gdi32.CreateEllipticRgn(c - r, c - r, c + r, c + r)
            ctypes.windll.user32.SetWindowRgn(hwnd, region, True)   # Windows owns the region now
            self._hit_round = S
        except Exception as e:
            print(f"[gui] couldn't round the click area: {e}")
            self._hit_round = S

    def _hit_area(self):
        """See-through pixels on Windows also let clicks fall through to the
        window underneath, so without a backing disc only the tiny dots would be
        clickable. This almost invisible square (1% opacity) under the orb
        catches clicks and drags for it instead."""
        try:
            hit = tk.Toplevel(self.root)
            hit.overrideredirect(True)
            hit.attributes("-topmost", True)
            hit.attributes("-alpha", 0.006)   # 1/255: the faintest Windows still lets clicks land on
            hit.configure(bg="black")
            hit.bind("<ButtonPress-1>", self._press)
            hit.bind("<B1-Motion>", self._move)
            hit.bind("<ButtonRelease-1>", self._release)
            hit.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
            return hit
        except tk.TclError as e:
            print(f"[gui] no click area behind the orb: {e}")
            return None

    def set_expanded(self, on, force=False):
        on = bool(on) and self.prefs["show_panel"]  # Settings: orb only, no text next to it
        if on == self.expanded and not force:
            return
        if not on:
            self.typing = False
        self.expanded = on
        if on or self.calm or self.reveal <= 0:
            self._show_items(on)
        else:
            self._show_items(True)   # stays up while it slides and fades away; tick() hides it after
        self._place()

    def _show_items(self, on):
        typing = on and self.typing and self.expanded
        box = self.prefs["show_text_box"]
        for item in self.panel_items:
            show = on
            if item == self.entry_item:
                show = typing   # the text box only appears when you click to type
                # Some Tk builds (seen on Windows) ignore "hidden" for embedded
                # widgets, so also move the box far outside the canvas.
                self.canvas.coords(item, self.entry_xy if show else (-5000, -5000))
            elif item == self.hint_item:
                show = on and box and not self.typing
            elif item == self.field:
                show = on and (box or typing)
            elif item == self.dot:
                show = on and not self.task   # the task's spinner or tick takes its place
            elif item == self.tick_mark:
                show = on and bool(self.task and self.task["done"])
            self.canvas.itemconfigure(item, state="normal" if show else "hidden")
        self._show_chip(on)

    def _animate_panel(self, dt):
        """Fade the panel in when he talks, and out again when he's done."""
        goal = 1.0 if self.expanded else 0.0
        if self.reveal == goal:
            return
        if self.calm:
            self.reveal = goal
        elif goal > self.reveal:
            self.reveal = min(goal, self.reveal + dt / PANEL_ANIM)
        else:
            self.reveal = max(goal, self.reveal - dt / (PANEL_ANIM * 1.2))
        self._fade(_smooth(self.reveal))
        if self.reveal <= 0 and not self.expanded:
            self._show_items(False)
            self._place()

    def _fade(self, alpha):
        try:
            self.root.attributes("-alpha", max(0.0, min(1.0, alpha)))
        except tk.TclError:   # some window systems can't fade a window: it just appears
            pass

    def _desktop(self):
        """(left, top, right, bottom) of all the screens together, so the panel can go on any monitor."""
        if IS_WINDOWS:
            try:
                import ctypes
                m = ctypes.windll.user32.GetSystemMetrics
                x, y, w, h = m(76), m(77), m(78), m(79)   # the virtual screen
                if w > 0 and h > 0:
                    return x, y, x + w, y + h
            except Exception:
                pass
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _panel_xy(self):
        """Top-left of the text panel: where he dragged it, or else beside the orb's
        home, towards the middle of the screen. Always kept on a screen."""
        if self.panel_pos:
            x, y = self.panel_pos
        else:
            S = self.size
            x = self.right if self.flip_x else self.right - S - self.W
            y = self.top + S - self.H if self.flip_y else self.top
        x0, y0, x1, y1 = self._desktop()
        return min(max(x, x0), max(x0, x1 - self.W)), min(max(y, y0), max(y0, y1 - self.H))

    def _place(self, lift=True):
        # Keep the orb on screen whatever happens (e.g. a different screen size).
        S = self.size
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.right = min(max(self.right, S), sw)
        self.top = min(max(self.top, 0), max(0, sh - S))
        if not (self.expanded or self.reveal > 0):
            self._hide_panel()
            self._place_orb(lift)
            return
        if not IS_WINDOWS and self.root.state() == "withdrawn":
            self.root.deiconify()
            self.root.after(40, lambda: self._place(lift=False))   # some window systems drop the first move
        left, top = self._panel_xy()
        self.root.geometry(f"{self.W}x{self.H}+{int(left)}+{int(top)}")
        self._place_orb(lift)

    def _hide_panel(self):
        if IS_WINDOWS:
            # Moved far off screen rather than hidden: showing a hidden window
            # again can take the keyboard from the app he's typing in.
            self.root.geometry(f"{self.W}x{self.H}+-32000+-32000")
        elif self.root.state() != "withdrawn":
            self.root.withdraw()

    def _place_orb(self, lift=True):
        """The orb's window (and its click area) where the orb is now."""
        S = self.size
        x, y = int(self.orb_xy[0]), int(self.orb_xy[1])
        if self.orbwin is not None:
            self.orbwin.geometry(f"{S}x{S}+{x}+{y}")
        if getattr(self, "hit", None):
            self.hit.geometry(f"{S}x{S}+{x}+{y}")
            self._round_hit(S)
        if lift:
            self.root.lift()
            if self.orbwin is not None:
                self.orbwin.lift()

    def _home(self):
        """Where the orb lives (top-left): where he put it, or its corner."""
        right, top = self._start_position()
        return right - self.size, top

    def _away(self, pointer, screen) -> bool:
        """After a while with nothing going on, the orb slips off the edge of the
        screen (Settings > Hide when idle). It comes back for "Hey Klaus", a
        reply or a task, or when the mouse touches that edge of the screen."""
        after = int(self.prefs.get("hide_after", 120) or 0)
        if after <= 0 or self.status != "idle" or self.task or self.typing:
            return False
        if pointer is not None and self.roamer.hidden(self.size, screen):
            px, py = pointer
            home_x, home_y = self._home()
            right_side = home_x + self.size / 2 >= screen[0] / 2
            at_edge = px >= screen[0] - 3 if right_side else px <= 2
            if at_edge and abs(py - (home_y + self.size / 2)) < 160:
                self.last_activity = time.time()   # he's reaching for it
                return False
        return time.time() - max(self.last_activity, self.started) > after

    def _roam(self, dt):
        """While he's active the orb wanders near the screen edges; then it glides
        home, and after a quiet while it slips off screen. The text panel stays put."""
        if self.drag:
            return
        roam = self.prefs.get("roam", True)
        active = roam and (self.status in ACTIVE or bool(self.task and not self.task["done"])) and not self.typing
        try:
            pointer = self.root.winfo_pointerxy()
        except tk.TclError:
            pointer = None
        screen = (self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        if self.roamer.x is None:
            self.roamer.place(*self.orb_xy)
        away = self._away(pointer, screen)
        pos = self.roamer.step(dt, active, self._home(), self.size, screen, pointer, calm=self.calm, away=away)
        if pos is not None and (int(pos[0]), int(pos[1])) != (int(self.orb_xy[0]), int(self.orb_xy[1])):
            self.orb_xy = pos
            self._place_orb(lift=False)

    def to_corner(self):
        self.right, self.top = self._corner()
        self._save_position(None)
        self.orb_xy = (self.right - self.size, self.top)
        self.roamer.place(*self.orb_xy)
        if self._flips() != (self.flip_x, self.flip_y):
            self._rebuild()
        self._place()

    def _save_position(self, pos, key="position"):
        try:
            from brain import settings
            settings.save({key: pos})
            self.prefs[key] = pos
        except Exception as e:
            print(f"[gui] couldn't save where the {'orb' if key == 'position' else 'text panel'} is: {e}")

    def panel_by_orb(self):
        """Right-click menu: the text panel goes back to opening beside the orb."""
        self.panel_pos = None
        self._save_position(None, "panel_position")
        self._place()

    # ----- dragging the text panel -----
    def _panel_press(self, e):
        self.pdrag = (e.x_root, e.y_root, *self._panel_xy(), False)

    def _panel_move(self, e):
        if not self.pdrag:
            return
        x0, y0, left, top, moved = self.pdrag
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) + abs(dy) > 5:
            self.pdrag = (x0, y0, left, top, True)
            self.panel_pos = (left + dx, top + dy)
            self.last_activity = time.time()   # stays up while he moves it
            self._place(lift=False)

    def _panel_release(self, e):
        moved = self.pdrag and self.pdrag[4]
        self.pdrag = None
        if moved:
            self.panel_pos = self._panel_xy()   # where it really ended up, on a screen
            self._save_position([int(v) for v in self.panel_pos], "panel_position")   # there next time too
        elif self.prefs["show_text_box"]:
            self.open_typing()

    # ----- mouse -----
    def _press(self, e):
        self.drag = (e.x_root, e.y_root, self.orb_xy[0] + self.size, self.orb_xy[1], False)

    def _move(self, e):
        if not self.drag:
            return
        x0, y0, r0, b0, moved = self.drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) + abs(dy) > 5:
            self.drag = (x0, y0, r0, b0, True)
            self.right, self.top = r0 + dx, b0 + dy
            self.orb_xy = (self.right - self.size, self.top)
            self._place()

    def _release(self, e):
        moved = self.drag and self.drag[4]
        self.drag = None
        if not moved:
            self.talk()
            return
        self._save_position([int(self.right), int(self.top)])  # he's there next time too
        self.roamer.place(*self.orb_xy)
        if self._flips() != (self.flip_x, self.flip_y):  # crossed the middle: panel to the other side
            self.root.after(10, self._rebuild)

    # ----- actions -----
    def toggle_pc_mic(self):
        on = bool(self.pc_mic.get())
        try:
            from brain import settings
            settings.save({"pc_mic": on})   # saved for next time; also sets config.PC_MIC now
        except Exception as e:
            print(f"[gui] couldn't save the mic setting: {e}")
        config.PC_MIC = on
        print("[gui] " + ("Listening on this PC's mic again." if on else
                          "This PC's mic is off: talk through the desk mic (or type)."))

    def talk(self):
        if self.status == "idle" and not getattr(config, "PC_MIC", True):
            self.open_typing()   # this PC's mic is off: clicking the orb types instead
            return
        if self.status == "speaking":  # Stop
            ui_events.stop_speaking.set()
            tts = sys.modules.get("audio.tts")
            if tts:
                tts.stop()
        elif self.status == "idle":
            ui_events.inbox.put(("talk", None))
        elif self.status == "thinking":  # e.g. a long screen-control task: stop after this step
            ui_events.cancel.set()
            self.set_text(self.status_item, text="STOPPING...")

    def open_typing(self):
        if not self.prefs["show_panel"]:
            self.prefs = {**self.prefs, "show_panel": True}  # typing needs the panel for now
            self._hide_panel_after_typing = True
        self.typing = True
        self.set_expanded(True, force=True)
        self.last_activity = time.time()
        self.root.focus_force()
        self.entry.focus_set()

    def on_hotkey(self, action):
        if action == "type_key":
            if self.typing and self.root.focus_get() == self.entry:
                self.close_typing()          # pressed again: put it away
            else:
                self.open_typing()
                self._take_keyboard()
        elif action == "panel_key":
            self.toggle_panel()

    def toggle_panel(self):
        """Show or hide the whole text panel (the Settings "Text panel" box, saved)."""
        on = not self.prefs["show_panel"]
        self._hide_panel_after_typing = False
        if not on:
            self.typing = False
            self.root.focus_set()
        self.prefs = {**self.prefs, "show_panel": on}
        try:
            from brain import settings
            settings.save({"show_panel": on})
        except Exception as e:
            print(f"[gui] couldn't save the text panel setting: {e}")
        self.last_activity = time.time() if on else 0
        self.set_expanded(on, force=True)
        if on:
            self._show_text(quiet=True)
        print(f"[gui] text panel {'shown' if on else 'hidden'}")

    def _take_keyboard(self):
        """A shortcut pressed in another app: Windows only gives the focus to the app in
        front, so bring the orb's window forward properly before typing."""
        if not IS_WINDOWS:
            return
        try:
            import ctypes
            from skills import whiteboard
            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(self.root.winfo_id(), 2) or self.root.winfo_id()
            whiteboard._raise(user32, hwnd, pin=True)
            self.root.after(30, self.entry.focus_force)
        except Exception as e:
            print(f"[gui] couldn't take the keyboard: {e}")

    def close_typing(self):
        self.entry.delete(0, "end")
        self.typing = False
        if getattr(self, "_hide_panel_after_typing", False):
            self._hide_panel_after_typing = False
            self.prefs = {**self.prefs, "show_panel": False}
        self.set_expanded(self.expanded, force=True)
        self.root.focus_set()
        self.last_activity = 0

    def send(self):
        text = self.entry.get().strip()
        if not text:
            return
        if self.status in ("idle", "starting"):
            self.entry.delete(0, "end")
            ui_events.inbox.put(("text", text))
        else:
            self.set_text(self.status_item, text="BUSY, TRY AGAIN IN A MOMENT")
        self.last_activity = time.time()

    # ----- updates -----
    def _game_hide(self) -> bool:
        """Game mode (skills/modes.py): every Klaus window stays hidden so the
        game keeps the focus. Returns True while hidden."""
        modes = sys.modules.get("skills.modes")
        # getattr: while skills.modes is still being imported (another thread) it has no quiet_ui yet.
        quiet_ui = getattr(modes, "quiet_ui", None)
        quiet = bool(quiet_ui and quiet_ui())
        wins = [w for w in (self.root, self.orbwin, getattr(self, "hit", None)) if w is not None]
        if quiet and not getattr(self, "_gaming", False):
            self._gaming = True
            for w in wins:
                try:
                    w.withdraw()
                except tk.TclError:
                    pass
        elif not quiet and getattr(self, "_gaming", False):
            self._gaming = False
            for w in wins[1:]:
                try:
                    w.deiconify()
                except tk.TclError:
                    pass
            self.last_activity = 0
            self._place(lift=False)
        return quiet

    def tick(self):
        now = time.perf_counter()
        dt, self.last_tick = min(0.1, now - self.last_tick), now
        if self._game_hide():
            try:
                while True:     # keep the queue short; nothing is shown while gaming
                    kind, text = self.events.get_nowait()
                    if kind == "status":
                        self.status = text
                    elif kind == "hotkey":   # he wants Klaus: show him again
                        modes = sys.modules.get("skills.modes")
                        if modes:
                            modes.set_game_mode({"mode": "off"})
                            self._game_hide()
                            self.on_hotkey(text)
                            break
            except queue.Empty:
                pass
            if self._gaming:
                self.root.after(250, self.tick)
                return
        try:
            while True:
                kind, text = self.events.get_nowait()
                if kind == "status":
                    self.set_status(text)
                elif kind == "level":
                    self.mic_level = float(text)
                elif kind == "you":
                    self.you_text, self.jarvis_text, self.jarvis_turn_open = text, "", True
                    self._show_text()
                elif kind == "jarvis":
                    if not self.jarvis_turn_open:
                        self.you_text, self.jarvis_text = "", ""
                    self.jarvis_text = (self.jarvis_text + " " + text).strip()
                    self.jarvis_turn_open = True
                    self._show_text()
                elif kind == "info":
                    self.you_text, self.jarvis_text, self.jarvis_turn_open = "", text, False
                    self._show_text()
                elif kind == "task":
                    self.start_task(text)
                elif kind == "task_done":
                    self.finish_task((text or {}).get("ok", True))
                elif kind == "click":
                    self.ripple(*text)
                elif kind == "hotkey":
                    self.on_hotkey(text)
        except queue.Empty:
            pass

        level = 0.0
        if self.status == "speaking":
            tts = sys.modules.get("audio.tts")
            level = tts.level() if tts and hasattr(tts, "level") else 0.3 + 0.2 * math.sin(time.time() * 9)
        elif self.status == "listening":
            level = self.mic_level
            self.mic_level *= 0.85
        try:
            self.orb.frame(self.status, level)
        except tk.TclError:
            pass

        self._roam(dt)
        self._animate_panel(dt)
        self._animate_chip()
        self._place_dot()
        if self.task or self.pdrag or self.status in ACTIVE or (self.typing and (self.entry.get() or self.root.focus_get() == self.entry)):
            self.last_activity = time.time()
        self.set_expanded(time.time() - self.last_activity < self.prefs["panel_seconds"])
        self.root.after(self._frame_ms(), self.tick)

    def _show_text(self, quiet=False):
        jarvis = self.jarvis_text
        if len(jarvis) > 170:  # keep the panel small: show the end of long replies
            jarvis = "…" + jarvis[-169:].split(" ", 1)[-1]
        if not quiet:
            self.last_activity = time.time()
            self.set_expanded(True)  # hidden items have no size, so show the panel before measuring
        self.set_text(self.you_item, text=f"You: {self.you_text}" if self.you_text else "")
        self.set_text(self.jarvis_item, text=jarvis)
        _, y1, _, y2 = self.canvas.bbox(self.you_item) or (0, 0, 0, 0)
        self.move_text(self.jarvis_item, PAD, (y2 + 6) if self.you_text else RULE_Y + 12)

    def set_status(self, status):
        self.status = status
        if status == "listening":
            self.jarvis_turn_open = False  # the next reply replaces the old one
        label, colour, *_ = STATES.get(status, (status, SILVER, 0, 0, 0))
        colour = self.colours.get(status, colour)
        if status in ("listening", "thinking", "speaking"):   # resting silver would wash it out
            try:
                from skills import pointer
                pointer.tint(_hex(colour))       # his pointer takes on the orb's colour
            except Exception:
                pass
        self.canvas.itemconfigure(self.dot, fill=_hex(colour))   # the dot takes the orb's colour
        if not self.task:   # the task chip has the status line; keep its words
            self.set_text(self.status_item, text=label.upper())
        if status in ACTIVE:
            self.last_activity = time.time()

    # ----- the task chip: "Opening Chrome...", "Moving files 3/20", then a tick -----
    def start_task(self, info):
        info = info if isinstance(info, dict) else {"label": str(info)}
        label = str(info.get("label") or "Working...")
        step, total = info.get("step"), info.get("total")
        fresh = not self.task or self.task["done"] or self.task["label"] != label
        self.task = {"label": label, "step": step, "total": total, "done": False, "ok": True,
                     "at": time.perf_counter() if fresh else self.task["at"],
                     "shown": 0.0 if fresh else self.task.get("shown", 0.0)}
        text = label.rstrip(".").rstrip() + (f"  {step}/{total}" if step and total else "...")
        self.set_text(self.status_item, text=text.upper())
        self.last_activity = time.time()
        self.set_expanded(True)
        self._show_chip(self.expanded)

    def finish_task(self, ok=True):
        if not self.task:
            return
        self.task.update(done=True, ok=bool(ok), at=time.perf_counter())
        self.set_text(self.tick_mark, text="\u2713" if ok else "\u2715", fill=theme.OK if ok else theme.ERROR)
        if self.task["total"] and ok:
            self.task["step"] = self.task["total"]
            self.set_text(self.status_item, text=f"{self.task['label'].rstrip('.')}  "
                                                 f"{self.task['total']}/{self.task['total']}".upper())
        self._show_chip(self.expanded)

    def _show_chip(self, on):
        if not hasattr(self, "spinner"):
            return
        task = self.task
        spin = on and bool(task) and not task["done"]
        bar = on and bool(task) and bool(task.get("total"))
        mark = on and bool(task) and task["done"]
        self.canvas.itemconfigure(self.spinner, state="normal" if spin else "hidden")
        for item in (self.bar_track, self.bar):
            self.canvas.itemconfigure(item, state="normal" if bar else "hidden")
        self.canvas.itemconfigure(self.tick_mark, state="normal" if mark else "hidden")
        self.canvas.itemconfigure(self.dot, state="normal" if on and not task else "hidden")

    def _animate_chip(self):
        task = self.task
        if not task:
            return
        now = time.perf_counter()
        c = self.canvas
        x0, y0, x1, y1 = c.bbox(self.status_item) or (0, 0, 0, 0)
        cx, cy = x0 - 10, (y0 + y1) / 2   # just before the words, where the dot is
        if task["done"]:
            age = now - task["at"]
            # the tick pops: a little bigger, then settles
            size = 10 if self.calm else round(10 + 4 * math.sin(min(1.0, age / 0.35) * math.pi))
            self.set_text(self.tick_mark, font=(SANS, size, "bold"))
            self.move_text(self.tick_mark, cx, cy)
            if age > 1.6:
                self.task = None
                self._show_chip(False)
                self.set_status(self.status)
                return
        else:
            r = 5
            c.coords(self.spinner, cx - r, cy - r, cx + r, cy + r)
            c.itemconfigure(self.spinner, start=(-(now - task["at"]) * 360) % 360)
        if task.get("total"):
            target = min(1.0, (task.get("step") or 0) / max(1, task["total"]))
            task["shown"] += (target - task["shown"]) * (1.0 if self.calm else 0.18)   # the bar glides
            left = PAD
            right = left + (self.W - 2 * PAD) * task["shown"]
            y = RULE_Y
            c.coords(self.bar_track, left, y, self.W - PAD, y)
            c.coords(self.bar, left, y, max(left + 1, right), y)

    # ----- a ripple where he clicks during PC control -----
    def ripple(self, x, y):
        if self.calm:
            return
        try:
            RippleWindow(self.root, x, y, _hex(self.colours.get("speaking", (120, 195, 255))))
        except tk.TclError as e:
            print(f"[gui] no click ripple: {e}")


class RippleWindow:
    """A ring that grows and fades where the mouse clicked. The middle is
    see-through and, on Windows, the whole window lets clicks pass through,
    so it never gets in the way of the click it shows."""
    SIZE, LIFE = 90, 0.5

    def __init__(self, root, x, y, colour):
        self.win = w = tk.Toplevel(root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=KEY)
        if IS_WINDOWS:
            w.attributes("-transparentcolor", KEY)
        half = self.SIZE // 2
        w.geometry(f"{self.SIZE}x{self.SIZE}+{int(x) - half}+{int(y) - half}")
        self.c = tk.Canvas(w, width=self.SIZE, height=self.SIZE, bg=KEY, highlightthickness=0)
        self.c.pack()
        self.ring = self.c.create_oval(0, 0, 0, 0, outline=colour, width=3)
        self.colour = _rgb(colour, (120, 195, 255))
        self.t0 = time.perf_counter()
        if IS_WINDOWS:
            self._click_through()
        self.frame()

    def _click_through(self):
        try:
            import ctypes
            self.win.update_idletasks()
            hwnd = int(self.win.wm_frame(), 16)
            u = ctypes.windll.user32
            u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x20 | 0x80000 | 0x08000000)
        except Exception:
            pass

    def frame(self):
        t = (time.perf_counter() - self.t0) / self.LIFE
        if t >= 1:
            self.win.destroy()
            return
        e = 1 - (1 - t) ** 3   # fast out, slow stop
        r = 6 + (self.SIZE / 2 - 8) * e
        mid = self.SIZE / 2
        self.c.coords(self.ring, mid - r, mid - r, mid + r, mid + r)
        self.c.itemconfigure(self.ring, width=max(1, round(3 * (1 - t))),
                             outline=_hex(_mix(self.colour, (40, 46, 54), t)))
        if IS_WINDOWS:
            self.win.attributes("-alpha", max(0.05, 1 - t))
        self.win.after(16, self.frame)


def run_voice_loop():
    try:
        import main  # loads the speech models; the widget is already showing
        if config.LOG_FILE and not hasattr(sys.stdout, "file") and \
                getattr(sys.stdout, "name", None) != config.LOG_FILE:
            sys.stdout = main._Tee(sys.stdout, config.LOG_FILE)
            if sys.stderr is None:  # started with pythonw: send errors to the log too
                sys.stderr = sys.stdout
        main.main()
    except Exception as e:
        traceback.print_exc()
        ui_events.emit("info", f"Voice loop stopped: {e}")
    ui_events.emit("status", "off")


def start():
    ui_events.gui_active = True
    if IS_WINDOWS:
        try:  # sharp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    root.title("KLAUS")
    try:
        from brain import settings
        settings.apply()  # choices saved in the Settings window
    except Exception as e:
        print(f"[gui] couldn't load the saved settings: {e}")
    JarvisWidget(root)
    root.lift()
    threading.Thread(target=run_voice_loop, daemon=True).start()
    print("[gui] Klaus is in the top-right corner of your screen. "
          "Click him to talk, drag him or his text panel to move them, right-click for options.")
    root.mainloop()


def launch():
    if sys.stdout is None and config.LOG_FILE:
        # Started at login with pythonw (no console): keep everything in jarvis.log.
        sys.stdout = sys.stderr = open(config.LOG_FILE, "a", encoding="utf-8", buffering=1)
    if ui_events.already_running():
        print("[gui] Klaus is already running (look for the orb in the corner).")
        return
    print("[gui] starting the KLAUS widget...")
    try:
        start()
    except Exception:
        traceback.print_exc()
        print("\n[gui] The widget couldn't start. Please send the error above.")
        try:
            input("Press Enter to close.")
        except (EOFError, RuntimeError):  # no console (started at login with pythonw)
            pass


if __name__ == "__main__":
    launch()
