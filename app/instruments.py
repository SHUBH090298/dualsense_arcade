"""Sound banks: what each face button plays, per bank.

A pad is either a cached sample (drums, SFX) or a real-time synth patch whose
notes come from the Scale Playground. Each bank also has a drum kit used by
the sequencer and a colour for the UI / DualSense light bar.
Add a bank by appending to BANKS - nothing else needs to change.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import controller_mapping as cm
from . import sound_generator as sg
from .voices import Osc, Patch

C, O, S, T = cm.CROSS, cm.CIRCLE, cm.SQUARE, cm.TRIANGLE


@dataclass(frozen=True)
class PadDef:
    label: str
    sound: str = ""                 # sample name (kind == "sample")
    patch: Patch | None = None      # synth patch (kind == "synth")
    gain: float = 1.0
    pan: float = 0.0
    chokes: tuple = ()
    variants: tuple = ()            # random choice per hit (chaos)
    fx: str = "kick"                # visual style: kick | snare | hat | perc | bass | synth | chaos

    @property
    def kind(self) -> str:
        return "synth" if self.patch else "sample"


@dataclass(frozen=True)
class Bank:
    name: str
    color: tuple
    pads: dict
    kit: dict                       # sequencer role -> (sample, gain)
    tonal: bool = False             # left stick = notes (True) or drum tuning (False)
    rs_map: str = "default"         # right-stick routing (see performance_modes)
    ambience: tuple | None = None   # (sample, gain) looped while the bank is active
    blurb: str = ""


# ---------------------------------------------------------------- synth patches
SUB = Patch("sub", (Osc("sine", 1.0), Osc("tri", 1.0, level=0.35)), attack=0.005, decay=0.4, sustain=0.85,
            release=0.15, cutoff=900, glide=0.07, gain=0.75, lo=33, hi=52)
ACID = Patch("acid", (Osc("saw"),), attack=0.003, decay=0.25, sustain=0.6, release=0.12, cutoff=260, q=3.0,
             env_amt=3.6, fdecay=0.16, keytrack=0.3, glide=0.09, drive=0.6, gain=0.55, lo=36, hi=55)
REESE = Patch("reese", (Osc("saw", detune=-14), Osc("saw", detune=14), Osc("sine", 0.5, level=0.7)),
              attack=0.01, decay=0.5, sustain=0.8, release=0.2, cutoff=650, q=0.9, glide=0.1, gain=0.5, lo=33, hi=52)
PLUCK_BASS = Patch("pluckbass", (Osc("square"), Osc("sine", 0.5, level=0.6)), attack=0.002, decay=0.3, sustain=0.0,
                   release=0.1, cutoff=380, q=1.4, env_amt=3.0, fdecay=0.11, glide=0.03, gain=0.55, lo=40, hi=60)
SYN_BASS = Patch("synbass", (Osc("saw"), Osc("square", 0.5, level=0.6)), attack=0.004, decay=0.25, sustain=0.6,
                 release=0.12, cutoff=520, q=1.2, env_amt=2.2, fdecay=0.18, glide=0.06, gain=0.5, lo=36, hi=55)
MALLET = Patch("mallet", (Osc("sine"), Osc("sine", 4.0, level=0.5, decay=0.06), Osc("sine", 10.0, level=0.15, decay=0.02)),
               attack=0.002, decay=0.35, sustain=0.0, release=0.2, cutoff=9000, glide=0.02, gain=0.5, lo=60, hi=84)
PAD = Patch("pad", (Osc("saw", detune=-9), Osc("saw", detune=9), Osc("saw", 0.5, detune=3, level=0.6)),
            attack=0.22, decay=0.6, sustain=0.75, release=0.7, cutoff=1700, q=0.8, glide=0.12, vibrato=0.04,
            gain=0.42, lo=52, hi=76, chord=(0, 2, 4))
STAB = Patch("stab", (Osc("saw"), Osc("square", detune=7, level=0.6)), attack=0.002, decay=0.16, sustain=0.0,
             release=0.08, cutoff=1400, q=1.3, env_amt=2.4, fdecay=0.09, glide=0.02, gain=0.42, gate=0.12,
             lo=57, hi=81, chord=(0, 2, 4))
KEYS = Patch("keys", (Osc("sine"), Osc("sine", 2.0, level=0.35, decay=0.25), Osc("tri", 1.0, level=0.2)),
             attack=0.004, decay=0.9, sustain=0.25, release=0.5, cutoff=2600, glide=0.05, vibrato=0.05, vib_rate=4.5,
             gain=0.38, lo=50, hi=74, chord=(0, 2, 4))

# ---------------------------------------------------------------- banks
CLASSIC_KIT = {"kick": ("kick", 1.0), "snare": ("snare", 0.85), "chh": ("hat_closed", 0.5),
               "ohh": ("hat_open", 0.45), "perc": ("clap", 0.6)}

BANKS = [
    Bank("CLASSIC BEAT", (0, 230, 255), {
        C: PadDef("KICK", "kick", gain=1.0, fx="kick"),
        O: PadDef("SNARE", "snare", gain=0.85, fx="snare"),
        S: PadDef("CLOSED HAT", "hat_closed", gain=0.6, pan=0.15, chokes=("hat_open",), fx="hat"),
        T: PadDef("OPEN HAT", "hat_open", gain=0.55, pan=0.15, fx="hat"),
    }, CLASSIC_KIT, blurb="Electronic drum kit"),

    Bank("LO-FI HIP-HOP", (255, 170, 60), {
        C: PadDef("DEEP KICK", "kick_lofi", gain=1.0, fx="kick"),
        O: PadDef("WARM SNARE", "snare_lofi", gain=0.9, fx="snare"),
        S: PadDef("SOFT HAT", "hat_lofi", gain=0.7, pan=-0.15, chokes=("ohh_lofi",), fx="hat"),
        T: PadDef("DUSTY KEYS", patch=KEYS, fx="synth"),
    }, {"kick": ("kick_lofi", 1.0), "snare": ("snare_lofi", 0.9), "chh": ("hat_lofi", 0.6),
        "ohh": ("ohh_lofi", 0.5), "perc": ("rim", 0.45)},
        tonal=True, ambience=("vinyl", 0.35), blurb="Warm drums, vinyl crackle, jazzy keys"),

    Bank("HOUSE", (255, 60, 200), {
        C: PadDef("PUNCH KICK", "kick_house", gain=1.0, fx="kick"),
        O: PadDef("CLAP", "clap", gain=0.8, fx="snare"),
        S: PadDef("OPEN HAT", "ohh_house", gain=0.55, pan=0.2, fx="hat"),
        T: PadDef("CONGA", "conga", gain=0.7, pan=-0.25, fx="perc"),
    }, {"kick": ("kick_house", 1.0), "snare": ("clap", 0.75), "chh": ("hat_house", 0.45),
        "ohh": ("ohh_house", 0.5), "perc": ("conga_high", 0.45)}, blurb="Four-on-the-floor club kit"),

    Bank("SYNTH ARCADE", (150, 90, 255), {
        C: PadDef("BASS", patch=SYN_BASS, fx="bass"),
        O: PadDef("MALLET", patch=MALLET, fx="synth"),
        S: PadDef("PAD CHORD", patch=PAD, fx="synth"),
        T: PadDef("STAB", patch=STAB, fx="synth"),
    }, CLASSIC_KIT, tonal=True, rs_map="synth", blurb="Left stick = notes. Hold for long notes"),

    Bank("BASS ARCADE", (90, 255, 120), {
        C: PadDef("SUB", patch=SUB, fx="bass"),
        O: PadDef("ACID", patch=ACID, fx="bass"),
        S: PadDef("REESE", patch=REESE, fx="bass"),
        T: PadDef("PLUCK", patch=PLUCK_BASS, fx="bass"),
    }, {"kick": ("kick_house", 1.0), "snare": ("clap", 0.7), "chh": ("hat_house", 0.45),
        "ohh": ("ohh_house", 0.45), "perc": ("shaker", 0.5)},
        tonal=True, rs_map="bass", blurb="Hold a button and move the left stick"),

    Bank("CHAOS ARCADE", (255, 110, 40), {
        C: PadDef("GLITCH KICK", "glitch_kick", gain=0.95, variants=("glitch_kick", "kick_house"), fx="kick"),
        O: PadDef("LASER", "laser", gain=0.6, variants=("laser", "laser_hi", "zap"), fx="chaos"),
        S: PadDef("ROBOT", "robot_a", gain=0.6, variants=("robot_a", "robot_b", "robot_c", "tick"), fx="chaos"),
        T: PadDef("ARCADE", "coin", gain=0.6, variants=("coin", "powerup", "explosion", "riser"), fx="chaos"),
    }, {"kick": ("glitch_kick", 0.9), "snare": ("noise_snare", 0.75), "chh": ("tick", 0.5),
        "ohh": ("riser", 0.3), "perc": ("laser_hi", 0.3)},
        rs_map="chaos", blurb="Glitches, lasers, robots. Nothing is safe"),
]

BANK_NAMES = [b.name for b in BANKS]


def bank_index(name: str) -> int:
    return BANK_NAMES.index(name)


def preload_all() -> None:
    names = set()
    for b in BANKS:
        for p in b.pads.values():
            if p.sound:
                names.add(p.sound)
            names.update(p.variants)
        names.update(s for s, _ in b.kit.values())
        if b.ambience:
            names.add(b.ambience[0])
    names.add("crash")
    sg.preload(sorted(names))
