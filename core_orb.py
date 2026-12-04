"""The violet core of ui/klaus.html, drawn small for the corner orb (gui.py).

The same shape, motion and colours as the page: swept ribs over a shell of short traces,
three tilted structural bands with lit contacts, nested rings around a glowing heart and
particles on four tilted orbits. Standby is violet; listening lights it cyan, thinking
orange (and spins up), speaking cyan with a voice pulse.

Tkinter can't draw soft glows or see-through strokes, so each frame is drawn with Pillow
(twice the size, then shrunk, which smooths the edges) and shown as one image. It sits on
a round dark disc like the page's background, with the thin border of the text panel.
About 1,100 strokes a frame, at most 30 frames a second.
"""
import math
import random
import time

import numpy as np
from PIL import Image, ImageDraw

import theme

TAU = math.tau
SS = 2                 # drawn this many times bigger, then shrunk: smooth edges
MAX_FPS = 30
BG = (8, 6, 13)        # #08060d, the page background
STATE = {"idle": 0, "starting": 0, "off": 0, "listening": 1, "thinking": 2, "speaking": 3}
ACCENTS = np.array([[168, 92, 239], [61, 250, 255], [255, 149, 41], [61, 250, 255]], float)
DOT_BASE = np.array([216, 154, 255], float)
WAVE_SPEED = (1, 2, 5, 4)
RIB_PROFILES = [(0, 2.65), (12, 1.05), (49, 1.70), (82, 2.45), (94, 1.10), (128, 1.45), (159, 2.20),
                (188, 1.45), (215, 2.75), (227, 1.05), (269, 1.65), (299, 2.35), (313, 1.10), (344, 1.55)]
BANDS = [(1.22, .42, -.29), (1.06, 1.07, .65), (1.14, -.82, -.57)]
ORBIT_PLANES = [(-.35, -.23, 1), (.52, .35, -1), (.81, -.39, 1), (-.72, .55, -1)]
# Fewer pieces than the full page: at orb size more would be smaller than a pixel.
RIB_STEPS, SHELL_TRACES, BAND_STEPS, INNER_STEPS, DOTS = 16, 220, 72, 40, 120


