"""Drum patterns: data format + hand-written groove presets.

A pattern is 16 steps per bar (1/16 notes), 1-4 bars. Each track is a string:
    X = accent (1.0)   x = normal (0.75)   o = ghost (0.4)   . = rest
    r = roll (two 1/32 hits)   t = triplet roll (three hits)
Roles map to sounds through the active bank's kit: kick, snare, chh, ohh, perc.
"""
from __future__ import annotations

from dataclasses import dataclass, field

ROLES = ("kick", "snare", "chh", "ohh", "perc")
VEL = {"X": 1.0, "x": 0.75, "o": 0.4, "r": 0.7, "t": 0.6, ".": 0.0}
RATCHET = {"r": 2, "t": 3}


@dataclass
class Pattern:
    name: str
    style: str
    swing: float = 0.0                            # 0..0.33 of a 1/16 step
    vel: dict = field(default_factory=dict)       # role -> list[float]
    ratchet: dict = field(default_factory=dict)   # role -> list[int]

    @property
    def steps(self) -> int:
        return max((len(v) for v in self.vel.values()), default=16)

    def hits(self, step: int):
        """[(role, velocity, ratchet)] for a step."""
        out = []
        for role, v in self.vel.items():
            if step < len(v) and v[step] > 0:
                out.append((role, v[step], self.ratchet.get(role, [1] * len(v))[step]))
        return out

    def to_dict(self) -> dict:
        return {"name": self.name, "style": self.style, "swing": self.swing, "vel": self.vel, "ratchet": self.ratchet}

    @classmethod
    def from_dict(cls, d: dict) -> "Pattern":
        return cls(d["name"], d["style"], d.get("swing", 0.0), d["vel"], d.get("ratchet", {}))


def parse(name: str, style: str, swing: float, tracks: dict[str, str | list[str]]) -> Pattern:
    vel, rat = {}, {}
    for role, s in tracks.items():
        s = "".join(s) if isinstance(s, (list, tuple)) else s
        s = s.replace(" ", "").replace("|", "")
        vel[role] = [VEL[c] for c in s]
        rat[role] = [RATCHET.get(c, 1) for c in s]
    n = max(len(v) for v in vel.values())
    for role in vel:  # shorter tracks repeat to the pattern length
        while len(vel[role]) < n:
            vel[role] = (vel[role] * 2)[:n]
            rat[role] = (rat[role] * 2)[:n]
    return Pattern(name, style, swing, vel, rat)


PRESETS = [
    parse("HIP-HOP", "boom bap", 0.14, {
        "kick":  ["X......xX.x.....", "X......x..X..x.o"],
        "snare": ["....X.......X...", "....X.......X..o"],
        "chh":   ["x.x.x.x.x.x.x.x.", "x.x.x.x.x.x.x.x."],
        "ohh":   ["................", "..............x."],
    }),
    parse("HOUSE", "house", 0.0, {
        "kick":  "X...X...X...X...",
        "snare": "....X.......X...",
        "chh":   "o.o.o.o.o.o.o.oo",
        "ohh":   "..X...X...X...X.",
        "perc":  ["...x......x..x..", "...x.....x..x.x."],
    }),
    parse("TECHNO", "techno", 0.0, {
        "kick":  "X...X...X...X...",
        "snare": "....o.......o...",
        "chh":   ".x.x.x.x.x.x.x.x",
        "ohh":   "..x...x...x...x.",
        "perc":  ["x..x..x..x..x.x.", "x..x..x..x..xxx."],
    }),
    parse("TRAP", "trap", 0.0, {
        "kick":  ["X......X..X.....", "X.....X...X.x..."],
        "snare": "........X.......",
        "chh":   ["x.x.x.x.x.r.x.x.", "x.x.x.t.x.x.r.rr"],
        "perc":  ["................", "...........x...."],
    }),
    parse("FUNK", "funk", 0.08, {
        "kick":  ["X..x..X...x.X...", "X..x..X...x...x."],
        "snare": ["....X..o.o..X..o", "....X..o.o..X.oX"],
        "chh":   "x.xXx.x.x.xXx.x.",
        "ohh":   ["................", ".......x........"],
    }),
]
