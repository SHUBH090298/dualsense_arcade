"""Audio-reactive visual effects: background grid, particles, shockwaves, flashes, spectrum.

Software rendering only (no GPU). Costs are kept low by pre-rendering glow
sprites once, updating particles with NumPy and using additive blits.
"""
from __future__ import annotations

import math

import numpy as np
import pygame

from . import config

BG_TOP = (8, 5, 22)
BG_HORIZON = (30, 10, 52)
BG_BOTTOM = (4, 3, 12)

_glow_cache: dict = {}
_big_keys: list = []


def _make_glow(color, radius: int, power: float) -> pygame.Surface:
    d = 2 * radius
    yy, xx = np.mgrid[0:d, 0:d]
    r = np.sqrt((xx - radius + 0.5) ** 2 + (yy - radius + 0.5) ** 2) / radius
    a = np.clip(1.0 - r, 0, 1) ** power
    arr = (a[..., None] * np.array(color, float)[None, None, :]).astype(np.uint8)
    return pygame.surfarray.make_surface(arr.transpose(1, 0, 2))


def glow(color, radius: int, power: float = 2.2) -> pygame.Surface:
    """Radial neon glow sprite (black background, meant for BLEND_ADD).
    Big glows are upscaled from a 64 px master: ~1 ms instead of ~30 ms to build."""
    radius = max(2, int(radius))
    key = (tuple(color), radius, power)
    s = _glow_cache.get(key)
    if s is None:
        if radius > 64:
            base = glow(color, 64, power)
            s = pygame.transform.smoothscale(base, (2 * radius, 2 * radius))
            _big_keys.append(key)
            if len(_big_keys) > 40:          # big sprites are 1-2 MB each: keep only the recent ones
                _glow_cache.pop(_big_keys.pop(0), None)
        else:
            s = _make_glow(color, radius, power)
        _glow_cache[key] = s
        if len(_glow_cache) > 1500:
            _glow_cache.pop(next(iter(_glow_cache)))
    return s


def blit_glow(surf, color, center, radius, intensity: float = 1.0) -> None:
    """Additive glow. Radius and brightness are quantised so sprites come from the cache
    (generating a sprite costs ~1 ms; blitting a cached one ~20 us)."""
    if intensity <= 0.03 or radius < 2:
        return
    r = int(radius)
    r = r if r < 16 else (r // 4) * 4 if r < 80 else (r // 24) * 24
    level = min(10, max(1, int(round(min(intensity, 1.5) * 8))))
    c = tuple(int(min(255, v * level / 8)) for v in color)
    g = glow(c, r)
    surf.blit(g, (int(center[0]) - r, int(center[1]) - r), special_flags=pygame.BLEND_ADD)


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1, c2, t):
    return tuple(int(lerp(a, b, t)) for a, b in zip(c1, c2))


def scale_col(c, k):
    return tuple(max(0, min(255, int(v * k))) for v in c)


# ---------------------------------------------------------------- background
class Background:
    def __init__(self):
        self.size = (0, 0)
        self.grad = None
        self.scroll = 0.0
        self.stars = None

    def _build(self, w, h):
        self.size = (w, h)
        hz = int(h * 0.62)
        arr = np.zeros((h, 3))
        for i in range(h):
            if i < hz:
                t = i / hz
                arr[i] = np.array(BG_TOP) * (1 - t) + np.array(BG_HORIZON) * t
            else:
                t = (i - hz) / max(1, h - hz)
                arr[i] = np.array(BG_HORIZON) * (1 - t) ** 1.5 + np.array(BG_BOTTOM) * (1 - (1 - t) ** 1.5)
        img = np.repeat(arr[None, :, :], w, axis=0).astype(np.uint8)
        self.grad = pygame.surfarray.make_surface(img)
        rng = np.random.default_rng(3)
        self.stars = [(int(x), int(y), rng.random()) for x, y in zip(rng.uniform(0, w, 70), rng.uniform(0, hz * 0.9, 70))]

    def draw(self, surf, color, beat_pulse: float, bpm: float, dt: float, t: float, energy: float) -> None:
        w, h = surf.get_size()
        if (w, h) != self.size:
            self._build(w, h)
        surf.blit(self.grad, (0, 0))
        for x, y, ph in self.stars:
            b = 0.35 + 0.35 * math.sin(t * 1.3 + ph * 20)
            surf.fill(scale_col((180, 170, 255), b), (x, y, 2, 2))
        hz = int(h * 0.62)
        cx = w // 2
        bright = 0.28 + 0.5 * beat_pulse + 0.25 * energy
        col = scale_col(color, bright)
        dim = scale_col(color, bright * 0.55)
        # horizon glow
        blit_glow(surf, color, (cx, hz), int(w * 0.32), 0.10 + 0.12 * beat_pulse)
        pygame.draw.line(surf, col, (0, hz), (w, hz), 2)
        # vertical lines converging on the vanishing point
        n = 14
        for i in range(-n, n + 1):
            xb = cx + i * w / n * 0.9
            pygame.draw.line(surf, dim, (cx + i * w / n * 0.06, hz), (xb, h), 1)
        # horizontal lines scrolling towards the viewer (one line per beat)
        self.scroll = (self.scroll + dt * bpm / 60.0) % 1.0
        for k in range(9):
            z = (k + 1 - self.scroll) / 9.0          # 0 = horizon .. 1 = bottom
            y = hz + (h - hz) * z ** 2.2
            pygame.draw.line(surf, col if k > 5 else dim, (0, int(y)), (w, int(y)), 1)