def _hsl(h, s, l):
    """CSS hsl() -> rgb 0..255."""
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][int(h // 60) % 6]
    return np.array([(r + m) * 255, (g + m) * 255, (b + m) * 255])


def _shell(r, a, b):
    return (r * math.cos(b) * math.cos(a), r * math.sin(b), r * math.cos(b) * math.sin(a))


def _rotate(p, axis, c, s):
    """rotateBand() from the page, for an (n, 3) array of points."""
    x, y, z = p[..., 0], p[..., 1], p[..., 2]
    if axis == 0:
        return np.stack([c * x + s * z, y, -s * x + c * z], -1)
    if axis == 1:
        return np.stack([x, c * y - s * z, s * y + c * z], -1)
    return np.stack([c * x - s * y, s * x + c * y, z], -1)


def _orbit(group, angle, radius):
    tilt, roll, _ = ORBIT_PLANES[group]
    x, z = radius * np.cos(angle), radius * np.sin(angle)
    y = z * math.sin(tilt)
    return np.stack([x * math.cos(roll) - y * math.sin(roll), x * math.sin(roll) + y * math.cos(roll),
                     z * math.cos(tilt)], -1)


def _gradient(size, stops):
    """A radial gradient (CSS-style stops of (offset, (r, g, b, a))) as an RGBA image."""
    half = size / 2
    yy, xx = np.mgrid[0:size, 0:size]
    d = np.clip(np.hypot(xx + .5 - half, yy + .5 - half) / half, 0, 1)
    offs = [s[0] for s in stops]
    out = np.zeros((size, size, 4))
    for ch in range(4):
        out[..., ch] = np.interp(d, offs, [s[1][ch] for s in stops])
    return Image.fromarray(out.astype(np.uint8), "RGBA")


class CoreRenderer:
    """Draws the core at a given size: render(t, state) -> an RGB image on its dark disc."""

    def __init__(self, size):
        self.size = int(size)
        self.last_t = None
        self.orbit_phase, self.orbit_rate = 0.0, 1.0
        self.level = 0.0
        self._build_parts()
        big = self.size * SS
        self.R = big * .36
        # Thin lines vanish at orb size: thicken them, more the smaller the orb.
        self.boost = max(1.0, min(2.0, 220 / self.size))
        self.yaw, self.pitch = .24, -.15
        # The round backdrop: the page's dark background and its soft violet glow.
        back = Image.new("RGBA", (big, big), BG + (255,))
        glow = _gradient(int(self.R * 3.6), [(0, (37, 17, 49, 255)), (.63, (21, 12, 32, 255)), (1, BG + (255,))])
        back.alpha_composite(glow, (big // 2 - glow.width // 2, big // 2 - glow.height // 2))
        self.backdrop = back.convert("RGB")
        self.heart = _gradient(int(self.R * 1.55 * 2 * 1.2), [
            (0, (245, 216, 255, 255)), (.10, (219, 139, 255, 255)), (.2, (174, 66, 241, 255)),
            (.42, (103, 38, 142, 201)), (1, (93, 24, 131, 0))])
        self.edge = tuple(int(theme.CORE_LINE[i:i + 2], 16) for i in (1, 3, 5))


    # ----- the pieces, as on the page -----
    def _build_parts(self):
        rnd = random.Random(3271)
        seg, kind, width, phase, ink, group = [], [], [], [], [], []

        def add(points, k, w, ph, i, g):
            seg.append(points)
            kind.append(k)
            width.append(w)
            phase.append(ph)
            ink.append(i)
            group.append(g)

        # ribs (and the bright trace beside the wide ones), turning slowly about the vertical axis
        for degrees, w in RIB_PROFILES:
            az = math.radians(degrees)

            def rib(u, off):
                if u in (0, 1):
                    return (0, -.98 if u == 0 else .98, 0)
                lat = (u - .5) * math.pi
                arch = math.sin(math.pi * u)
                sweep = .42 * math.sin(2.4 * u - .7) + arch * (.26 * math.sin(az + 4 * u) + .12 * math.cos(2 * az - 3 * u))
                return _shell(.98, az + sweep + off, lat)
            for j in range(RIB_STEPS):
                u, v = j / RIB_STEPS, (j + 1) / RIB_STEPS
                taper = .40 + .60 * math.sin(math.pi * (u + v) / 2)
                add([rib(u, 0), rib(v, 0)], "rib", taper * w, az + u * 5.4, .55, ("meridian", 0))
                if w > 2:
                    add([rib(u, .037), rib(v, .037)], "trace", taper * .68, az + u * 5.4, .62, ("meridian", 0))
        # the shell of short traces, drifting in three groups
        for j in range(SHELL_TRACES):
            a, b, r = rnd.random() * TAU, math.asin(rnd.random() * 2 - 1), .67 + .22 * rnd.random()
            add([_shell(r, a, b), _shell(r, a + .018 + rnd.random() * .115, b)], "drift", .55, rnd.random() * TAU,
                rnd.random(), ("drift", j % 3))
        # three tilted bands: dark tiles with lit traces along one edge
        tiles, tile_band, tile_ink = [], [], []
        for n, (rad, tilt, roll) in enumerate(BANDS):
            def ring(a, r, h):
                x, y = r * math.cos(a), r * math.sin(a) * math.sin(tilt) + h * math.cos(tilt)
                z = r * math.sin(a) * math.cos(tilt) - h * math.sin(tilt)
                return (x * math.cos(roll) - y * math.sin(roll), x * math.sin(roll) + y * math.cos(roll), z)
            for i in range(BAND_STEPS):
                a, b = i * TAU / BAND_STEPS, ((i + 1) % BAND_STEPS) * TAU / BAND_STEPS
                tiles.append([ring(a, rad, -.018), ring(b, rad, -.018), ring(b, rad, .018), ring(a, rad, .018)])
                tile_band.append(n)
                tile_ink.append(.62)
                add([ring(a, rad, .018), ring(b, rad, .018)], "band", 1.15, i * .08 * 144 / BAND_STEPS,
                    .97 if i % 9 < 3 else .46, ("band", n))
        # nested rings around the heart
        for inner, (plane, radius) in enumerate([(0, .34), (2, .40), (3, .46)]):
            for j in range(INNER_STEPS):
                a, b = TAU * j / INNER_STEPS, TAU * (j + 1) / INNER_STEPS
                pts = _orbit(plane, np.array([a, b]), radius)
                add([tuple(pts[0]), tuple(pts[1])], "trace", 1.6, a, .96, ("inner", inner))
        self.seg = np.array(seg, float)                    # (n, 2, 3)
        self.kind = np.array(kind)
        self.width = np.array(width)
        self.phase = np.array(phase)
        self.ink = np.array(ink)
        self.group = group
        self.groups = {}
        for i, g in enumerate(group):
            self.groups.setdefault(g, []).append(i)
        self.groups = {g: np.array(ix) for g, ix in self.groups.items()}
        self.tiles = np.array(tiles, float)                # (m, 4, 3)
        self.tile_band = np.array(tile_band)
        self.tile_ink = np.array(tile_ink)
        # particles on four tilted orbits
        self.dot_group = np.array([i % 4 for i in range(DOTS)])
        self.dot_angle = np.array([rnd.random() * TAU for _ in range(DOTS)])
        self.dot_radius = np.array([.41 + .37 * rnd.random() for _ in range(DOTS)])
        self.dot_ink = np.array([rnd.random() for _ in range(DOTS)])
        self.dot_width = np.array([.62 + 1.2 * rnd.random() for _ in range(DOTS)])
        self.dot_phase = np.array([rnd.random() * TAU for _ in range(DOTS)])
        # the hsl colour of each plain trace
        self.hsl = np.array([_hsl(263 + 23 * i, 1, (50 + 34 * i) / 100) for i in self.ink])

    # ----- each frame -----
    def _project(self, p, A, B, X, Y, R):
        x, y, z = p[..., 0], p[..., 1], p[..., 2]
        xx = x * math.cos(A) + z * math.sin(A)
        zz = z * math.cos(A) - x * math.sin(A)
        yy = y * math.cos(B) - zz * math.sin(B)
        depth = y * math.sin(B) + zz * math.cos(B)
        k = 3.8 / (3.8 - depth)
        return X + R * xx * k, Y + R * yy * k, depth

    def render(self, t, state):
        # orbit speed eases towards 3x while thinking, as on the page
        dt = 0 if self.last_t is None else max(0, min(.15, t - self.last_t))
        self.last_t = t
        target, decay = (3 if state == 2 else 1), math.exp(-5 * dt)
        self.orbit_phase = (self.orbit_phase + (target * dt + (self.orbit_rate - target) * (1 - decay) / 5) * TAU / 8) % TAU
        self.orbit_rate = target + (self.orbit_rate - target) * decay

        big = self.size * SS
        X = Y = big / 2
        R = self.R
        theta = TAU * t / 8
        A, B = self.yaw + .044 * math.sin(theta), self.pitch
        if state == 1:
            pulse = (1 - math.cos(TAU * t / 4)) / 2
        elif state == 3:
            syl = (1 - math.cos(TAU * t * 1.5)) / 2
            pulse = max(syl ** 1.4 * (.74 + .26 * math.cos(TAU * t / 2)), min(1.0, self.level * 2))
        else:
            pulse = 0.0
        beat = [.5 + .5 * math.sin(theta), .5 + .5 * math.sin(2 * theta), .5 + .5 * math.cos(4 * theta),
                .5 + .32 * math.sin(8 * theta) + .18 * math.sin(13 * theta)][state]

        # move every piece
        rot = {}
        m = TAU * t / 20
        rot[("meridian", 0)] = (0, math.cos(m), math.sin(m))
        for n, period in enumerate([24 / .9, -12 / .9, 8 / .9]):
            rot[("band", n)] = (n, math.cos(TAU * t / period), math.sin(TAU * t / period))
        for n, speed in enumerate([1, -1, 2]):
            rot[("drift", n)] = (n, math.cos(self.orbit_phase * speed), math.sin(self.orbit_phase * speed))
        for n, period in enumerate([16, -10, 8]):
            rot[("inner", n)] = ((n + 1) % 3, math.cos(TAU * t / period), math.sin(TAU * t / period))
        pts = np.empty_like(self.seg)
        for g, ix in self.groups.items():
            axis, c, s = rot[g]
            pts[ix] = _rotate(self.seg[ix], axis, c, s)
        sx, sy, sz = self._project(pts, A, B, X, Y, R)
        z = sz.mean(1)
        tiles = np.empty_like(self.tiles)
        for n in range(3):
            ix = self.tile_band == n
            axis, c, s = rot[("band", n)]
            tiles[ix] = _rotate(self.tiles[ix], axis, c, s)
        tx, ty, tz = self._project(tiles, A, B, X, Y, R)
        tile_z = tz.mean(1)
        speed = np.array([ORBIT_PLANES[g][2] for g in self.dot_group])
        ang = self.dot_angle + self.orbit_phase * speed
        head = np.empty((DOTS, 3))
        tail = np.empty((DOTS, 3))
        for g in range(4):
            ix = self.dot_group == g
            head[ix] = _orbit(g, ang[ix], self.dot_radius[ix])
            tail[ix] = _orbit(g, ang[ix] - .065 * speed[ix] * math.sqrt(self.orbit_rate), self.dot_radius[ix])
        hx, hy, hz = self._project(head, A, B, X, Y, R)
        lx, ly, _ = self._project(tail, A, B, X, Y, R)

        # colours, all at once
        front = np.clip((z + 1) / 2, .10, 1)
        shine = .52 + .48 * np.cos(self.phase - theta * (3 if state == 2 else 1))
        mix = np.clip((self.ink - .18) * 1.65, 0, 1) if state else np.zeros_like(self.ink)
        tint = DOT_BASE + (ACCENTS[state] - DOT_BASE) * mix[:, None]
        wave = np.maximum(0, np.cos(self.phase - theta * WAVE_SPEED[state])) ** 3
        is_band = self.kind == "band"
        if state:
            intensity = np.where(is_band, .72 + .28 * wave, np.minimum(1, 1.35 * wave) * (.96 + .04 * beat))
        else:
            intensity = np.zeros_like(wave)
        lit = (self.kind == "rib") | (is_band & (self.ink > .9))
        lit_rgb = ACCENTS[0] + (ACCENTS[state] - ACCENTS[0]) * intensity[:, None]

        img = self.backdrop.copy()
        d = ImageDraw.Draw(img, "RGBA")

        def line(x1, y1, x2, y2, rgb, alpha, w):
            w *= SS
            if w < 1:            # thinner than a pixel: a fainter 1-pixel line
                alpha, w = alpha * w, 1
            d.line((x1, y1, x2, y2), fill=(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(255 * min(1, alpha))),
                   width=int(round(w)))

        heart_drawn = False
        order = np.argsort(np.concatenate([z, tile_z, hz]))
        n_seg, n_tile = len(z), len(tile_z)
        scale = R / 165 / SS * self.boost   # the page's widths are in proportion to R
        for i in order:
            depth = (z[i] if i < n_seg else tile_z[i - n_seg] if i < n_seg + n_tile else hz[i - n_seg - n_tile])
            if not heart_drawn and depth >= 0:
                self._heart(img, X, Y, R, beat, pulse)
                d = ImageDraw.Draw(img, "RGBA")
                heart_drawn = True
            if i < n_seg:
                k = self.kind[i]
                x1, y1, x2, y2 = sx[i, 0], sy[i, 0], sx[i, 1], sy[i, 1]
                f = front[i]
                if k == "drift":
                    line(x1, y1, x2, y2, tint[i], .22 + .49 * f, self.width[i] * scale)
                elif lit[i]:
                    line(x1, y1, x2, y2, lit_rgb[i], .24 + .70 * f, self.width[i] * scale)
                    if intensity[i] > .18:
                        line(x1, y1, x2, y2, ACCENTS[state], .17 * intensity[i] * f,
                             self.width[i] * R / 53 / SS * self.boost)
                else:
                    line(x1, y1, x2, y2, self.hsl[i], .12 + f * (.36 + .48 * shine[i]), self.width[i] * scale)
            elif i < n_seg + n_tile:
                j = i - n_seg
                f = max(.10, min(1, (tile_z[j] + 1) / 2))
                v = 8 + f * (10 + 24 * self.tile_ink[j])
                poly = list(zip(tx[j], ty[j]))
                d.polygon(poly, fill=(int(min(255, v * 1.3)), int(v * .65), int(min(255, v * 1.9)), 255),
                          outline=(189, 121, 242, int(255 * (.09 + .38 * f))))
            else:
                j = i - n_seg - n_tile
                f = max(.10, min(1, (hz[j] + 1) / 2))
                dshine = .52 + .48 * math.cos(self.dot_phase[j] - theta * (3 if state == 2 else 1))
                bright = (.35 + .60 * f) * (.8 + .2 * dshine)
                m_ = min(1, max(0, (self.dot_ink[j] - .18) * 1.65)) if state else 0
                rgb = DOT_BASE + (ACCENTS[state] - DOT_BASE) * m_
                line(lx[j], ly[j], hx[j], hy[j], rgb, bright * .68, self.dot_width[j] * R / 230 / SS * self.boost)
                r = max(.6, self.dot_width[j] * R / 220 * self.boost)
                d.ellipse((hx[j] - r, hy[j] - r, hx[j] + r, hy[j] + r),
                          fill=(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(255 * min(1, bright))))
        if not heart_drawn:
            self._heart(img, X, Y, R, beat, pulse)
            d = ImageDraw.Draw(img, "RGBA")
        img = img.resize((self.size, self.size), Image.LANCZOS)
        ImageDraw.Draw(img).ellipse((0, 0, self.size - 1, self.size - 1), outline=self.edge)
        return img

    def _heart(self, img, X, Y, R, beat, pulse):
        rad = 1.55 * R * (.63 + .07 * beat + .24 * pulse)
        size = max(2, int(rad * 2))
        sprite = self.heart.resize((size, size), Image.BILINEAR)
        rgba = img.convert("RGBA")
        rgba.alpha_composite(sprite, (int(X - size / 2), int(Y - size / 2)))
        img.paste(rgba.convert("RGB"))


def still(size, state=0, t=3.0):
    """One frame as an RGBA image: the disc with smooth, see-through edges (Rainmeter's skin uses these)."""
    r = CoreRenderer(size)
    img = r.render(t, state).convert("RGBA")
    big = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(big).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    img.putalpha(big.resize((size, size), Image.LANCZOS))
    return img


class CoreOrb:
    """Drop-in for gui.Orb: CoreOrb(canvas, cx, cy, radius) and frame(status, level)."""
    HIT = 0.49   # gui.py: the click area is the whole disc

    def __init__(self, canvas, cx, cy, radius):
        self.c, self.cx, self.cy = canvas, cx, cy
        self.size = int(round(min(cx, cy) * 2))          # the orb window's size
        self.colours = {}                                 # gui sets this; the core keeps the page's colours
        self.core = CoreRenderer(self.size)
        self.t0 = time.perf_counter()
        self.drawn_at = 0.0
        mask = Image.new("L", (self.size * SS, self.size * SS), 0)
        ImageDraw.Draw(mask).ellipse((SS, SS, self.size * SS - SS - 1, self.size * SS - SS - 1), fill=255)
        self.mask = mask.resize((self.size, self.size), Image.BILINEAR).point(lambda v: 255 if v > 127 else 0)
        try:
            key = canvas.winfo_rgb(canvas.cget("bg"))
            self.key = tuple(v // 257 for v in key)
        except Exception:
            self.key = BG
        from PIL import ImageTk   # only the orb window needs Tk; still() doesn't
        self.photo = ImageTk.PhotoImage(Image.new("RGB", (self.size, self.size), self.key))
        self.item = canvas.create_image(cx, cy, image=self.photo)
        self.frame("idle")

    def frame(self, status, level=0.0):
        now = time.perf_counter()
        self.core.level = max(level, self.core.level * .85)
        if now - self.drawn_at < 1 / MAX_FPS:
            return
        self.drawn_at = now
        try:
            img = self.core.render(now - self.t0, STATE.get(status, 0))
            out = Image.new("RGB", (self.size, self.size), self.key)   # see-through outside the disc on Windows
            out.paste(img, (0, 0), self.mask)
            self.photo.paste(out)
        except Exception as e:   # never take the widget down over one frame
            print(f"[orb] couldn't draw the core: {e}")
