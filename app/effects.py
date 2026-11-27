"""Lightweight, vectorised DSP for the audio thread.

Everything here processes whole blocks with NumPy; nothing loops per sample in
Python. Two tricks make that possible:

* Biquad filters: within one block the coefficients are constant, so the filter
  is linear time-invariant. Its output is the convolution of the (FIR-part)
  input with the all-pole impulse response, plus a correction that injects the
  previous block's state. Exact, and ~30 us for a 256-frame stereo block.
* Delay / reverb / allpass lines are always longer than a block, so every read
  in a block refers to samples written in earlier blocks -> plain array slicing.

All effects are bounded: feedback < 1 with damping, drive is gain-compensated,
and the engine's limiter sits after them.
"""
from __future__ import annotations

import math

import numpy as np

from . import config

SR = config.SAMPLE_RATE
MAX_CHUNK = 256  # effect lines are all longer than this


# ---------------------------------------------------------------- biquad
def lp_coeffs(fc: float, q: float, sr: int = SR):
    """RBJ low-pass; returns (b0, b1, b2, a1, a2) normalised by a0."""
    fc = min(max(fc, 20.0), 0.45 * sr)
    w = 2 * math.pi * fc / sr
    alpha = math.sin(w) / (2 * q)
    c = math.cos(w)
    a0 = 1 + alpha
    b1 = (1 - c) / a0
    return b1 / 2, b1, b1 / 2, -2 * c / a0, (1 - alpha) / a0


def hp_coeffs(fc: float, q: float, sr: int = SR):
    fc = min(max(fc, 20.0), 0.45 * sr)
    w = 2 * math.pi * fc / sr
    alpha = math.sin(w) / (2 * q)
    c = math.cos(w)
    a0 = 1 + alpha
    b0 = (1 + c) / 2 / a0
    return b0, -2 * b0, b0, -2 * c / a0, (1 - alpha) / a0


def _allpole_ir(a1: float, a2: float, n: int) -> np.ndarray:
    """Impulse response of 1 / (1 + a1 z^-1 + a2 z^-2), truncated once it has decayed."""
    disc = a1 * a1 - 4 * a2
    if disc < 0:  # complex poles r*e^(+-j theta)
        r = math.sqrt(a2)
        theta = math.acos(max(-1.0, min(1.0, -a1 / (2 * r))))
        m = n if r >= 0.99999 else min(n, int(math.log(1e-6) / math.log(r)) + 3)
        k = np.arange(m)
        s = math.sin(theta)
        if abs(s) < 1e-9:
            return (k + 1) * r ** k
        return (r ** k) * np.sin((k + 1) * theta) / s
    sq = math.sqrt(disc)
    p1, p2 = (-a1 + sq) / 2, (-a1 - sq) / 2
    r = max(abs(p1), abs(p2))
    m = n if r >= 0.99999 else min(n, int(math.log(1e-6) / math.log(max(r, 1e-6))) + 3)
    k = np.arange(m)
    if abs(p1 - p2) < 1e-9:
        return (k + 1) * p1 ** k
    return (p1 ** (k + 1) - p2 ** (k + 1)) / (p1 - p2)


class Biquad:
    """Block-wise biquad for mono (n,) or multichannel (n, ch) signals."""

    def __init__(self, channels: int = 1):
        self.ch = channels
        self.reset()

    def reset(self):
        self.x1 = np.zeros(self.ch)
        self.x2 = np.zeros(self.ch)
        self.y1 = np.zeros(self.ch)
        self.y2 = np.zeros(self.ch)

    def process(self, x: np.ndarray, coeffs) -> np.ndarray:
        b0, b1, b2, a1, a2 = coeffs
        mono = x.ndim == 1
        X = x[:, None] if mono else x
        n = X.shape[0]
        if n == 0:
            return x
        xp = np.vstack((self.x2, self.x1, X))          # 2 samples of history + block
        u = b0 * xp[2:] + b1 * xp[1:-1] + b2 * xp[:-2]  # FIR part
        u[0] += -a1 * self.y1 - a2 * self.y2            # inject previous output state
        if n > 1:
            u[1] += -a2 * self.y1
        g = _allpole_ir(a1, a2, n)
        y = np.empty_like(u)
        for c in range(self.ch):
            y[:, c] = np.convolve(u[:, c], g)[:n]
        self.x2, self.x1 = xp[-2].copy(), xp[-1].copy()
        self.y2 = y[-2].copy() if n > 1 else self.y1.copy()   # n == 1: previous y1 shifts down
        self.y1 = y[-1].copy()
        return y[:, 0] if mono else y


