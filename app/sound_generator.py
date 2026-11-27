"""Offline sound synthesis with NumPy (drums, percussion, textures, arcade SFX).

Every sound is generated once at startup (all of them take ~0.2 s) and cached in
memory. Nothing here runs on the audio thread or on a button press.
Output: mono float32 arrays in [-1, 1]. Tonal instruments (bass, synths) are not
here: they are real-time SynthVoices so the left stick can bend them live.
"""
from __future__ import annotations

import numpy as np

from . import config

SR = config.SAMPLE_RATE
_rng = np.random.default_rng(1234)  # fixed seed -> identical sounds every launch


# ---------------------------------------------------------------- helpers
def _t(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * SR)) / SR


def _env_exp(n: int, decay_s: float, attack_s: float = 0.0005) -> np.ndarray:
    t = np.arange(n) / SR
    env = np.exp(-t / decay_s)
    a = max(1, int(attack_s * SR))
    env[:a] *= np.linspace(0.0, 1.0, a)
    return env


def _band(x: np.ndarray, lo: float | None = None, hi: float | None = None) -> np.ndarray:
    """Zero-phase FFT band-pass with soft (~half-octave) edges. Offline only."""
    n = len(x)
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    mask = np.ones_like(f)
    if lo:
        mask *= 1.0 / (1.0 + (lo / np.maximum(f, 1e-3)) ** 4)
    if hi:
        mask *= 1.0 / (1.0 + (f / hi) ** 4)
    return np.fft.irfft(spec * mask, n)


def _finish(x: np.ndarray, peak: float, fade_ms: float = 4.0) -> np.ndarray:
    """Normalise to a target peak and fade the tail so it never clicks."""
    x = np.nan_to_num(np.asarray(x, dtype=float))
    m = float(np.max(np.abs(x))) or 1.0
    x = x * (peak / m)
    f = min(len(x), int(fade_ms * SR / 1000))
    if f > 1:
        x[-f:] *= np.linspace(1.0, 0.0, f)
    return x.astype(np.float32)


def _noise(n: int) -> np.ndarray:
    return _rng.uniform(-1.0, 1.0, n)


def _sweep(t, f0, f1, tau):
    """Exponential frequency sweep f0 -> f1, integrated to phase (no clicks)."""
    freq = f1 + (f0 - f1) * np.exp(-t / tau)
    return 2 * np.pi * np.cumsum(freq) / SR


def _lofi(x: np.ndarray, hi: float = 5200, bits: int = 11) -> np.ndarray:
    x = _band(x, None, hi)
    x = np.tanh(1.4 * x)
    q = 2 ** bits
    return np.round(x * q) / q


