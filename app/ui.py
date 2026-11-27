"""Rendering: Arcade HUD, Performance Visualizer, calibration screen and overlays.

Layout is relative to the window size (unit `u` = 1 px at 1280x720), so the same
code looks sharp windowed and fullscreen. All drawing is software pygame.
"""
from __future__ import annotations

import math
import time
from collections import deque

import numpy as np
import pygame

from . import config
from . import controller_mapping as cm
from .beat_patterns import ROLES
from .scale_engine import note_name
from .visualizer import Background, Flash, Particles, Rings, Spectrum, blit_glow, mix, scale_col

CYAN = (0, 235, 255)
PINK = (255, 50, 190)
PURPLE = (150, 90, 255)
YELLOW = (255, 215, 60)
GREEN = (70, 255, 140)
RED = (255, 60, 80)
WHITE = (235, 235, 255)
DIM = (120, 115, 160)
PANEL = (14, 10, 32, 205)
PAD_COLORS = {cm.CROSS: (80, 170, 255), cm.CIRCLE: (255, 70, 100), cm.SQUARE: (255, 95, 220), cm.TRIANGLE: (60, 255, 190)}
ROLE_COLORS = {"kick": (0, 235, 255), "snare": (255, 70, 120), "chh": (255, 215, 60), "ohh": (255, 150, 40), "perc": (160, 110, 255)}
ROLE_NAMES = {"kick": "KICK", "snare": "SNARE", "chh": "HAT", "ohh": "OPEN", "perc": "PERC"}


# ---------------------------------------------------------------- text
class Text:
    def __init__(self):
        self.paths = {
            "label": pygame.font.match_font("liberationsansnarrow", bold=True) or pygame.font.match_font("liberationsans", bold=True),
            "mono": pygame.font.match_font("dejavusansmono", bold=True),
        }
        self.fonts: dict = {}
        self.cache: dict = {}

    def font(self, kind: str, size: int) -> pygame.font.Font:
        key = (kind, size)
        f = self.fonts.get(key)
        if f is None:
            f = pygame.font.Font(self.paths.get(kind), max(6, size))
            self.fonts[key] = f
        return f

    def render(self, s: str, kind: str, size: int, color) -> pygame.Surface:
        key = (s, kind, size, color)
        surf = self.cache.get(key)
        if surf is None:
            surf = self.font(kind, size).render(s, True, color)
            self.cache[key] = surf
            if len(self.cache) > 900:
                for k in list(self.cache)[:300]:
                    del self.cache[k]
        return surf

    def draw(self, dst, s, pos, kind="label", size=20, color=WHITE, anchor="topleft", glow_col=None, glow_k=0.6):
        surf = self.render(s, kind, size, color)
        r = surf.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
        if glow_col is not None:
            blit_glow(dst, glow_col, r.center, int(max(r.w, r.h) * 0.62), glow_k * 0.35)
        dst.blit(surf, r)
        return r


# ---------------------------------------------------------------- shapes
def draw_symbol(surf, b, c, r, color, width, fill=None):
    x, y = c
    r = max(4, int(r))
    w = max(1, int(width))
    if b == cm.CROSS:
        k = r * 0.72
        if fill:
            pygame.draw.circle(surf, fill, (int(x), int(y)), r)
        pygame.draw.line(surf, color, (x - k, y - k), (x + k, y + k), w + 1)
        pygame.draw.line(surf, color, (x - k, y + k), (x + k, y - k), w + 1)
    elif b == cm.CIRCLE:
        if fill:
            pygame.draw.circle(surf, fill, (int(x), int(y)), r)
        pygame.draw.circle(surf, color, (int(x), int(y)), int(r * 0.8), w)
    elif b == cm.SQUARE:
        k = r * 0.7
        rect = pygame.Rect(0, 0, 2 * k, 2 * k)
        rect.center = (int(x), int(y))
        if fill:
            pygame.draw.rect(surf, fill, rect)
        pygame.draw.rect(surf, color, rect, w)
    elif b == cm.TRIANGLE:
        k = r * 0.85
        pts = [(x, y - k), (x + k * 0.92, y + k * 0.6), (x - k * 0.92, y + k * 0.6)]
        if fill:
            pygame.draw.polygon(surf, fill, pts)
        pygame.draw.polygon(surf, color, pts, w)


_panel_cache: dict = {}


def panel(surf, rect, color=CYAN, alpha_fill=PANEL, title=None, text=None, u=1.0, glow_k=0.0):
    key = (rect.size, alpha_fill)
    p = _panel_cache.get(key)
    if p is None:
        p = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame.draw.rect(p, alpha_fill, p.get_rect(), border_radius=int(14 * u))
        _panel_cache[key] = p
    surf.blit(p, rect)
    pygame.draw.rect(surf, scale_col(color, 0.55 + glow_k * 0.45), rect, max(1, int(2 * u)), border_radius=int(14 * u))
    if title and text:
        text.draw(surf, title, (rect.x + 14 * u, rect.y + 8 * u), size=int(17 * u), color=scale_col(color, 0.95))


# ---------------------------------------------------------------- virtual DualSense
BODY = [(0.20, 0.10), (0.80, 0.10), (0.90, 0.15), (0.97, 0.33), (1.0, 0.60), (0.98, 0.84), (0.92, 0.97), (0.84, 1.0),
        (0.77, 0.90), (0.69, 0.71), (0.61, 0.65), (0.39, 0.65), (0.31, 0.71), (0.23, 0.90), (0.16, 1.0), (0.08, 0.97),
        (0.02, 0.84), (0.0, 0.60), (0.03, 0.33), (0.10, 0.15)]