# ---------------------------------------------------------------- helpers
class Smooth:
    """One-pole parameter smoother evaluated once per block (~40 ms glide)."""

    def __init__(self, value: float = 0.0, speed: float = 0.25):
        self.v = value
        self.speed = speed

    def __call__(self, target: float) -> float:
        self.v += (target - self.v) * self.speed
        if abs(target - self.v) < 1e-4:
            self.v = target
        return self.v


class Ring:
    """Stereo ring buffer with vectorised block read/write."""

    def __init__(self, size: int, ch: int = 2):
        self.buf = np.zeros((size, ch), np.float32)
        self.size = size
        self.w = 0

    def read(self, delay: int, n: int) -> np.ndarray:
        idx = (self.w - delay + np.arange(n)) % self.size
        return self.buf[idx]

    def write(self, x: np.ndarray) -> None:
        n = len(x)
        idx = (self.w + np.arange(n)) % self.size
        self.buf[idx] = x
        self.w = (self.w + n) % self.size


# ---------------------------------------------------------------- delay
class PingPongDelay:
    """Tempo-synced dotted-eighth ping-pong echo. `send` feeds it; tails ring out naturally."""

    def __init__(self):
        self.ring = Ring(int(2.5 * SR))
        self.send = Smooth()
        self.fb = Smooth(0.35)

    def process(self, x: np.ndarray, send: float, feedback: float, bpm: float) -> np.ndarray:
        n = len(x)
        d = int(min(2.2, 0.75 * 60.0 / bpm) * SR)   # dotted 1/8
        s = self.send(send)
        fb = min(0.85, self.fb(feedback))
        tap = self.ring.read(d, n)
        tap_prev = self.ring.read(d + 1, n)
        damp = 0.5 * (tap + tap_prev)               # gentle low-pass in the loop
        mono_in = (x[:, 0] + x[:, 1]) * 0.5 * s
        new = np.empty_like(x)
        new[:, 0] = mono_in + fb * damp[:, 1]       # cross-feed = ping-pong
        new[:, 1] = fb * damp[:, 0]
        self.ring.write(new)
        return x + 0.6 * tap


# ---------------------------------------------------------------- reverb
class Reverb:
    """Small Freeverb-style plate: 4 damped combs + 2 allpasses per side, all vectorised."""

    COMBS = (1557, 1617, 1491, 1422)
    ALLPASS = (556, 441)
    SPREAD = 23

    def __init__(self):
        k = SR / 44100.0
        self.combs = [[Ring(int((d + s) * k) + 1, 1) for d in self.COMBS] for s in (0, self.SPREAD)]
        self.cd = [[int((d + s) * k) for d in self.COMBS] for s in (0, self.SPREAD)]
        self.aps = [[Ring(int((d + s) * k) + 1, 1) for d in self.ALLPASS] for s in (0, self.SPREAD)]
        self.ad = [[int((d + s) * k) for d in self.ALLPASS] for s in (0, self.SPREAD)]
        self.send = Smooth()

    def process(self, x: np.ndarray, amount: float) -> np.ndarray:
        n = len(x)
        s = self.send(amount)
        inp = ((x[:, 0] + x[:, 1]) * 0.5 * s * 0.06)[:, None]
        room = 0.80 + 0.12 * s          # longer tail as you squeeze harder
        out = np.zeros_like(x)
        for side in (0, 1):
            acc = np.zeros((n, 1), np.float32)
            for ring, d in zip(self.combs[side], self.cd[side]):
                tap = ring.read(d, n)
                damp = 0.6 * tap + 0.4 * ring.read(d + 1, n)
                ring.write(inp + room * damp)
                acc += tap
            for ring, d in zip(self.aps[side], self.ad[side]):
                bo = ring.read(d, n)
                ring.write(acc + 0.5 * bo)
                acc = bo - acc
            out[:, side] = acc[:, 0]
        return x + out


