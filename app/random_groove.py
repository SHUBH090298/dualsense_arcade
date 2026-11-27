"""RANDOM GROOVE: structured, style-aware drum patterns for non-musicians.

Not random noise: every style has fixed anchors (kick on the 1, snare on the
backbeat) and per-step probabilities learned from how those genres are played.
Bar 2 is a variation of bar 1 and ends with a fill, so it sounds composed.
"""
from __future__ import annotations

import random

from .beat_patterns import Pattern

# per-step probability of a kick, 16 steps (beat = 4 steps)
STYLES = {
    "boom bap": dict(
        swing=0.14,
        kick=[1, 0, 0, .1, 0, 0, .25, .45, .5, .15, .55, .1, 0, .2, .3, .1],
        backbeat=(4, 12), ghost=0.18, hats="8ths", hat_16_prob=0.15, ohh=0.25, perc=0.10),
    "house": dict(
        swing=0.0, kick=[1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, .08],
        backbeat=(4, 12), ghost=0.05, hats="offbeat_open", hat_16_prob=0.6, ohh=1.0, perc=0.25),
    "techno": dict(
        swing=0.0, kick=[1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, .1, .1],
        backbeat=(), ghost=0.12, hats="16ths", hat_16_prob=1.0, ohh=0.9, perc=0.45),
    "trap": dict(
        swing=0.0, kick=[1, 0, .1, 0, 0, .2, .3, .5, 0, 0, .55, .3, 0, .2, .1, 0],
        backbeat=(8,), ghost=0.0, hats="rolls", hat_16_prob=0.5, ohh=0.0, perc=0.12),
    "funk": dict(
        swing=0.08, kick=[1, 0, .2, .55, 0, 0, .6, 0, .2, 0, .6, .1, .4, 0, .3, .2],
        backbeat=(4, 12), ghost=0.4, hats="16ths", hat_16_prob=0.7, ohh=0.3, perc=0.15),
    "breakbeat": dict(
        swing=0.05, kick=[1, 0, .3, 0, 0, 0, 0, 0, .3, 0, 1, 0, 0, .2, 0, 0],
        backbeat=(4, 12), ghost=0.25, hats="8ths", hat_16_prob=0.4, ohh=0.2, perc=0.2),
}
STYLE_NAMES = list(STYLES)


def _bar(rng: random.Random, s: dict, variation: bool) -> dict[str, list]:
    kick = [0.0] * 16
    for i, p in enumerate(s["kick"]):
        if i == 0 or rng.random() < p:
            kick[i] = 1.0 if i % 4 == 0 else rng.choice((0.75, 0.85))
    snare = [0.0] * 16
    for b in s["backbeat"]:
        snare[b] = 1.0
        kick[b] = 0.0 if s["kick"][b] < 1 else kick[b]
    for i in range(16):
        if snare[i] == 0 and i % 2 == 1 and rng.random() < s["ghost"]:
            snare[i] = 0.35
    chh = [0.0] * 16
    ohh = [0.0] * 16
    rat = [1] * 16
    mode = s["hats"]
    for i in range(16):
        if mode == "8ths":
            if i % 2 == 0:
                chh[i] = 0.85 if i % 4 == 0 else 0.6
            elif rng.random() < s["hat_16_prob"]:
                chh[i] = 0.35
        elif mode == "16ths":
            chh[i] = 0.8 if i % 4 == 2 else (0.55 if i % 2 == 0 else 0.4)
            if rng.random() > s["hat_16_prob"] and i % 2 == 1:
                chh[i] = 0.0
        elif mode == "offbeat_open":
            if i % 4 == 2:
                ohh[i] = 0.8
            elif rng.random() < s["hat_16_prob"] * 0.5:
                chh[i] = 0.35
        elif mode == "rolls":
            if i % 2 == 0:
                chh[i] = 0.7
            if rng.random() < 0.18:
                chh[i] = 0.6
                rat[i] = rng.choice((2, 2, 3))
    if mode != "offbeat_open":
        for i in (2, 6, 10, 14):
            if rng.random() < s["ohh"] * (0.6 if i in (6, 14) else 0.3):
                ohh[i] = 0.7
                chh[i] = 0.0
    perc = [0.0] * 16
    for i in range(16):
        if snare[i] == 0 and kick[i] == 0 and rng.random() < s["perc"]:
            perc[i] = rng.choice((0.5, 0.7))
    if variation:  # fill on the last beat of bar 2
        for i in range(12, 16):
            if rng.random() < 0.5:
                snare[i] = max(snare[i], rng.choice((0.45, 0.6, 0.8)))
        if rng.random() < 0.4:
            kick[14] = 0.8
    return {"kick": kick, "snare": snare, "chh": chh, "ohh": ohh, "perc": perc, "_rat": rat}


def generate(style: str | None = None, seed: int | None = None) -> Pattern:
    rng = random.Random(seed)
    style = style if style in STYLES else rng.choice(STYLE_NAMES)
    s = STYLES[style]
    a = _bar(rng, s, variation=False)
    b = _bar(rng, s, variation=True)
    # bar 2 keeps most of bar 1's kick so the groove is recognisable
    for i in range(16):
        if rng.random() < 0.7:
            b["kick"][i] = a["kick"][i]
    b["kick"][0] = 1.0
    vel, rat = {}, {}
    for role in ("kick", "snare", "chh", "ohh", "perc"):
        vel[role] = a[role] + b[role]
        rat[role] = (a["_rat"] if role == "chh" else [1] * 16) + (b["_rat"] if role == "chh" else [1] * 16)
    tag = seed if seed is not None else rng.randrange(1000)
    return Pattern(f"RANDOM {style.upper()} #{tag % 1000:03d}", style, s["swing"], vel, rat)
