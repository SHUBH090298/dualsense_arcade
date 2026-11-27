"""Performance modes and the analog routing for each.

A mode decides how the sticks/triggers shape the sound and whether the groove
auto-starts; some modes also pick a sound bank. route() turns stick/trigger
positions into engine parameters + the labels the UI shows next to the XY pad.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Mode:
    name: str
    color: tuple
    hint: str
    bank: str | None = None      # switch to this bank on enter
    autostart: bool = False      # start the groove on enter
    fx: str = "bank"             # "bank" = use the bank's right-stick map; else a fixed map
    chaos: bool = False          # random mutations on every hit


MODES = [
    Mode("DRUM ARCADE", (0, 230, 255), "Smash the face buttons. Sticks = effects"),
    Mode("BEAT BUILDER", (255, 210, 60), "Groove runs. Play on top. R3 = random groove", autostart=True),
    Mode("BASS ARCADE", (90, 255, 120), "Hold a button + move left stick", bank="BASS ARCADE"),
    Mode("SYNTH ARCADE", (150, 90, 255), "Left stick = notes. Hold square for chords", bank="SYNTH ARCADE"),
    Mode("CHAOS MODE", (255, 110, 40), "Everything mutates. Nothing is safe", bank="CHAOS ARCADE", fx="chaos", chaos=True),
    Mode("DJ MODE", (255, 60, 200), "Right stick = DJ filter + echo. R2 = echo freeze", autostart=True, fx="dj"),
]
MODE_NAMES = [m.name for m in MODES]

# label sets per map: (x-, x+, y-up, y-down, L2, R2)
LABELS = {
    "default": ("LOW-PASS", "HIGH-PASS", "ECHO", "PULSE", "REVERB", "DRIVE"),
    "synth": ("DARK", "BRIGHT", "ECHO", "VIBRATO", "REVERB", "DRIVE"),
    "bass": ("DARK", "BRIGHT", "RESONANCE", "WOBBLE", "REVERB", "DRIVE"),
    "chaos": ("LOW-PASS", "BITCRUSH", "ECHO STORM", "STUTTER", "REVERB", "DESTROY"),
    "dj": ("LOW-PASS", "HIGH-PASS", "ECHO THROW", "BEAT REPEAT", "REVERB", "ECHO FREEZE"),
}


def fx_map(mode: Mode, bank_rs_map: str) -> str:
    return mode.fx if mode.fx != "bank" else bank_rs_map


def route(axes: dict, fxm: str) -> tuple[dict, dict, dict]:
    """Return (master params, voice modulation, display values 0..1 per label)."""
    rx, ry = axes["RX"], axes["RY"]
    l2, r2 = axes["L2"], axes["R2"]
    up = max(0.0, -ry)      # SDL: stick up = negative
    down = max(0.0, ry)
    p = {"reverb": l2 * 0.85}
    v = {"cutoff": 0.0, "reso": 0.0, "wobble": 0.0, "vibrato": 0.0}
    if fxm == "default":
        p.update(filter=rx * 0.9, delay=up, feedback=0.3 + 0.3 * up, mod=down, drive=r2 * 0.8)
    elif fxm == "synth":
        v.update(cutoff=rx, vibrato=down)
        p.update(delay=up, feedback=0.3 + 0.3 * up, drive=r2 * 0.7)
    elif fxm == "bass":
        v.update(cutoff=rx, reso=up, wobble=down)
        p.update(drive=r2 * 0.8, reverb=l2 * 0.5)
    elif fxm == "chaos":
        p.update(filter=min(0.0, rx) * 0.9, crush=max(0.0, rx), delay=up, feedback=0.45 + 0.35 * up,
                 stutter=down, drive=r2, reverb=l2)
        p["crush"] = max(p["crush"], r2 * 0.6)
    elif fxm == "dj":
        p.update(filter=rx, reso=0.35 * abs(rx), delay=max(up, r2 * 0.6),
                 feedback=min(0.85, 0.35 + 0.15 * up + 0.42 * r2), stutter=down)
    else:
        raise ValueError(fxm)
    show = {"x": rx, "up": up, "down": down, "L2": l2, "R2": r2}
    return p, v, show