def _crush(x: np.ndarray, hold: int, bits: int) -> np.ndarray:
    idx = (np.arange(len(x)) // hold) * hold
    q = 2 ** bits
    return np.round(x[idx] * q) / q


def _square(phase):
    return np.sign(np.sin(phase))


# ---------------------------------------------------------------- drums
def kick(length=0.55, f_start=160.0, f_end=46.0, sweep=0.045, decay=0.32, click=0.35, drive=1.6, peak=0.95):
    t = _t(length)
    n = len(t)
    body = np.sin(_sweep(t, f_start, f_end, sweep)) * _env_exp(n, decay, attack_s=0.0008)
    clk = _band(_noise(n), 1500, 7000) * _env_exp(n, 0.004)
    x = body + click * clk
    x = np.tanh(drive * x) / np.tanh(drive)
    return _finish(x, peak)


def kick_lofi():
    return _finish(_lofi(kick(0.7, 120, 42, 0.06, 0.42, 0.08, 1.3), hi=3500), 0.95)


def kick_house():
    return kick(0.45, 210, 50, 0.028, 0.24, 0.55, 2.4)


def snare(length=0.32, tone_hz=(185.0, 330.0), tone_decay=0.07, noise_decay=0.15, snap=0.6, peak=0.8):
    t = _t(length)
    n = len(t)
    tone = (np.sin(2 * np.pi * tone_hz[0] * t) + 0.6 * np.sin(2 * np.pi * tone_hz[1] * t)) * _env_exp(n, tone_decay)
    wires = _band(_noise(n), 1800, 9000) * _env_exp(n, noise_decay)
    crack = _band(_noise(n), 3000, 12000) * _env_exp(n, 0.012)
    x = 0.55 * tone + 0.8 * wires + snap * crack
    x = np.tanh(1.3 * x)
    return _finish(x, peak)


def snare_lofi():
    return _finish(_lofi(snare(0.36, (170, 280), 0.09, 0.17, 0.3), hi=4800), 0.75)


def clap(peak=0.8):
    n = int(0.4 * SR)
    t = np.arange(n) / SR
    env = np.zeros(n)
    for k, d in enumerate((0.0, 0.011, 0.022, 0.034)):
        s = int(d * SR)
        seg = np.exp(-(t[: n - s]) / (0.008 if k < 3 else 0.16))
        env[s:] = np.maximum(env[s:], seg * (1.0 if k < 3 else 0.85))
    x = _band(_noise(n), 900, 5500) * env
    return _finish(np.tanh(1.5 * x), peak)


def rim():
    t = _t(0.08)
    n = len(t)
    x = np.sin(2 * np.pi * 1700 * t) * _env_exp(n, 0.012) + 0.6 * _band(_noise(n), 2000, 8000) * _env_exp(n, 0.006)
    return _finish(x, 0.6)


# 808-style metallic partials (square waves at inharmonic ratios)
_HAT_PARTIALS = np.array([205.3, 304.4, 369.6, 522.7, 540.0, 800.0]) * 1.7


def _metal(n: int, scale: float = 1.0) -> np.ndarray:
    t = np.arange(n) / SR
    x = np.zeros(n)
    for f in _HAT_PARTIALS * scale:
        x += np.sign(np.sin(2 * np.pi * f * t + _rng.uniform(0, 2 * np.pi)))
    return x / len(_HAT_PARTIALS)


def hat(length: float, decay: float, peak: float, lo=6500, hi=15000):
    n = int(length * SR)
    x = 0.6 * _metal(n) + 0.5 * _noise(n)
    x = _band(x, lo, hi) * _env_exp(n, decay, attack_s=0.0003)
    return _finish(x, peak)


def hat_closed():
    return hat(0.12, 0.028, 0.55)


def hat_open():
    return hat(0.6, 0.20, 0.5)


def hat_lofi():
    return _finish(_lofi(hat(0.1, 0.025, 0.4, 5000, 9000), hi=7000), 0.4)


def ohh_lofi():
    return _finish(_lofi(hat(0.45, 0.14, 0.4, 5000, 9000), hi=7000), 0.38)


def hat_house():
    return hat(0.09, 0.02, 0.5, 8000, 16000)


def ohh_house():
    return hat(0.35, 0.11, 0.5, 7000, 16000)


def shaker():
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    env = np.minimum(1, t / 0.018) * np.exp(-t / 0.035)
    return _finish(_band(_noise(n), 5000, 14000) * env, 0.4)


def conga(f0=320.0):
    t = _t(0.35)
    n = len(t)
    x = np.sin(_sweep(t, f0 * 1.4, f0, 0.01)) * _env_exp(n, 0.12) + 0.2 * _band(_noise(n), 1500, 6000) * _env_exp(n, 0.008)
    return _finish(x, 0.7)


def tom(f0=140.0):
    t = _t(0.5)
    n = len(t)
    x = np.sin(_sweep(t, f0 * 1.8, f0, 0.04)) * _env_exp(n, 0.22) + 0.15 * _band(_noise(n), 400, 3000) * _env_exp(n, 0.02)
    return _finish(np.tanh(1.3 * x), 0.8)


def crash():
    n = int(1.6 * SR)
    x = 0.5 * _metal(n, 2.3) + _noise(n)
    x = _band(x, 3500, 16000) * _env_exp(n, 0.55, 0.001)
    return _finish(x, 0.45, fade_ms=60)


def cowbell():
    t = _t(0.3)
    n = len(t)
    x = (_square(2 * np.pi * 587 * t) + _square(2 * np.pi * 845 * t)) * _env_exp(n, 0.07)
    return _finish(_band(x, 500, 4000), 0.5)


def vinyl():
    """3 s crackle + hiss loop for the Lo-Fi bank ambience (seamless loop)."""
    n = 3 * SR
    x = 0.02 * _band(_noise(n), 300, 4000)
    pops = _rng.random(n) < 14 / SR          # ~14 crackles per second
    imp = np.where(pops, _rng.uniform(-1, 1, n), 0.0)
    x += _band(imp, 800, 9000) * 0.9
    big = _rng.random(n) < 1.2 / SR
    x += _band(np.where(big, _rng.uniform(-1, 1, n), 0.0), 200, 3000) * 2.0
    f = int(0.05 * SR)                       # crossfade end into start
    x[:f] = x[:f] * np.linspace(0, 1, f) + x[-f:] * np.linspace(1, 0, f)
    x = x[:-f]
    return (x / (np.max(np.abs(x)) or 1) * 0.5).astype(np.float32)


# ---------------------------------------------------------------- arcade / chaos
def laser(f0=2200, f1=140, length=0.32):
    t = _t(length)
    x = _square(_sweep(t, f0, f1, 0.07)) * _env_exp(len(t), 0.12)
    return _finish(_band(x, 100, 9000), 0.55)


def coin():
    t1, t2 = _t(0.07), _t(0.32)
    a = _square(2 * np.pi * 987.8 * t1)
    b = _square(2 * np.pi * 1318.5 * t2) * _env_exp(len(t2), 0.12)
    return _finish(_band(np.concatenate((a, b)), 200, 8000), 0.45)


def powerup():
    notes = [57, 60, 62, 64, 67, 69, 72, 74]   # A minor pentatonic run
    seg = []
    for m in notes:
        t = _t(0.045)
        seg.append(_square(2 * np.pi * 440 * 2 ** ((m + 12 - 69) / 12) * t))
    x = np.concatenate(seg) * np.linspace(1, 0.5, sum(len(s) for s in seg))
    return _finish(_band(x, 200, 8000), 0.45)


def explosion():
    n = int(1.1 * SR)
    x = _noise(n)
    out = np.zeros(n)
    for k, hi in enumerate((6000, 2500, 1200, 600)):   # sweep the band down over time
        s, e = k * n // 4, (k + 1) * n // 4
        out[s:e] = _band(x, 40, hi)[s:e]
    out = _crush(out * _env_exp(n, 0.3, 0.002), 3, 7)
    return _finish(np.tanh(2 * out), 0.8, fade_ms=40)


def robot(seed=0):
    rng = np.random.default_rng(seed)
    pent = [57, 60, 62, 64, 67, 69, 72]
    seg = []
    for _ in range(4):
        m = rng.choice(pent) + 12
        t = _t(0.05)
        f = 440 * 2 ** ((m - 69) / 12)
        seg.append(_square(2 * np.pi * f * t) * np.sin(2 * np.pi * 70 * t))
    x = np.concatenate(seg)
    return _finish(_band(x, 300, 7000), 0.45)


def glitch_kick():
    k = kick(0.4, 260, 45, 0.02, 0.2, 0.6, 3.0)
    k = _crush(k.astype(float), 4, 6)
    sl = int(0.03 * SR)
    x = np.concatenate((k[:sl], k[:sl], k))       # stuttered attack
    return _finish(x, 0.95)


def noise_snare():
    n = int(0.25 * SR)
    x = _crush(_band(_noise(n), 1000, 9000) * _env_exp(n, 0.07), 6, 5)
    return _finish(x, 0.65)


def tick():
    t = _t(0.03)
    return _finish(np.sin(2 * np.pi * 3200 * t) * _env_exp(len(t), 0.006), 0.4)


def riser():
    t = _t(0.5)
    n = len(t)
    x = _band(_noise(n), 2000, 12000) * np.minimum(1, t / 0.45) * np.exp(-np.maximum(0, t - 0.45) / 0.01)
    return _finish(x, 0.45, fade_ms=10)


# ---------------------------------------------------------------- registry + cache
GENERATORS = {
    "kick": kick, "snare": snare, "hat_closed": hat_closed, "hat_open": hat_open,
    "clap": clap, "rim": rim, "crash": crash, "cowbell": cowbell, "shaker": shaker,
    "tom_low": lambda: tom(110), "tom_mid": lambda: tom(150), "tom_high": lambda: tom(205),
    "conga": conga, "conga_high": lambda: conga(420),
    "kick_lofi": kick_lofi, "snare_lofi": snare_lofi, "hat_lofi": hat_lofi, "ohh_lofi": ohh_lofi,
    "vinyl": vinyl,
    "kick_house": kick_house, "hat_house": hat_house, "ohh_house": ohh_house,
    "laser": laser, "laser_hi": lambda: laser(3500, 400, 0.2), "zap": lambda: laser(900, 60, 0.4),
    "coin": coin, "powerup": powerup, "explosion": explosion,
    "robot_a": lambda: robot(1), "robot_b": lambda: robot(2), "robot_c": lambda: robot(3),
    "glitch_kick": glitch_kick, "noise_snare": noise_snare, "tick": tick, "riser": riser,
}

_cache: dict[str, np.ndarray] = {}


def get(name: str) -> np.ndarray:
    """Return a cached sound, generating it the first time."""
    s = _cache.get(name)
    if s is None:
        s = GENERATORS[name]()
        s.setflags(write=False)  # shared between voices; must never be mutated
        _cache[name] = s
    return s


def preload(names=None) -> dict[str, np.ndarray]:
    for n in names or GENERATORS:
        get(n)
    return dict(_cache)
