"""Voices rendered in the audio thread.

SampleVoice: a cached one-shot (drums, SFX) with optional pitch (playback rate),
             decay shortening and a sample-accurate start offset.
SynthVoice:  a real-time subtractive synth voice. Its pitch can be changed *while
             it plays* (glide), which is what makes the Scale Playground work.
Both render mono blocks; the engine pans and mixes them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import config
from .effects import Biquad, lp_coeffs

SR = config.SAMPLE_RATE
_rng = np.random.default_rng()


def midi_hz(m):
    return 440.0 * 2.0 ** ((np.asarray(m, dtype=float) - 69.0) / 12.0)


class BaseVoice:
    owner = None      # e.g. "CROSS" for a held synth note
    name = ""
    group = ""        # voices of the same group count towards the per-sound cap

    def __init__(self, gain: float, pan: float, offset: int):
        p = (min(1.0, max(-1.0, pan)) + 1.0) * math.pi / 4
        self.gl = gain * math.cos(p) * math.sqrt(2)
        self.gr = gain * math.sin(p) * math.sqrt(2)
        self.offset = offset          # samples of silence before the voice starts (sequencer timing)
        self.fade_left = -1
        self.fade_total = 1

    def start_fade(self, samples: int) -> None:
        if self.fade_left < 0:
            self.fade_left = self.fade_total = max(1, samples)

    def render(self, n: int):
        """Return (mono block of length n, alive)."""
        if self.offset >= n:
            self.offset -= n
            return None, True
        off = self.offset
        self.offset = 0
        chunk, alive = self._render(n - off)
        if self.fade_left >= 0 and len(chunk):
            k = min(len(chunk), self.fade_left)
            ramp = np.zeros(len(chunk), np.float32)
            ramp[:k] = (self.fade_left - np.arange(k)) / self.fade_total
            chunk = chunk * ramp
            self.fade_left -= k
            alive = alive and self.fade_left > 0
        if off:
            chunk = np.concatenate((np.zeros(off, np.float32), chunk))
        return chunk, alive

    def _render(self, n: int):
        raise NotImplementedError


# ---------------------------------------------------------------- samples
class SampleVoice(BaseVoice):
    def __init__(self, name, data, gain=1.0, pan=0.0, rate=1.0, decay=1.0, offset=0, loop=False):
        super().__init__(gain, pan, offset)
        self.name = self.group = name
        self.data = data
        self.pos = 0.0
        self.rate = float(rate)
        self.loop = loop
        # decay < 1 shortens the sound with an extra exponential fade ("tight")
        self.decay_tau = None if decay >= 0.99 else max(0.02, decay * len(data) / SR / 3.0)

    def _render(self, n):
        d = self.data
        L = len(d)
        if self.loop:
            idx = (int(self.pos) + np.arange(n)) % L
            self.pos = (self.pos + n) % L
            return d[idx], True
        if self.rate == 1.0:
            p = int(self.pos)
            chunk = d[p:p + n]
            t0 = p
        else:
            pos = self.pos + np.arange(n) * self.rate
            pos = pos[pos < L - 1]
            i = pos.astype(np.int64)
            frac = (pos - i).astype(np.float32)
            chunk = d[i] * (1 - frac) + d[i + 1] * frac
            t0 = self.pos
        m = len(chunk)
        if self.decay_tau is not None and m:
            t = (t0 + np.arange(m) * self.rate) / SR
            chunk = chunk * np.exp(-t / self.decay_tau).astype(np.float32)
        self.pos += n * self.rate
        alive = self.pos < L - 1
        if self.decay_tau is not None and self.pos / SR > self.decay_tau * 8:
            alive = False
        return chunk.astype(np.float32, copy=False), alive


# ---------------------------------------------------------------- synth
@dataclass(frozen=True)
class Osc:
    wave: str = "saw"       # sine | tri | saw | square
    ratio: float = 1.0      # frequency multiplier (0.5 = octave down, 3.5 = bell partial)
    detune: float = 0.0     # cents
    level: float = 1.0
    decay: float = 0.0      # >0: this partial fades on its own (s) - mallets, tines


@dataclass(frozen=True)
class Patch:
    name: str
    oscs: tuple = (Osc(),)
    noise: float = 0.0
    noise_decay: float = 0.03
    attack: float = 0.003
    decay: float = 0.3
    sustain: float = 0.7
    release: float = 0.2
    cutoff: float = 2000.0
    q: float = 0.8
    env_amt: float = 0.0     # filter envelope depth, octaves
    fdecay: float = 0.2
    keytrack: float = 0.5
    pitch_env: float = 0.0   # semitones at note start, decaying to 0
    pitch_decay: float = 0.05
    glide: float = 0.06      # seconds to reach a new note when the stick moves
    vibrato: float = 0.0     # semitones
    vib_rate: float = 5.5
    drive: float = 0.0
    gain: float = 0.5
    gate: float = 0.0        # >0: auto-release after this many seconds (stabs, plucks)
    lo: int = 36             # playable MIDI range; notes are folded into it by octaves
    hi: int = 72
    chord: tuple = (0,)      # scale-step offsets stacked on the played degree
    octave: int = 0


def fold(m: float, lo: int, hi: int) -> float:
    while m < lo:
        m += 12
    while m > hi:
        m -= 12
    return m


def _blep(t, dt):
    """PolyBLEP residual (removes most aliasing from saw/square edges)."""
    out = np.zeros_like(t)
    a = t < dt
    if a.any():
        x = t[a] / dt[a]
        out[a] = x + x - x * x - 1.0
    b = t > 1.0 - dt
    if b.any():
        x = (t[b] - 1.0) / dt[b]
        out[b] = x * x + x + x + 1.0
    return out


class SynthVoice(BaseVoice):
    def __init__(self, patch: Patch, midis, velocity=1.0, pan=0.0, owner=None, offset=0):
        super().__init__(patch.gain * velocity, pan, offset)
        self.p = patch
        self.name = self.group = "synth:" + patch.name
        self.owner = owner
        self.target = np.array(midis, float)
        self.cur = self.target.copy()
        nosc = len(patch.oscs)
        self.ratio = np.array([o.ratio * 2 ** (o.detune / 1200) for o in patch.oscs])
        self.levels = np.array([o.level for o in patch.oscs])
        self.odecay = np.array([o.decay for o in patch.oscs])
        self.waves = [o.wave for o in patch.oscs]
        self.phase = _rng.random((len(midis), nosc))
        self.t = 0
        self.rel_t = None
        self.rel_level = 0.0
        self.filt = Biquad(1)
        self.lfo = _rng.random() * 2 * math.pi
        self.norm = 1.0 / max(1.0, math.sqrt(len(midis)) * float(np.sum(np.abs(self.levels))))
        if patch.gate > 0:
            self.release_at = int(patch.gate * SR)
        else:
            self.release_at = None
        self.mod = {}

    # control (called in the audio thread via engine commands)
    def retune(self, midis):
        if len(midis) == len(self.target):
            self.target = np.array(midis, float)

    def release(self):
        if self.rel_t is None:
            self.rel_t = self.t
            self.rel_level = self._env_at(np.array([self.t]))[0]

    def _env_at(self, t):
        p = self.p
        ts = t / SR
        a = max(p.attack, 0.002)
        env = np.where(ts < a, ts / a, p.sustain + (1 - p.sustain) * np.exp(-(ts - a) / max(p.decay, 1e-3)))
        return env

    def _render(self, n):
        p = self.p
        if self.release_at is not None and self.t >= self.release_at:
            self.release()
        t = self.t + np.arange(n)
        ts = t / SR

        # pitch: glide towards target, plus pitch envelope and vibrato
        k = math.exp(-n / (max(p.glide, 1e-3) * SR))
        start = self.cur.copy()
        self.cur = self.target + (self.cur - self.target) * k
        ramp = np.linspace(0.0, 1.0, n, endpoint=False)
        semis = start[:, None] + (self.cur - start)[:, None] * ramp[None, :]          # (notes, n)
        bend = np.zeros(n)
        if p.pitch_env:
            bend = bend + p.pitch_env * np.exp(-ts / p.pitch_decay)
        vib = p.vibrato + self.mod.get("vibrato", 0.0) * 0.6
        if vib > 0.001:
            bend = bend + vib * np.sin(self.lfo + 2 * np.pi * p.vib_rate * ts)
        f = 440.0 * 2 ** ((semis + bend[None, :] - 69.0) / 12.0)                    # (notes, n)
        dt = (f[:, None, :] * self.ratio[None, :, None]) / SR                          # (notes, osc, n)
        dt = np.minimum(dt, 0.45)
        ph = (self.phase[:, :, None] + np.cumsum(dt, axis=2)) % 1.0
        self.phase = ph[:, :, -1]

        sig = np.zeros(n)
        for j, w in enumerate(self.waves):
            phj = ph[:, j, :]
            dtj = dt[:, j, :]
            if w == "sine":
                s = np.sin(2 * np.pi * phj)
            elif w == "tri":
                s = 4.0 * np.abs(phj - 0.5) - 1.0
            elif w == "square":
                s = np.where(phj < 0.5, 1.0, -1.0) + _blep(phj, dtj) - _blep((phj + 0.5) % 1.0, dtj)
            else:  # saw
                s = 2.0 * phj - 1.0 - _blep(phj, dtj)
            lvl = self.levels[j]
            if self.odecay[j] > 0:
                s = s * np.exp(-ts / self.odecay[j])[None, :]
            sig += lvl * s.sum(axis=0)
        sig *= self.norm
        if p.noise:
            sig += p.noise * _rng.uniform(-1, 1, n) * np.exp(-ts / p.noise_decay)
        if p.drive:
            sig = np.tanh(sig * (1 + 3 * p.drive)) / (1 + p.drive)

        # filter: base cutoff * envelope * keytrack * right-stick modulation (block-rate)
        mod_c = self.mod.get("cutoff", 0.0)              # -1..1 -> -3..+3 octaves
        wob = self.mod.get("wobble", 0.0)
        oct_ = p.env_amt * math.exp(-self.t / SR / max(p.fdecay, 1e-3))
        oct_ += p.keytrack * (float(self.cur.mean()) - 60.0) / 12.0 + 3.0 * mod_c
        if wob > 0.01:
            rate = self.mod.get("bpm", 120.0) / 60.0 * 2          # 1/8-note wobble
            oct_ += -2.5 * wob * (0.5 + 0.5 * math.cos(2 * math.pi * rate * self.t / SR))
        fc = p.cutoff * 2 ** oct_
        q = p.q + 5.0 * self.mod.get("reso", 0.0)
        if fc < 0.42 * SR:
            sig = self.filt.process(sig, lp_coeffs(fc, q))
            if q > 1.0:
                sig = sig / math.sqrt(q)                    # keep resonance from getting loud

        # amplitude envelope
        if self.rel_t is None:
            env = self._env_at(t)
        else:
            env = self.rel_level * np.exp(-(t - self.rel_t) / SR / max(p.release, 1e-3))
        self.t += n
        alive = True
        if self.rel_t is not None and env[-1] < 1e-4:
            alive = False
        if p.sustain <= 0 and self.t / SR > max(p.attack, 0.002) + p.decay * 10:
            alive = False
        return (sig * env).astype(np.float32), alive