# ---------------------------------------------------------------- particles
class Particles:
    MAX = 420

    def __init__(self):
        n = self.MAX
        self.x = np.zeros(n)
        self.y = np.zeros(n)
        self.vx = np.zeros(n)
        self.vy = np.zeros(n)
        self.life = np.zeros(n)
        self.max_life = np.ones(n)
        self.size = np.ones(n)
        self.color: list = [(255, 255, 255)] * n
        self.next = 0

    def burst(self, x, y, color, count=24, speed=380.0, spread=math.pi * 2, angle=0.0, life=0.8, size=6.0, gravity=True):
        for _ in range(count):
            i = self.next
            self.next = (self.next + 1) % self.MAX
            a = angle + (np.random.random() - 0.5) * spread
            sp = speed * (0.35 + 0.65 * np.random.random())
            self.x[i], self.y[i] = x, y
            self.vx[i], self.vy[i] = math.cos(a) * sp, math.sin(a) * sp
            self.life[i] = self.max_life[i] = life * (0.6 + 0.6 * np.random.random())
            self.size[i] = size * (0.6 + 0.8 * np.random.random())
            self.color[i] = color
        self.gravity = gravity

    def update(self, dt: float, gravity: float = 420.0) -> None:
        alive = self.life > 0
        if not alive.any():
            return
        self.vy[alive] += gravity * dt
        drag = math.exp(-2.2 * dt)
        self.vx[alive] *= drag
        self.vy[alive] *= drag
        self.x[alive] += self.vx[alive] * dt
        self.y[alive] += self.vy[alive] * dt
        self.life[alive] -= dt

    def draw(self, surf, u: float) -> int:
        idx = np.nonzero(self.life > 0)[0]
        for i in idx:
            k = self.life[i] / self.max_life[i]
            r = max(2, int(self.size[i] * u * (0.4 + 0.6 * k)))
            blit_glow(surf, self.color[i], (int(self.x[i]), int(self.y[i])), r, 0.4 + 0.8 * k)
        return len(idx)


# ---------------------------------------------------------------- rings + flash
class Rings:
    def __init__(self):
        self.items: list = []

    def add(self, x, y, color, r0=20.0, speed=900.0, life=0.55, width=4):
        self.items.append([x, y, r0, speed, life, life, color, width])
        if len(self.items) > 24:
            self.items.pop(0)

    def update_draw(self, surf, dt: float, u: float) -> None:
        keep = []
        for it in self.items:
            x, y, r, sp, life, ml, col, w = it
            life -= dt
            if life <= 0:
                continue
            r += sp * dt * u
            k = life / ml
            pygame.draw.circle(surf, scale_col(col, k), (int(x), int(y)), int(r), max(1, int(w * u * k + 1)))
            it[2], it[4] = r, life
            keep.append(it)
        self.items = keep


class Flash:
    def __init__(self):
        self.v = 0.0
        self.color = (255, 255, 255)

    def hit(self, color, amount=0.35):
        self.color = color
        self.v = max(self.v, amount)

    def draw(self, surf, dt: float) -> None:
        if self.v > 0.01:
            surf.fill(scale_col(self.color, self.v * 0.35), special_flags=pygame.BLEND_ADD)
            self.v *= math.exp(-9 * dt)


# ---------------------------------------------------------------- spectrum
class Spectrum:
    def __init__(self, bands: int = 40):
        self.bands = bands
        n = 2048
        self.window = np.hanning(n).astype(np.float32)
        f = np.fft.rfftfreq(n, 1 / config.SAMPLE_RATE)
        edges = np.geomspace(40, 15000, bands + 1)
        self.bins = [np.nonzero((f >= lo) & (f < hi))[0] for lo, hi in zip(edges[:-1], edges[1:])]
        self.bins = [b if len(b) else np.array([int(np.searchsorted(f, lo))]) for b, lo in zip(self.bins, edges[:-1])]
        self.level = np.zeros(bands)
        self.energy = 0.0
        self.bass = 0.0

    def update(self, scope: np.ndarray, dt: float) -> np.ndarray:
        x = scope[-2048:]
        if len(x) < 2048:
            return self.level
        mag = np.abs(np.fft.rfft(x * self.window))
        vals = np.array([mag[b].mean() for b in self.bins])
        db = 20 * np.log10(vals + 1e-6)
        v = np.clip((db + 10) / 50.0, 0, 1)
        up = v > self.level
        self.level[up] = v[up]
        self.level[~up] = np.maximum(v[~up], self.level[~up] - dt * 1.6)
        self.energy = float(np.sqrt(np.mean(x[-1024:] ** 2)) * 3.0)
        self.bass = float(self.level[:6].mean())
        return self.level