class VirtualPad:
    def __init__(self):
        self.cache_key = None
        self.static = None

    def _build(self, w, h, color):
        s = pygame.Surface((w, h), pygame.SRCALPHA)
        pts = [(x * w, y * h) for x, y in BODY]
        pygame.draw.polygon(s, (16, 12, 36, 235), pts)
        pygame.draw.polygon(s, scale_col(color, 0.8) + (255,), pts, 3)
        tp = pygame.Rect(0.33 * w, 0.13 * h, 0.34 * w, 0.30 * h)
        pygame.draw.rect(s, (24, 20, 52, 255), tp, border_radius=int(0.03 * w))
        pygame.draw.rect(s, scale_col(color, 0.45) + (255,), tp, 2, border_radius=int(0.03 * w))
        for sx in (0.36, 0.64):
            pygame.draw.circle(s, (8, 6, 20, 255), (int(sx * w), int(0.66 * h)), int(0.075 * w))
            pygame.draw.circle(s, scale_col(color, 0.4) + (255,), (int(sx * w), int(0.66 * h)), int(0.075 * w), 2)
        self.static = s

    @staticmethod
    def anchor(name, rect):
        """(x, y, radius) of a control on the drawn controller."""
        w, h, X, Y = rect.w, rect.h, rect.x, rect.y

        def P(px, py):
            return X + px * w, Y + py * h

        face = {cm.TRIANGLE: (0, -1), cm.CIRCLE: (1, 0), cm.CROSS: (0, 1), cm.SQUARE: (-1, 0)}
        dpad = {cm.UP: (0, -1), cm.DOWN: (0, 1), cm.LEFT: (-1, 0), cm.RIGHT: (1, 0)}
        if name in face:
            cx, cy = P(0.82, 0.36)
            dx, dy = face[name]
            return cx + dx * 0.07 * w, cy + dy * 0.07 * w, 0.05 * w
        if name in dpad:
            cx, cy = P(0.18, 0.36)
            dx, dy = dpad[name]
            return cx + dx * 0.052 * w, cy + dy * 0.052 * w, 0.04 * w
        table = {cm.L1: (0.20, 0.02, 0.11), cm.R1: (0.80, 0.02, 0.11), "L2": (0.20, -0.085, 0.11), "R2": (0.80, -0.085, 0.11),
                 cm.CREATE: (0.27, 0.17, 0.035), cm.OPTIONS: (0.73, 0.17, 0.035), cm.PS: (0.5, 0.56, 0.035),
                 "LSTICK": (0.36, 0.66, 0.085), "L3": (0.36, 0.66, 0.085), "RSTICK": (0.64, 0.66, 0.085), "R3": (0.64, 0.66, 0.085)}
        px, py, r = table.get(name, (0.5, 0.5, 0.05))
        x, y = P(px, py)
        return x, y, r * w

    def draw(self, surf, rect, held: set, axes: dict, color, text: Text, u: float, flash: dict):
        w, h = rect.w, rect.h
        key = (w, h, color)
        if key != self.cache_key:
            self._build(w, h, color)
            self.cache_key = key
        X, Y = rect.x, rect.y

        def P(px, py):
            return (int(X + px * w), int(Y + py * h))

        # triggers + shoulders (above the body)
        for side, (x0, lab_t, lab_b, ax) in enumerate(((0.10, "L2", "L1", "L2"), (0.70, "R2", "R1", "R2"))):
            v = axes.get(ax, 0.0)
            tr = pygame.Rect(*P(x0, -0.13), int(0.2 * w), int(0.09 * h))
            pygame.draw.rect(surf, (30, 24, 60), tr, border_radius=int(6 * u))
            if v > 0:
                fr = tr.copy()
                fr.w = int(tr.w * v)
                pygame.draw.rect(surf, PINK, fr, border_radius=int(6 * u))
                blit_glow(surf, PINK, fr.center, int(fr.w * 0.6 + 8), 0.5 * v)
            pygame.draw.rect(surf, scale_col(PINK, 0.7), tr, 2, border_radius=int(6 * u))
            text.draw(surf, lab_t, tr.center, size=int(13 * u), color=WHITE, anchor="center")
            sb = pygame.Rect(*P(x0, -0.02), int(0.2 * w), int(0.08 * h))
            on = (cm.L1 if side == 0 else cm.R1) in held
            pygame.draw.rect(surf, CYAN if on else (30, 24, 60), sb, border_radius=int(5 * u))
            pygame.draw.rect(surf, scale_col(CYAN, 0.7), sb, 2, border_radius=int(5 * u))
            text.draw(surf, lab_b, sb.center, size=int(12 * u), color=(10, 10, 20) if on else WHITE, anchor="center")
            if on:
                blit_glow(surf, CYAN, sb.center, int(0.14 * w), 0.6)

        surf.blit(self.static, rect)
        # light bar strips beside the touchpad
        pygame.draw.line(surf, color, P(0.335, 0.45), P(0.40, 0.45), max(2, int(3 * u)))
        pygame.draw.line(surf, color, P(0.60, 0.45), P(0.665, 0.45), max(2, int(3 * u)))
        # d-pad
        dc = P(0.18, 0.36)
        a = 0.045 * w
        for b, (dx, dy) in ((cm.UP, (0, -1)), (cm.DOWN, (0, 1)), (cm.LEFT, (-1, 0)), (cm.RIGHT, (1, 0))):
            cx, cy = dc[0] + dx * a * 1.15, dc[1] + dy * a * 1.15
            r = pygame.Rect(0, 0, a * 1.1, a * 1.1)
            r.center = (int(cx), int(cy))
            on = b in held
            pygame.draw.rect(surf, YELLOW if on else (36, 30, 70), r, border_radius=int(3 * u))
            pygame.draw.rect(surf, scale_col(YELLOW, 0.6), r, 1, border_radius=int(3 * u))
            if on:
                blit_glow(surf, YELLOW, r.center, int(a * 1.6), 0.7)
        # face buttons
        fc = P(0.82, 0.36)
        for b, (dx, dy) in ((cm.TRIANGLE, (0, -1)), (cm.CIRCLE, (1, 0)), (cm.CROSS, (0, 1)), (cm.SQUARE, (-1, 0))):
            c = (fc[0] + dx * 0.07 * w, fc[1] + dy * 0.07 * w)
            col = PAD_COLORS[b]
            on = b in held
            f = flash.get(b, 0.0)
            pygame.draw.circle(surf, col if on else (30, 24, 60), (int(c[0]), int(c[1])), int(0.035 * w))
            draw_symbol(surf, b, c, 0.022 * w, (12, 10, 24) if on else col, max(2, 2 * u))
            if on or f > 0.05:
                blit_glow(surf, col, (int(c[0]), int(c[1])), int(0.09 * w), max(f, 0.7 if on else 0))
        # small buttons
        for b, (px, py), lab in ((cm.CREATE, (0.27, 0.17), "CREATE"), (cm.OPTIONS, (0.73, 0.17), "OPTIONS")):
            r = pygame.Rect(0, 0, 0.035 * w, 0.06 * h)
            r.center = P(px, py)
            on = b in held
            pygame.draw.rect(surf, WHITE if on else (40, 34, 80), r, border_radius=int(4 * u))
            text.draw(surf, lab, (r.centerx, r.top - 2 * u), size=int(9 * u), color=DIM, anchor="midbottom")
        pygame.draw.circle(surf, WHITE if cm.PS in held else (40, 34, 80), P(0.5, 0.56), int(0.02 * w))
        # sticks
        for b, (px, py), (ax, ay), col in ((cm.L3, (0.36, 0.66), ("LX", "LY"), CYAN), (cm.R3, (0.64, 0.66), ("RX", "RY"), PINK)):
            base = P(px, py)
            off = (axes.get(ax, 0) * 0.045 * w, axes.get(ay, 0) * 0.045 * w)
            k = (int(base[0] + off[0]), int(base[1] + off[1]))
            mag = math.hypot(axes.get(ax, 0), axes.get(ay, 0))
            if mag > 0.05:
                blit_glow(surf, col, k, int(0.08 * w), 0.3 + 0.6 * mag)
            pygame.draw.circle(surf, (50, 44, 96) if b not in held else col, k, int(0.05 * w))
            pygame.draw.circle(surf, col, k, int(0.05 * w), max(2, int(2 * u)))
            pygame.draw.circle(surf, scale_col(col, 0.5), k, int(0.025 * w), 1)