# ---------------------------------------------------------------- master chain
class MasterFX:
    """filter -> tremolo -> drive/crush -> stutter -> delay -> reverb.

    params (all floats, set by the UI thread as a dict):
      filter  -1..1   (<0 low-pass sweep, >0 high-pass sweep, 0 = bypass)
      reso     0..1
      mod      0..1   tempo-synced tremolo depth
      drive    0..1
      crush    0..1
      stutter  0..1   (>0.5 = beat-repeat engaged)
      delay    0..1   send
      feedback 0..1
      reverb   0..1   send
    """

    def __init__(self):
        self.lp = Biquad(2)
        self.hp = Biquad(2)
        self.filt = Smooth()
        self.reso = Smooth()
        self.mod = Smooth()
        self.drive = Smooth()
        self.crush = Smooth()
        self.delay = PingPongDelay()
        self.reverb = Reverb()
        self.hist = Ring(int(1.5 * SR))
        self.stutter_on = False
        self.loop_start = 0
        self.loop_len = 1
        self.loop_pos = 0
        self.t = 0  # samples since start (for LFOs)

    def process(self, x: np.ndarray, p: dict, bpm: float) -> np.ndarray:
        n = len(x)
        f = self.filt(p.get("filter", 0.0))
        q = 0.75 + 4.0 * self.reso(p.get("reso", 0.0))
        if f < -0.01:   # low-pass: 18 kHz -> 120 Hz
            fc = 18000 * (120 / 18000) ** (-f)
            x = self.lp.process(x, lp_coeffs(fc, q))
        else:
            self.lp.reset()
        if f > 0.01:    # high-pass: 20 Hz -> 4 kHz
            fc = 20 * (4000 / 20) ** f
            x = self.hp.process(x, hp_coeffs(fc, q))
        else:
            self.hp.reset()

        m = self.mod(p.get("mod", 0.0))
        if m > 0.005:   # 1/8-note tremolo
            rate = bpm / 60.0 * 2
            t = (self.t + np.arange(n)) / SR
            g = 1.0 - 0.85 * m * (0.5 + 0.5 * np.sin(2 * np.pi * rate * t))
            x = x * g[:, None].astype(np.float32)

        d = self.drive(p.get("drive", 0.0))
        if d > 0.005:
            k = 1.0 + 7.0 * d
            x = (np.tanh(k * x) / math.tanh(k)) * (1.0 - 0.45 * d) * d + x * (1.0 - d)

        c = self.crush(p.get("crush", 0.0))
        if c > 0.01:
            hold = 1 + int(c * 15)                    # sample-rate reduction
            idx = (np.arange(n) // hold) * hold
            y = x[idx]
            levels = 2 ** (12 - 8 * c)                # 12 -> 4 bits
            y = np.round(y * levels) / levels
            x = y * c + x * (1 - c)

        self.hist.write(x)
        st = p.get("stutter", 0.0) > 0.5
        if st and not self.stutter_on:                # grab the last 1/16 note
            self.loop_len = max(256, int(60.0 / bpm / 4 * SR))
            self.loop_start = (self.hist.w - self.loop_len - n) % self.hist.size
            self.loop_pos = 0
        if st:
            k = (self.loop_pos + np.arange(n)) % self.loop_len
            seg = self.hist.buf[(self.loop_start + k) % self.hist.size]
            edge = np.minimum(1.0, np.minimum(k, self.loop_len - 1 - k) / 96.0)[:, None]
            x = (seg * edge).astype(np.float32)
            self.loop_pos += n
        self.stutter_on = st

        x = self.delay.process(x, p.get("delay", 0.0), p.get("feedback", 0.35), bpm)
        x = self.reverb.process(x, p.get("reverb", 0.0))
        self.t += n
        return x.astype(np.float32, copy=False)