# ---------------------------------------------------------------- the UI
class UI:
    def __init__(self, screen, arcade, engine, inp, settings):
        self.screen = screen
        self.arc = arcade
        self.engine = engine
        self.inp = inp
        self.settings = settings
        self.text = Text()
        self.bg = Background()
        self.parts = Particles()
        self.rings = Rings()
        self.flash = Flash()
        self.spec = Spectrum(40)
        self.vpad = VirtualPad()
        self.view = settings.get("visual_mode", "hud")   # hud | viz
        self.calibrating = False
        self.help = False
        self.onboarding = settings.get("onboarding", True)
        self.onboard_t = time.perf_counter()
        self.pad_flash = {b: 0.0 for b in cm.FACE_BUTTONS}
        self.pad_bump = {b: 0.0 for b in cm.FACE_BUTTONS}
        self.pad_note = {b: "" for b in cm.FACE_BUTTONS}
        self.banners: list = []      # [kind, title, sub, color, t0]
        self.achs: deque = deque()
        self.ach_cur = None
        self.beat = 0.0
        self.last_step = -1
        self.free_beat = 0.0
        self.shake = 0.0
        self.trail: deque = deque(maxlen=18)
        self.glitch = 0.0
        self.bass_wave = 0.0
        self.big_symbol = None
        self.combo_bump = 0.0
        self.last_combo = 0
        self.rec_flash = None
        self.pad_pos: dict = {}
        self.rects: dict = {}        # HUD areas (for tutorial highlights)
        self.crect = None            # where the virtual DualSense is drawn
        self.tutorial = None         # set by main.py
        self.t = 0.0
        self.resize(screen.get_size())

    def resize(self, size):
        self.W, self.H = size
        self.u = min(self.W / 1280, self.H / 720)
        _panel_cache.clear()

    # ------------------------------------------------ events from the game
    def _consume(self):
        A = self.arc
        u = self.u
        while A.events:
            e = A.events.popleft()
            if e.kind == "hit":
                b, pad = e.a, e.b
                self.pad_flash[b] = 1.0
                self.pad_bump[b] = 1.0
                self.pad_note[b] = e.c or ""
                self.onboarding = False if self.onboarding and time.perf_counter() - self.onboard_t > 1.0 else self.onboarding
                self._hit_fx(b, pad)
                self.big_symbol = (b, time.perf_counter())
            elif e.kind == "bank":
                self.banners = [x for x in self.banners if x[0] not in ("bank", "mode")]   # newest big banner wins
                self.banners.append(["bank", e.a, e.c, e.b, time.perf_counter()])
                cx, cy = self.stage_center
                self.parts.burst(cx, cy, e.b, 40, 700 * u, life=0.9, size=7, gravity=False)
            elif e.kind == "mode":
                self.banners = [x for x in self.banners if x[0] not in ("bank", "mode")]
                self.banners.append(["mode", e.a, e.c, e.b, time.perf_counter()])
            elif e.kind in ("groove", "scale", "info"):
                self.banners.append(["info", str(e.a), "", YELLOW if e.kind != "scale" else CYAN, time.perf_counter()])
            elif e.kind == "ach":
                self.achs.append((e.a, e.b))
            elif e.kind == "rec":
                self.banners.append(["info", e.b if e.a else e.b, "", RED, time.perf_counter()])
            elif e.kind == "replay":
                self.banners.append(["info", ("REPLAY: " + e.b) if e.a else "REPLAY STOPPED", "", GREEN, time.perf_counter()])
        self.banners = [b for b in self.banners if time.perf_counter() - b[4] < (1.6 if b[0] != "info" else 1.3)][-3:]

    def _hit_fx(self, b, pad):
        u = self.u
        x, y = self.pad_pos.get(b, self.stage_center)
        col = PAD_COLORS[b]
        fx = pad.fx
        if fx == "kick":
            self.rings.add(x, y, col, 30 * u, 950, 0.5, 6)
            self.rings.add(*self.stage_center, self.arc.bank.color, 60 * u, 1300, 0.6, 3)
            self.parts.burst(x, y, col, 18, 520 * u, life=0.6, size=6)
            self.shake = max(self.shake, 7 * u)
            self.flash.hit(col, 0.18)
        elif fx == "snare":
            self.flash.hit(WHITE, 0.32)
            self.parts.burst(x, y, col, 34, 650 * u, spread=math.pi * 1.2, angle=-math.pi / 2, life=0.7, size=5)
        elif fx == "hat":
            self.parts.burst(x, y, YELLOW, 10, 900 * u, life=0.25, size=3, gravity=False)
        elif fx == "perc":
            self.rings.add(x, y, col, 20 * u, 600, 0.35, 3)
            self.parts.burst(x, y, col, 12, 400 * u, life=0.5, size=4)
        elif fx == "bass":
            self.bass_wave = 1.0
            self.rings.add(x, y, col, 40 * u, 500, 0.9, 8)
            self.shake = max(self.shake, 4 * u)
        elif fx == "synth":
            for k in range(3):
                self.parts.burst(x, y, mix(col, WHITE, 0.3 * k), 8, 300 * u + 120 * k * u, life=1.0, size=5, gravity=False)
            self.rings.add(x, y, col, 25 * u, 420, 0.7, 3)
        else:  # chaos
            self.glitch = 0.25
            rc = [(255, 60, 60), (60, 255, 220), (255, 230, 60), (255, 80, 255)]
            for k in range(4):
                self.parts.burst(x, y, rc[k], 9, 800 * u, life=0.5, size=5)
            self.flash.hit(rc[np.random.randint(4)], 0.25)
            self.shake = max(self.shake, 6 * u)

    def _seq_feedback(self, dt):
        eng = self.engine
        while eng.hits:
            role, vel = eng.hits.popleft()
            if role == "kick":
                self.rings.add(*self.stage_center, self.arc.bank.color, 40 * self.u, 800, 0.45, 2)
            elif role == "snare":
                self.flash.hit(WHITE, 0.08 * vel)
        seq = eng.seq
        if seq.running and seq.step != self.last_step:
            if seq.step % 4 == 0:
                self.beat = 1.0
            self.last_step = seq.step
        elif not seq.running:
            self.free_beat += dt * self.arc.bpm / 60.0
            if self.free_beat >= 1.0:
                self.free_beat -= 1.0
                self.beat = 0.6
            self.last_step = -1
        self.beat *= math.exp(-6 * dt)

    # ------------------------------------------------ requests (keys / buttons the UI owns)
    def handle_request(self, r) -> None:
        if r == cm.VISUAL:
            self.view = "viz" if self.view == "hud" else "hud"
            self.settings["visual_mode"] = self.view
        elif r == cm.CALIBRATE:
            self.calibrating = not self.calibrating
        elif r == cm.HELP:
            self.help = not self.help
        elif r == cm.ONBOARD:
            self.onboarding = not self.onboarding
            self.onboard_t = time.perf_counter()
            self.settings["onboarding"] = self.onboarding

    def calibration_input(self, e) -> bool:
        """While calibrating, the D-pad edits dead zones. Returns True if consumed."""
        if not self.calibrating or not e.down:
            return False
        if e.button in (cm.UP, cm.DOWN):
            config.STICK_DEADZONE = round(min(0.35, max(0.02, config.STICK_DEADZONE + (0.01 if e.button == cm.UP else -0.01))), 2)
            self.settings["stick_deadzone"] = config.STICK_DEADZONE
            return True
        if e.button in (cm.LEFT, cm.RIGHT):
            config.TRIGGER_DEADZONE = round(min(0.3, max(0.0, config.TRIGGER_DEADZONE + (0.01 if e.button == cm.RIGHT else -0.01))), 2)
            self.settings["trigger_deadzone"] = config.TRIGGER_DEADZONE
            return True
        return False

    # ------------------------------------------------ frame
    def draw(self, dt: float) -> None:
        self.t += dt
        self._consume()
        self._seq_feedback(dt)
        self.spec.update(self.engine.scope, dt)
        for b in cm.FACE_BUTTONS:
            self.pad_flash[b] *= math.exp(-7 * dt)
            self.pad_bump[b] *= math.exp(-12 * dt)
        self.shake *= math.exp(-14 * dt)
        self.glitch = max(0.0, self.glitch - dt)
        self.bass_wave *= math.exp(-2.5 * dt)
        s = self.screen
        self.bg.draw(s, self.arc.bank.color, self.beat, self.arc.bpm, dt, self.t, min(1.0, self.spec.energy))
        if self.calibrating:
            self.draw_calibration()
        elif self.view == "viz":
            self.draw_viz(dt)
        else:
            self.draw_hud(dt)
        self.parts.update(dt, 420 * self.u)
        if not self.calibrating:
            self.rings.update_draw(s, dt, self.u)
            self.parts.draw(s, self.u)
            self.flash.draw(s, dt)
        if self.glitch > 0:
            self._draw_glitch()
        self._draw_overlays(dt)

    # ------------------------------------------------ HUD
    @property
    def stage_center(self):
        return (self.W // 2, int(300 * self.u))

    def _top_bar(self):
        s, u, T, A = self.screen, self.u, self.text, self.arc
        T.draw(s, "DUALBEAT", (24 * u, 12 * u), size=int(40 * u), color=CYAN, glow_col=CYAN, glow_k=0.5)
        T.draw(s, "ARCADE", (26 * u, 52 * u), size=int(20 * u), color=PINK)
        # right cards
        x = self.W - 20 * u
        for cap, val, col in (("SCALE", A.scale.key_name, CYAN), ("MODE", A.mode.name, A.mode.color),
                              ("BANK", A.bank.name, A.bank.color)):
            r = T.render(val, "label", int(22 * u), col)
            w = max(r.get_width(), 50 * u) + 22 * u
            rect = pygame.Rect(int(x - w), int(14 * u), int(w), int(56 * u))
            panel(s, rect, col, u=u)
            self.rects[cap.lower()] = rect
            T.draw(s, cap, (rect.x + 11 * u, rect.y + 5 * u), size=int(13 * u), color=DIM)
            s.blit(r, (rect.x + 11 * u, rect.y + 23 * u))
            x = rect.x - 10 * u
        cards_left = x
        # BPM with beat dots, centred in the free space between the logo and the cards
        cx = int((230 * u + cards_left) / 2)
        self.rects["bpm"] = pygame.Rect(int(cx - 100 * u), int(2 * u), int(200 * u), int(90 * u))
        bump = 1.0 + 0.06 * self.beat
        T.draw(s, f"{A.bpm}", (cx, 4 * u), kind="mono", size=int(56 * u * bump), color=WHITE, anchor="midtop",
               glow_col=A.bank.color, glow_k=0.4 + 0.8 * self.beat)
        seq = self.engine.seq
        beat_i = (seq.step // 4) % 4 if seq.running else int(self.t * A.bpm / 60) % 4
        T.draw(s, "BPM", (cx - 52 * u, 76 * u), size=int(15 * u), color=DIM, anchor="midright")
        for i in range(4):
            on = i == beat_i
            c = (int(cx - 36 * u + i * 24 * u), int(76 * u))
            pygame.draw.circle(s, A.bank.color if on else (50, 44, 90), c, int(5 * u))
            if on:
                blit_glow(s, A.bank.color, c, int(16 * u), 0.5 + self.beat * 0.6)
        if A.game.enabled and A.game.combo >= 3:
            if A.game.combo != self.last_combo:
                self.combo_bump = 1.0
            self.combo_bump *= 0.9
            T.draw(s, f"COMBO x{A.game.combo}", (cx + 60 * u, 76 * u), size=int((20 + 8 * self.combo_bump) * u),
                   color=YELLOW, anchor="midleft", glow_col=YELLOW, glow_k=0.3 + self.combo_bump)
        self.last_combo = A.game.combo
        # connection + rec
        conn = self.inp.pads.connected
        lab = (self.inp.pads.active.label.upper() if conn else "NO CONTROLLER - KEYBOARD")
        T.draw(s, lab, (self.W - 22 * u, 78 * u), size=int(14 * u), color=GREEN if conn else YELLOW, anchor="topright")
        if A.rec.active:
            on = int(self.t * 2) % 2 == 0
            p = (int(x - 30 * u), int(42 * u))
            pygame.draw.circle(s, RED if on else (120, 20, 30), p, int(11 * u))
            if on:
                blit_glow(s, RED, p, int(30 * u), 0.8)
            sec = int(A.wav.seconds) if A.wav.active else 0
            T.draw(s, f"REC {sec // 60}:{sec % 60:02d}", (p[0] - 18 * u, p[1]), size=int(20 * u), color=RED, anchor="midright")
        if A.replay.active:
            T.draw(s, "REPLAY", (x - 20 * u, 30 * u), size=int(20 * u), color=GREEN, anchor="topright")
            pr = pygame.Rect(int(x - 110 * u), int(56 * u), int(90 * u), int(5 * u))
            pygame.draw.rect(s, (40, 60, 40), pr)
            pr.w = int(pr.w * A.replay.progress)
            pygame.draw.rect(s, GREEN, pr)

    def _pads(self):
        s, u, T, A = self.screen, self.u, self.text, self.arc
        cx, cy = self.stage_center
        jx = int(np.random.uniform(-1, 1) * self.shake)
        jy = int(np.random.uniform(-1, 1) * self.shake)
        cx, cy = cx + jx, cy + jy
        d = 102 * u
        R = 50 * u
        self.pad_pos = {}
        self.rects["pads"] = pygame.Rect(int(cx - d * 1.25 - R - 12 * u), int(cy - d - R - 12 * u),
                                         int(2 * (d * 1.25 + R + 12 * u)), int(2 * (d + R + 12 * u)))
        held = self.inp.state.held | {b for b in A.held_tonal}
        # bass wave behind the pads
        if self.bass_wave > 0.03:
            pts = []
            for i in range(0, 61):
                x = cx - 300 * u + i * 10 * u
                y = cy + math.sin(i * 0.35 + self.t * 9) * 40 * u * self.bass_wave
                pts.append((x, y))
            pygame.draw.lines(s, scale_col(A.bank.color, 0.4 + 0.6 * self.bass_wave), False, pts, max(2, int(3 * u)))
        for b, (dx, dy) in ((cm.TRIANGLE, (0, -1)), (cm.CIRCLE, (1, 0)), (cm.CROSS, (0, 1)), (cm.SQUARE, (-1, 0))):
            pad = A.bank.pads[b]
            col = PAD_COLORS[b]
            x, y = cx + dx * d * 1.25, cy + dy * d
            self.pad_pos[b] = (x, y)
            f = self.pad_flash[b]
            on = b in held
            r = R * (1 + 0.14 * self.pad_bump[b])
            blit_glow(s, col, (int(x), int(y)), int(r * 2.1), 0.25 + 0.9 * f + (0.4 if on else 0))
            pygame.draw.circle(s, mix((14, 10, 30), col, 0.15 + 0.55 * f + (0.25 if on else 0)), (int(x), int(y)), int(r))
            pygame.draw.circle(s, col, (int(x), int(y)), int(r), max(2, int(3 * u)))
            draw_symbol(s, b, (x, y), r * 0.62, mix(col, WHITE, f), max(3, int(5 * u)))
            # label
            lab_y = y + r + 6 * u if dy >= 0 else y - r - 6 * u
            anchor = "midtop" if dy >= 0 else "midbottom"
            if dx != 0:
                lab_y = y + r + 6 * u
                anchor = "midtop"
            T.draw(s, pad.label, (x, lab_y), size=int(17 * u), color=mix(DIM, WHITE, max(f, 0.35)), anchor=anchor)
            notes = A.last_notes.get(b)
            if notes and (on or f > 0.05):
                note_s = " ".join(n for n in notes if n)
                if note_s:
                    T.draw(s, note_s, (x, y + (r + 38 * u if anchor == "midtop" else -r - 38 * u)), kind="mono",
                           size=int(15 * u), color=col, anchor="center")
        # centre: current note / tuning
        if A.bank.tonal:
            n = note_name(A.scale.notes()[0])
            T.draw(s, n, (cx, cy), kind="mono", size=int(30 * u), color=WHITE, anchor="center", glow_col=CYAN, glow_k=0.3)
        else:
            semis = round(12 * math.log2(A.scale.drum_tune()))
            T.draw(s, f"{semis:+d}" if semis else "0", (cx, cy - 6 * u), kind="mono", size=int(26 * u), color=WHITE, anchor="center")
            T.draw(s, "TUNE", (cx, cy + 16 * u), size=int(12 * u), color=DIM, anchor="center")

    def _spectrum_bars(self, rect, color, alpha_k=0.55):
        s = self.screen
        lv = self.spec.level
        n = len(lv)
        bw = rect.w / n
        for i, v in enumerate(lv):
            if v < 0.03:
                continue
            h = int(v * rect.h)
            r = pygame.Rect(int(rect.x + i * bw + 1), rect.bottom - h, max(1, int(bw - 2)), h)
            s.fill(scale_col(mix(color, PINK, i / n), alpha_k * (0.4 + 0.6 * v)), r, special_flags=pygame.BLEND_ADD)

    def _scale_panel(self):
        s, u, T, A = self.screen, self.u, self.text, self.arc
        rect = pygame.Rect(int(18 * u), int(102 * u), int(300 * u), int(360 * u))
        self.rects["scale"] = rect
        tonal = A.bank.tonal
        panel(s, rect, CYAN, title="SCALE PLAYGROUND" if tonal else "DRUM TUNING", text=T, u=u)
        sc = A.scale
        T.draw(s, sc.key_name, (rect.x + 14 * u, rect.y + 32 * u), size=int(19 * u), color=WHITE)
        rib = sc.ribbon()
        n = len(rib)
        x0, y0 = rect.x + 12 * u, rect.y + 70 * u
        tw = (rect.w - 24 * u) / n
        for i, (deg, midi, name) in enumerate(rib):
            r = pygame.Rect(int(x0 + i * tw + 1), int(y0), int(tw - 2), int(56 * u))
            cur = deg == sc.degree
            root = deg % sc.size == 0
            col = CYAN if cur else ((70, 60, 130) if root else (40, 34, 80))
            pygame.draw.rect(s, col, r, 0 if cur else 2, border_radius=int(5 * u))
            if cur:
                blit_glow(s, CYAN, r.center, int(tw * 1.4), 0.7)
            T.draw(s, name[:-1], (r.centerx, r.centery - 6 * u), size=int(15 * u),
                   color=(10, 10, 20) if cur else (WHITE if root else DIM), anchor="center")
            T.draw(s, name[-1], (r.centerx, r.centery + 12 * u), kind="mono", size=int(10 * u),
                   color=(10, 10, 20) if cur else DIM, anchor="center")
        # continuous stick position marker
        span = sc.size
        px = x0 + (sc.position + span + 0.5) * tw
        pygame.draw.line(s, PINK, (px, y0 - 8 * u), (px, y0 + 62 * u), max(2, int(2 * u)))
        blit_glow(s, PINK, (int(px), int(y0 - 8 * u)), int(12 * u), 0.8)
        # octave selector
        oy = rect.y + 146 * u
        T.draw(s, "OCTAVE  (left stick up / down)", (rect.x + 14 * u, oy), size=int(13 * u), color=DIM)
        for k, o in enumerate((1, 0, -1)):
            r = pygame.Rect(int(rect.x + 14 * u + k * 92 * u), int(oy + 20 * u), int(84 * u), int(28 * u))
            on = sc.octave == o
            pygame.draw.rect(s, PURPLE if on else (34, 28, 70), r, 0 if on else 2, border_radius=int(6 * u))
            T.draw(s, {1: "+1 UP", 0: "MID", -1: "-1 DOWN"}[o], r.center, size=int(14 * u), color=WHITE if on else DIM, anchor="center")
        # big note + mini stick
        big_y = rect.y + 228 * u
        if tonal:
            T.draw(s, note_name(sc.notes()[0]), (rect.x + 20 * u, big_y), kind="mono", size=int(50 * u), color=WHITE,
                   glow_col=CYAN, glow_k=0.35)
            hint = "Hold a button + move the stick" if any(p.kind == "synth" for p in A.bank.pads.values()) else ""
        else:
            semis = round(12 * math.log2(sc.drum_tune()))
            T.draw(s, f"{semis:+d} st", (rect.x + 20 * u, big_y), kind="mono", size=int(44 * u), color=WHITE)
            tight = max(0.0, -A.axes["LY"])
            T.draw(s, "DECAY " + ("TIGHT" if tight > 0.5 else "LONG"), (rect.x + 22 * u, big_y + 58 * u), size=int(16 * u),
                   color=PINK if tight > 0.5 else DIM)
            hint = "Stick left/right tunes the kit"
        sc_c = (rect.right - 60 * u, big_y + 34 * u)
        pygame.draw.circle(s, (40, 34, 80), (int(sc_c[0]), int(sc_c[1])), int(38 * u), 2)
        dot = (int(sc_c[0] + A.axes["LX"] * 30 * u), int(sc_c[1] + A.axes["LY"] * 30 * u))
        blit_glow(s, CYAN, dot, int(18 * u), 0.8)
        pygame.draw.circle(s, CYAN, dot, int(7 * u))
        if hint:
            T.draw(s, hint, (rect.x + 14 * u, rect.bottom - 26 * u), size=int(14 * u), color=DIM)

    def _xy_panel(self):
        s, u, T, A = self.screen, self.u, self.text, self.arc
        rect = pygame.Rect(int(self.W - 318 * u), int(102 * u), int(300 * u), int(360 * u))
        self.rects["xy"] = rect
        lab = A.fx_labels
        panel(s, rect, PINK, title="XY EFFECTS  (right stick)", text=T, u=u)
        pad = pygame.Rect(0, 0, int(176 * u), int(176 * u))
        pad.center = (rect.centerx, int(rect.y + 160 * u))
        pygame.draw.rect(s, (20, 14, 44), pad)
        for k in range(1, 4):
            pygame.draw.line(s, (40, 30, 80), (pad.x + k * pad.w / 4, pad.y), (pad.x + k * pad.w / 4, pad.bottom))
            pygame.draw.line(s, (40, 30, 80), (pad.x, pad.y + k * pad.h / 4), (pad.right, pad.y + k * pad.h / 4))
        sh = A.fx_show or {"x": 0, "up": 0, "down": 0}
        # edge glows show which effect is active and how much
        for val, p0, p1, col in ((max(0, -sh["x"]), pad.topleft, pad.bottomleft, CYAN), (max(0, sh["x"]), pad.topright, pad.bottomright, PINK),
                                 (sh["up"], pad.topleft, pad.topright, YELLOW), (sh["down"], pad.bottomleft, pad.bottomright, GREEN)):
            if val > 0.02:
                pygame.draw.line(s, col, p0, p1, max(2, int(6 * u * val)))
                blit_glow(s, col, ((p0[0] + p1[0]) // 2, (p0[1] + p1[1]) // 2), int(60 * u), val)
        pygame.draw.rect(s, scale_col(PINK, 0.7), pad, 2)
        m = (int(pad.centerx + A.axes["RX"] * pad.w / 2), int(pad.centery + A.axes["RY"] * pad.h / 2))
        self.trail.append(m)
        for i, p in enumerate(self.trail):
            pygame.draw.circle(s, scale_col(PINK, i / len(self.trail) * 0.6), p, max(1, int(4 * u * i / len(self.trail))))
        blit_glow(s, PINK, m, int(26 * u), 0.9)
        pygame.draw.circle(s, WHITE, m, int(7 * u))
        T.draw(s, lab[2], (pad.centerx, pad.y - 4 * u), size=int(14 * u), color=YELLOW, anchor="midbottom")
        T.draw(s, lab[3], (pad.centerx, pad.bottom + 4 * u), size=int(14 * u), color=GREEN, anchor="midtop")
        T.draw(s, lab[0], (pad.x - 4 * u, pad.centery), size=int(12 * u), color=CYAN, anchor="midright")
        T.draw(s, lab[1], (pad.right + 4 * u, pad.centery), size=int(12 * u), color=PINK, anchor="midleft")
        T.draw(s, f"MAP: {A.fx_map.upper()}", (rect.x + 14 * u, rect.bottom - 26 * u), size=int(13 * u), color=DIM)

    def _groove_panel(self, rect):
        s, u, T, A = self.screen, self.u, self.text, self.arc
        seq = self.engine.seq
        self.rects["groove"] = rect
        panel(s, rect, YELLOW, u=u, glow_k=self.beat if seq.running else 0)
        T.draw(s, "GROOVE", (rect.x + 12 * u, rect.y + 7 * u), size=int(15 * u), color=YELLOW)
        T.draw(s, A.groove_name, (rect.x + 70 * u, rect.y + 7 * u), size=int(15 * u), color=WHITE)
        st = "PLAYING" if seq.is_on else "STOPPED - press OPTIONS"
        T.draw(s, st, (rect.right - 12 * u, rect.y + 7 * u), size=int(13 * u), color=GREEN if seq.is_on else DIM, anchor="topright")
        p = seq.pattern
        cur = seq.step if seq.running else -1
        bar = (cur // 16) if cur >= 0 else 0
        x0 = rect.x + 54 * u
        cw = (rect.w - 66 * u) / 16
        ch = (rect.h - 40 * u) / 5
        for ri, role in enumerate(ROLES):
            y = rect.y + 32 * u + ri * ch
            T.draw(s, ROLE_NAMES[role], (rect.x + 12 * u, y + ch / 2), size=int(11 * u), color=DIM, anchor="midleft")
            vel = p.vel.get(role, [])
            col = ROLE_COLORS[role]
            for k in range(16):
                i = bar * 16 + k
                v = vel[i] if i < len(vel) else 0
                r = pygame.Rect(int(x0 + k * cw + 1), int(y + 1), int(cw - 2), int(ch - 2))
                is_cur = i == cur
                if v > 0:
                    pygame.draw.rect(s, scale_col(col, 0.35 + 0.65 * v) if not is_cur else WHITE, r, border_radius=2)
                else:
                    pygame.draw.rect(s, (60, 50, 110) if is_cur else ((28, 22, 56) if k % 4 else (40, 32, 76)), r, border_radius=2)
        if cur >= 0:
            k = cur % 16
            blit_glow(s, YELLOW, (int(x0 + (k + 0.5) * cw), int(rect.centery + 10 * u)), int(40 * u), 0.35)

    def _fx_panel(self, rect):
        s, u, T, A = self.screen, self.u, self.text, self.arc
        self.rects["fx"] = rect
        panel(s, rect, PINK, u=u)
        lab = A.fx_labels
        for i, (name, val, col) in enumerate(((f"L2 {lab[4]}", A.axes["L2"], CYAN), (f"R2 {lab[5]}", A.axes["R2"], PINK))):
            y = rect.y + 12 * u + i * 38 * u
            T.draw(s, name, (rect.x + 12 * u, y), size=int(14 * u), color=col)
            bar = pygame.Rect(int(rect.x + 12 * u), int(y + 18 * u), int(rect.w - 24 * u), int(10 * u))
            pygame.draw.rect(s, (30, 24, 60), bar, border_radius=4)
            if val > 0:
                f = bar.copy()
                f.w = int(bar.w * val)
                pygame.draw.rect(s, col, f, border_radius=4)
                blit_glow(s, col, (f.right, f.centery), int(20 * u), val)
        # scope line
        sc = self.engine.scope[-512::4]
        y0 = rect.y + rect.h - 30 * u
        pts = [(rect.x + 12 * u + i * (rect.w - 24 * u) / len(sc), y0 + float(v) * 60 * u) for i, v in enumerate(sc)]
        if len(pts) > 1:
            pygame.draw.lines(s, A.bank.color, False, pts, max(1, int(2 * u)))
        pk = self.engine.stats.peak
        T.draw(s, "OUT", (rect.right - 12 * u, rect.y + 88 * u), size=int(11 * u), color=DIM, anchor="topright")
        lv = pygame.Rect(int(rect.right - 46 * u), int(rect.y + 90 * u), int(8 * u), int(rect.h - 100 * u))
        pygame.draw.rect(s, (30, 24, 60), lv)
        h = int(lv.h * min(1, pk))
        pygame.draw.rect(s, GREEN if pk < 0.85 else YELLOW, (lv.x, lv.bottom - h, lv.w, h))

    def draw_hud(self, dt):
        s, u = self.screen, self.u
        stage = pygame.Rect(int(340 * u), int(380 * u), self.W - int(680 * u), int(92 * u))
        self._spectrum_bars(stage, self.arc.bank.color, 0.16)
        self._top_bar()
        self._scale_panel()
        self._xy_panel()
        self._pads()
        bottom_y = int(486 * u)
        cw = int(390 * u)
        crect = pygame.Rect(self.W // 2 - cw // 2, bottom_y + int(44 * u), cw, int(176 * u))
        self.crect = crect
        self.vpad.draw(s, crect, self.inp.state.held | set(self.arc.held_tonal), self.arc.axes, self.arc.bank.color,
                       self.text, u, self.pad_flash)
        side_w = (self.W - cw) // 2 - int(40 * u)
        self._groove_panel(pygame.Rect(int(18 * u), bottom_y, side_w, int(H_BOTTOM * u)))
        self._fx_panel(pygame.Rect(self.W - int(18 * u) - side_w, bottom_y, side_w, int(H_BOTTOM * u)))
        if self.arc.toast and time.perf_counter() - self.arc.toast_t < 3.0:
            self.text.draw(s, self.arc.toast[:70], (self.W // 2, bottom_y - 4 * u), size=int(14 * u), color=WHITE, anchor="midtop")

    # ------------------------------------------------ Performance Visualizer
    def draw_viz(self, dt):
        s, u, T, A = self.screen, self.u, self.text, self.arc
        cx, cy = self.W // 2, int(self.H * 0.47)
        jx = int(np.random.uniform(-1, 1) * self.shake)
        jy = int(np.random.uniform(-1, 1) * self.shake)
        cx, cy = cx + jx, cy + jy
        base_r = (150 + 40 * self.spec.bass + 18 * self.beat) * u
        col = A.bank.color
        blit_glow(s, col, (cx, cy), int(base_r * 2.3), 0.25 + 0.5 * self.spec.bass)
        lv = self.spec.level
        n = len(lv)
        for i in range(n * 2):
            v = lv[i % n] if i < n else lv[n - 1 - (i % n)]
            a = i / (n * 2) * 2 * math.pi - math.pi / 2
            r1 = base_r
            r2 = base_r + (10 + v * 150) * u
            c = mix(col, PINK, v)
            pygame.draw.line(s, c, (cx + math.cos(a) * r1, cy + math.sin(a) * r1),
                             (cx + math.cos(a) * r2, cy + math.sin(a) * r2), max(2, int(5 * u)))
        pygame.draw.circle(s, scale_col(col, 0.8), (cx, cy), int(base_r), max(2, int(3 * u)))
        if self.big_symbol and time.perf_counter() - self.big_symbol[1] < 0.6:
            b, t0 = self.big_symbol
            k = 1 - (time.perf_counter() - t0) / 0.6
            draw_symbol(s, b, (cx, cy), base_r * (0.55 + 0.2 * (1 - k)), scale_col(PAD_COLORS[b], 0.4 + 0.6 * k), int(10 * u))
            blit_glow(s, PAD_COLORS[b], (cx, cy), int(base_r * 1.2), k)
        else:
            T.draw(s, f"{A.bpm}", (cx, cy), kind="mono", size=int(64 * u), color=WHITE, anchor="center")
        self.pad_pos = {}
        for i, b in enumerate((cm.SQUARE, cm.CROSS, cm.CIRCLE, cm.TRIANGLE)):
            x = cx - 1.5 * 110 * u + i * 110 * u
            y = self.H - 80 * u
            self.pad_pos[b] = (x, y)
            f = self.pad_flash[b]
            on = b in self.inp.state.held or b in A.held_tonal
            blit_glow(s, PAD_COLORS[b], (int(x), int(y)), int(70 * u), 0.2 + f + (0.4 if on else 0))
            draw_symbol(s, b, (x, y), 34 * u * (1 + 0.2 * self.pad_bump[b]), mix(PAD_COLORS[b], WHITE, f), max(3, int(5 * u)))
        T.draw(s, "DUALBEAT ARCADE", (24 * u, 18 * u), size=int(28 * u), color=CYAN, glow_col=CYAN)
        T.draw(s, f"{A.bank.name}  //  {A.mode.name}", (24 * u, 52 * u), size=int(18 * u), color=col)
        T.draw(s, f"{A.scale.key_name}", (self.W - 24 * u, 22 * u), size=int(18 * u), color=WHITE, anchor="topright")
        if A.bank.tonal:
            T.draw(s, note_name(A.scale.notes()[0]), (self.W - 24 * u, 46 * u), kind="mono", size=int(30 * u), color=CYAN, anchor="topright")
        if A.game.enabled and A.game.combo >= 3:
            T.draw(s, f"COMBO x{A.game.combo}", (cx, 40 * u), size=int(36 * u), color=YELLOW, anchor="center", glow_col=YELLOW)
        if A.rec.active:
            on = int(self.t * 2) % 2 == 0
            pygame.draw.circle(s, RED if on else (120, 20, 30), (int(self.W - 40 * u), int(self.H - 40 * u)), int(12 * u))

    # ------------------------------------------------ calibration
    def draw_calibration(self):
        s, u, T = self.screen, self.u, self.text
        A = self.arc
        rect = pygame.Rect(int(30 * u), int(20 * u), self.W - int(60 * u), self.H - int(40 * u))
        panel(s, rect, YELLOW, alpha_fill=(10, 8, 24, 235), u=u)
        T.draw(s, "CONTROLLER TEST & CALIBRATION", (rect.x + 20 * u, rect.y + 14 * u), size=int(30 * u), color=YELLOW)
        T.draw(s, "D-pad UP/DOWN: stick dead zone   LEFT/RIGHT: trigger dead zone   L3+R3 or TAB: exit   (pads still play)",
               (rect.x + 20 * u, rect.y + 52 * u), size=int(15 * u), color=DIM)
        pads = self.inp.pads
        y = rect.y + 84 * u
        if pads.connected:
            p = pads.active
            info = [f"Device: {p.raw_name}", f"Detected: {p.model or 'generic gamepad'}   Backend: {p.backend}", f"GUID: {p.guid}"]
        else:
            info = ["No controller connected - plug in the DualSense (USB). Keyboard still works."]
        for line in info:
            T.draw(s, line, (rect.x + 20 * u, y), size=int(16 * u), color=WHITE)
            y += 22 * u
        held = self.inp.state.held
        names = [cm.CROSS, cm.CIRCLE, cm.SQUARE, cm.TRIANGLE, cm.L1, cm.R1, cm.L3, cm.R3, cm.UP, cm.DOWN, cm.LEFT, cm.RIGHT,
                 cm.OPTIONS, cm.CREATE, cm.PS, cm.TOUCHPAD, cm.MUTE]
        bx, by = rect.x + 20 * u, rect.y + 170 * u
        for i, n in enumerate(names):
            r = pygame.Rect(int(bx + (i % 6) * 118 * u), int(by + (i // 6) * 40 * u), int(110 * u), int(32 * u))
            on = n in held
            pygame.draw.rect(s, GREEN if on else (30, 26, 60), r, 0 if on else 2, border_radius=int(6 * u))
            T.draw(s, n, r.center, size=int(13 * u), color=(10, 10, 20) if on else DIM, anchor="center")
        raw = getattr(pads.active, "last_raw", None) if pads.connected else None
        proc = A.axes
        for k, (ax, ay, lab) in enumerate((("LX", "LY", "LEFT STICK"), ("RX", "RY", "RIGHT STICK"))):
            c = (int(rect.x + (130 + k * 260) * u), int(rect.y + 420 * u))
            R = int(95 * u)
            pygame.draw.circle(s, (40, 34, 80), c, R, 2)
            pygame.draw.circle(s, (90, 60, 40), c, max(2, int(R * config.STICK_DEADZONE)), 0)
            if raw:
                pygame.draw.circle(s, DIM, (int(c[0] + raw[ax] * R), int(c[1] + raw[ay] * R)), int(6 * u))
            pygame.draw.circle(s, CYAN, (int(c[0] + proc[ax] * R), int(c[1] + proc[ay] * R)), int(8 * u))
            T.draw(s, lab, (c[0], c[1] + R + 10 * u), size=int(15 * u), color=WHITE, anchor="midtop")
            rv = f"raw {raw[ax]:+.2f} {raw[ay]:+.2f}" if raw else "raw -"
            T.draw(s, f"{rv}   out {proc[ax]:+.2f} {proc[ay]:+.2f}", (c[0], c[1] + R + 32 * u), kind="mono", size=int(12 * u),
                   color=DIM, anchor="midtop")
        tx = rect.x + 640 * u
        for i, t in enumerate(("L2", "R2")):
            r = pygame.Rect(int(tx + i * 90 * u), int(rect.y + 330 * u), int(40 * u), int(190 * u))
            pygame.draw.rect(s, (30, 24, 60), r)
            v = proc[t]
            pygame.draw.rect(s, PINK, (r.x, r.bottom - int(r.h * v), r.w, int(r.h * v)))
            dz = int(r.h * config.TRIGGER_DEADZONE)
            pygame.draw.rect(s, (90, 60, 40), (r.x, r.bottom - dz, r.w, dz))
            T.draw(s, f"{t} {v:.2f}", (r.centerx, r.bottom + 8 * u), size=int(14 * u), color=WHITE, anchor="midtop")
        sx = rect.x + 860 * u
        snap = self.engine.snapshot()
        lines = [f"Stick dead zone   {config.STICK_DEADZONE:.2f}", f"Trigger dead zone {config.TRIGGER_DEADZONE:.2f}", "",
                 f"Audio out: {self.engine.device_name[:28]}", f"Block {snap['block']} = {snap['block_ms']:.1f} ms",
                 f"Engine latency ~{snap['est_engine_ms']:.1f} ms + OS", f"Audio CPU {snap['cb_load'] * 100:.0f}%  late {snap['late']}",
                 f"Voices {snap['voices']}  errors {snap['errors']}"]
        for i, line in enumerate(lines):
            T.draw(s, line, (sx, rect.y + 330 * u + i * 22 * u), kind="mono", size=int(13 * u), color=WHITE)

    # ------------------------------------------------ overlays
    def _draw_glitch(self):
        s, u = self.screen, self.u
        for _ in range(5):
            y = np.random.randint(0, self.H)
            h = int(np.random.randint(3, 14) * u)
            dx = int(np.random.randint(-30, 30) * u)
            band = s.subsurface(pygame.Rect(0, max(0, min(self.H - h, y)), self.W, h)).copy()
            s.blit(band, (dx, y))

    def _draw_overlays(self, dt):
        s, u, T = self.screen, self.u, self.text
        now = time.perf_counter()
        # banners (bank / mode / info)
        for kind, title, sub, col, t0 in self.banners:
            age = now - t0
            if kind in ("bank", "mode"):
                k = min(1.0, age / 0.18)
                fade = 1.0 if age < 1.1 else max(0.0, 1 - (age - 1.1) / 0.5)
                h = int((110 if kind == "bank" else 80) * u)
                y = int(self.stage_center[1] - h / 2)
                w = int(self.W * k)
                band = pygame.Surface((w, h), pygame.SRCALPHA)
                band.fill(scale_col(col, 0.35) + (int(200 * fade),))
                s.blit(band, (self.W - w if kind == "bank" else 0, y))
                pygame.draw.line(s, scale_col(col, fade), (0, y), (self.W, y), 2)
                pygame.draw.line(s, scale_col(col, fade), (0, y + h), (self.W, y + h), 2)
                if k >= 1:
                    T.draw(s, title, (self.W // 2, y + h * 0.42), size=int((54 if kind == "bank" else 38) * u),
                           color=scale_col(WHITE, fade), anchor="center", glow_col=col, glow_k=fade)
                    if sub:
                        T.draw(s, sub, (self.W // 2, y + h * 0.82), size=int(17 * u), color=scale_col(WHITE, fade * 0.8), anchor="center")
            else:
                fade = 1.0 if age < 0.9 else max(0.0, 1 - (age - 0.9) / 0.4)
                T.draw(s, title, (self.W // 2, int(96 * u)), size=int(21 * u), color=scale_col(col, fade), anchor="midtop",
                       glow_col=col, glow_k=0.5 * fade)
        # achievements
        if self.ach_cur is None and self.achs:
            self.ach_cur = (*self.achs.popleft(), now)
            self.parts.burst(self.W // 2, self.stage_center[1], YELLOW, 50, 600 * u, life=1.2, size=6)
        if self.ach_cur:
            title, sub, t0 = self.ach_cur
            age = now - t0
            if age > 2.8:
                self.ach_cur = None
            else:
                k = min(1.0, age / 0.2)
                fade = 1.0 if age < 2.3 else 1 - (age - 2.3) / 0.5
                y = int(self.stage_center[1] - 40 * u)
                box = pygame.Rect(0, 0, int(min(self.W - 40 * u, 720 * u)), int(120 * u))
                box.center = (self.W // 2, y + 30 * u)
                panel(s, box, YELLOW, alpha_fill=(10, 6, 20, 225), u=u, glow_k=fade)
                T.draw(s, "ACHIEVEMENT UNLOCKED", (self.W // 2, y), size=int(16 * u), color=scale_col(YELLOW, fade), anchor="center")
                T.draw(s, title, (self.W // 2, y + 32 * u), size=int(40 * u * (0.6 + 0.4 * k)), color=scale_col(WHITE, fade),
                       anchor="center", glow_col=YELLOW, glow_k=fade)
                T.draw(s, sub, (self.W // 2, y + 64 * u), size=int(16 * u), color=scale_col(DIM, fade), anchor="center")
        # disconnected warning
        if not self.inp.pads.connected and self.inp.pads.status_msg.startswith("CONTROLLER DISCONNECTED"):
            k = 0.6 + 0.4 * math.sin(self.t * 6)
            r = pygame.Rect(0, int(96 * u), self.W, int(30 * u))
            s.fill(scale_col((90, 60, 0), k), r)
            T.draw(s, "CONTROLLER DISCONNECTED - reconnect it (keyboard still works)", r.center, size=int(18 * u),
                   color=YELLOW, anchor="center")
        tut = self.tutorial
        if tut is not None and (tut.prompt or tut.active):
            self.onboarding = False
            if tut.prompt:
                self._prompt()
            elif tut.active and not self.calibrating:
                self._tutorial(tut)
        if self.onboarding and not self.calibrating:
            if now - self.onboard_t > 12:
                self.onboarding = False
            else:
                self._onboarding()
        if self.help:
            self._help()
        if not self.engine.ok:
            T.draw(s, f"AUDIO FAILED: {self.engine.error[:80]}", (self.W // 2, self.H - 8 * u), size=int(15 * u), color=RED,
                   anchor="midbottom")

    # ------------------------------------------------ launch prompt + tutorial
    def _wrap(self, text, size, width, kind="label"):
        f = self.text.font(kind, size)
        lines, cur = [], ""
        for word in text.split():
            trial = (cur + " " + word).strip()
            if f.size(trial)[0] <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        return lines

    def _prompt(self):
        s, u, T = self.screen, self.u, self.text
        dim = pygame.Surface((self.W, self.H), pygame.SRCALPHA)
        dim.fill((4, 2, 12, 170))
        s.blit(dim, (0, 0))
        rect = pygame.Rect(0, 0, int(680 * u), int(330 * u))
        rect.center = (self.W // 2, self.H // 2)
        k = 0.5 + 0.5 * math.sin(self.t * 3)
        panel(s, rect, CYAN, alpha_fill=(8, 6, 22, 245), u=u, glow_k=k)
        T.draw(s, "WELCOME TO DUALBEAT ARCADE", (rect.centerx, rect.y + 26 * u), size=int(34 * u), color=CYAN,
               anchor="midtop", glow_col=CYAN, glow_k=0.6)
        T.draw(s, "Want a quick tutorial of every control?", (rect.centerx, rect.y + 82 * u), size=int(24 * u),
               color=WHITE, anchor="midtop")
        for i, (b, word, key, col) in enumerate(((cm.CROSS, "YES", "A", GREEN), (cm.CIRCLE, "NO", "S", PINK))):
            bx = rect.centerx + (-1 if i == 0 else 1) * 150 * u
            br = pygame.Rect(0, 0, int(230 * u), int(96 * u))
            br.center = (int(bx), int(rect.y + 190 * u))
            pygame.draw.rect(s, (20, 16, 44), br, border_radius=int(14 * u))
            pygame.draw.rect(s, col, br, max(2, int(3 * u)), border_radius=int(14 * u))
            blit_glow(s, col, br.center, int(130 * u), 0.25 + 0.25 * k)
            draw_symbol(s, b, (br.x + 52 * u, br.centery), 26 * u, PAD_COLORS[b], max(3, int(5 * u)))
            T.draw(s, word, (br.x + 100 * u, br.centery - 14 * u), size=int(34 * u), color=WHITE, anchor="midleft")
            T.draw(s, f"keyboard: {key}", (br.x + 102 * u, br.centery + 22 * u), size=int(14 * u), color=DIM, anchor="midleft")
        T.draw(s, "16 short lessons - you play along, it checks each one off. Skip or leave any time.",
               (rect.centerx, rect.bottom - 40 * u), size=int(15 * u), color=DIM, anchor="midtop")

    def _tutorial(self, tut):
        s, u, T = self.screen, self.u, self.text
        les = tut.lesson
        pulse = 0.5 + 0.5 * math.sin(self.t * 6)
        # highlights: controls on the virtual DualSense + the HUD area being taught
        if self.view == "hud" and self.crect is not None:
            for name in les.highlight:
                x, y, r = self.vpad.anchor(name, self.crect)
                blit_glow(s, YELLOW, (int(x), int(y)), int(r * 2.4), 0.5 + 0.6 * pulse)
                pygame.draw.circle(s, YELLOW, (int(x), int(y)), int(r * (1.25 + 0.25 * pulse)), max(2, int(3 * u)))
            pr = self.rects.get(les.panel) if les.panel else None
            if pr is not None:
                pygame.draw.rect(s, scale_col(YELLOW, 0.6 + 0.4 * pulse), pr.inflate(int(8 * u), int(8 * u)),
                                 max(2, int(4 * u)), border_radius=int(16 * u))
        # the lesson card sits over the side panel that is not being taught
        if les.panel == "scale":          # never cover the panel being taught
            rect = pygame.Rect(int(self.W - 318 * u), int(102 * u), int(300 * u), int(360 * u))
        else:
            rect = pygame.Rect(int(18 * u), int(102 * u), int(300 * u), int(360 * u))
        panel(s, rect, YELLOW, alpha_fill=(10, 8, 26, 248), u=u, glow_k=0.6)
        x0, w = rect.x + 16 * u, rect.w - 32 * u
        T.draw(s, f"TUTORIAL  {tut.i + 1} / {len(tut.lessons)}", (x0, rect.y + 10 * u), size=int(14 * u), color=YELLOW)
        bar = pygame.Rect(int(x0 + 130 * u), int(rect.y + 16 * u), int(w - 130 * u), int(5 * u))
        pygame.draw.rect(s, (40, 34, 70), bar)
        pygame.draw.rect(s, YELLOW, (bar.x, bar.y, int(bar.w * tut.i / len(tut.lessons)), bar.h))
        y = rect.y + 32 * u
        for line in self._wrap(les.title, int(26 * u), w):
            T.draw(s, line, (x0, y), size=int(26 * u), color=WHITE, glow_col=YELLOW, glow_k=0.3)
            y += 28 * u
        y += 4 * u
        for line in self._wrap(les.text, int(16 * u), w):
            T.draw(s, line, (x0, y), size=int(16 * u), color=(215, 215, 240))
            y += 19 * u
        y += 6 * u
        T.draw(s, f"KEYBOARD: {les.keys}", (x0, y), size=int(14 * u), color=CYAN)
        y += 24 * u
        for g in les.goals:
            box = pygame.Rect(int(x0), int(y), int(18 * u), int(18 * u))
            if g.done:
                pygame.draw.rect(s, GREEN, box, border_radius=int(4 * u))
                pygame.draw.lines(s, (10, 30, 10), False, [(box.x + 4 * u, box.centery), (box.x + 8 * u, box.bottom - 4 * u),
                                                           (box.right - 3 * u, box.y + 4 * u)], max(2, int(3 * u)))
            else:
                pygame.draw.rect(s, DIM, box, max(1, int(2 * u)), border_radius=int(4 * u))
            tx = box.right + 10 * u
            if g.icon:
                draw_symbol(s, g.icon, (tx + 9 * u, box.centery), 9 * u, PAD_COLORS[g.icon], max(2, int(2 * u)))
                tx += 24 * u
            T.draw(s, g.label, (tx, box.centery), size=int(16 * u), color=GREEN if g.done else WHITE, anchor="midleft")
            y += 26 * u
        T.draw(s, "L3+R3 / Tab: skip lesson", (x0, rect.bottom - 42 * u), size=int(13 * u), color=DIM)
        T.draw(s, "hold L1+R1 / Esc: leave tutorial", (x0, rect.bottom - 24 * u), size=int(13 * u), color=DIM)
        if tut.exit_progress > 0:
            pygame.draw.rect(s, RED, (rect.x, rect.bottom - 6 * u, int(rect.w * tut.exit_progress), int(5 * u)))
        if tut.nice_t is not None:
            k = min(1.0, (time.perf_counter() - tut.nice_t) / 0.15)
            T.draw(s, "NICE!", (rect.centerx, int(min(y + 34 * u, rect.bottom - 80 * u))), size=int(56 * u * (0.6 + 0.4 * k)),
                   color=GREEN, anchor="center", glow_col=GREEN, glow_k=1.0)

    def _onboarding(self):
        s, u, T = self.screen, self.u, self.text
        rect = pygame.Rect(0, 0, int(640 * u), int(380 * u))
        rect.center = (self.W // 2, int(self.H * 0.46))
        panel(s, rect, CYAN, alpha_fill=(8, 6, 22, 238), u=u, glow_k=0.5)
        T.draw(s, "JUST PRESS BUTTONS AND MOVE THE STICKS", (rect.centerx, rect.y + 22 * u), size=int(26 * u), color=CYAN,
               anchor="midtop", glow_col=CYAN)
        bank = self.arc.bank
        rows = [(b, f"{bank.pads[b].label}") for b in (cm.CROSS, cm.CIRCLE, cm.SQUARE, cm.TRIANGLE)]
        y = rect.y + 72 * u
        for i, (b, lab) in enumerate(rows):
            x = rect.x + 40 * u + (i % 2) * 300 * u
            yy = y + (i // 2) * 44 * u
            draw_symbol(s, b, (x + 14 * u, yy + 14 * u), 14 * u, PAD_COLORS[b], max(2, int(3 * u)))
            T.draw(s, "= " + lab, (x + 40 * u, yy + 2 * u), size=int(22 * u), color=WHITE)
        lines = [("LEFT STICK", "CHANGE NOTES"), ("RIGHT STICK", "MESS WITH THE SOUND"), ("L1 / R1", "SWITCH SOUND BANKS"),
                 ("OPTIONS", "START THE BEAT    R3 = RANDOM GROOVE"), ("D-PAD", "BPM + MODES        H = ALL CONTROLS")]
        y += 100 * u
        for a, b in lines:
            T.draw(s, a, (rect.x + 40 * u, y), size=int(19 * u), color=YELLOW)
            T.draw(s, "= " + b, (rect.x + 190 * u, y), size=int(19 * u), color=WHITE)
            y += 30 * u
        T.draw(s, "(hit any pad to start  -  O toggles this screen)", (rect.centerx, rect.bottom - 26 * u), size=int(14 * u),
               color=DIM, anchor="midtop")

    def _help(self):
        s, u, T = self.screen, self.u, self.text
        rect = pygame.Rect(int(60 * u), int(50 * u), self.W - int(120 * u), self.H - int(100 * u))
        panel(s, rect, PURPLE, alpha_fill=(8, 6, 22, 245), u=u)
        T.draw(s, "ALL CONTROLS", (rect.x + 24 * u, rect.y + 16 * u), size=int(30 * u), color=PURPLE)
        T.draw(s, "H to close", (rect.right - 24 * u, rect.y + 24 * u), size=int(16 * u), color=DIM, anchor="topright")
        y = rect.y + 66 * u
        T.draw(s, "DUALSENSE", (rect.x + 24 * u, y), size=int(15 * u), color=DIM)
        T.draw(s, "KEYBOARD", (rect.x + 360 * u, y), size=int(15 * u), color=DIM)
        T.draw(s, "DOES", (rect.x + 560 * u, y), size=int(15 * u), color=DIM)
        y += 24 * u
        for pad, key, does in cm.CONTROLS:
            T.draw(s, pad, (rect.x + 24 * u, y), size=int(16 * u), color=CYAN)
            T.draw(s, key, (rect.x + 360 * u, y), size=int(16 * u), color=YELLOW)
            T.draw(s, does, (rect.x + 560 * u, y), size=int(16 * u), color=WHITE)
            y += 25 * u


H_BOTTOM = 222
