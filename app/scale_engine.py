"""SCALE PLAYGROUND: turns left-stick position into notes that always fit.

* X axis walks through the current scale: centre = the key's root, full right =
  one octave up, full left = one octave down. Positions snap to scale notes with
  hysteresis, so a resting thumb never flickers between two notes.
* Y axis shifts the register: push up = +1 octave, pull down = -1 octave.
* Every instrument folds notes into its own comfortable range, so random stick
  waggling can never reach painful pitches.
Default: A minor pentatonic - five notes that sound good in any order.
"""
from __future__ import annotations

from dataclasses import dataclass

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

SCALES = {
    "MINOR PENTATONIC": (0, 3, 5, 7, 10),
    "MAJOR PENTATONIC": (0, 2, 4, 7, 9),
    "BLUES": (0, 3, 5, 6, 7, 10),
    "MINOR": (0, 2, 3, 5, 7, 8, 10),
    "MAJOR": (0, 2, 4, 5, 7, 9, 11),
    "DORIAN": (0, 2, 3, 5, 7, 9, 10),
    "HIRAJOSHI": (0, 2, 3, 7, 8),
}
SCALE_ORDER = list(SCALES)


def note_name(midi: float) -> str:
    m = int(round(midi))
    return f"{NOTE_NAMES[m % 12]}{m // 12 - 1}"


@dataclass
class StickNote:
    degree: int        # scale degree relative to the root (can be negative / > len)
    octave: int        # -1, 0, +1 from the Y axis
    position: float    # continuous X position in degrees (for the visual ribbon)


class ScaleEngine:
    def __init__(self, root: int = 57, scale: str = "MINOR PENTATONIC"):
        self.root = root            # MIDI note of the key centre (57 = A3)
        self.scale = scale
        self.degree = 0
        self.octave = 0
        self.position = 0.0
        self.changed = False

    @property
    def intervals(self):
        return SCALES[self.scale]

    @property
    def size(self) -> int:
        return len(self.intervals)

    @property
    def key_name(self) -> str:
        return f"{NOTE_NAMES[self.root % 12]} {self.scale}"

    def next_scale(self, step: int = 1) -> str:
        i = (SCALE_ORDER.index(self.scale) + step) % len(SCALE_ORDER)
        self.scale = SCALE_ORDER[i]
        self.degree = max(-self.size, min(self.size, self.degree))
        self.changed = True
        return self.scale

    def transpose(self, semis: int) -> None:
        self.root = 48 + (self.root - 48 + semis) % 12   # stay within C3..B3
        self.changed = True

    # ------------------------------------------------ stick -> note
    def update(self, x: float, y: float) -> bool:
        """Feed dead-zoned stick values. Returns True if the note changed."""
        span = self.size
        self.position = x * span
        d = self.degree
        if abs(self.position - d) > 0.62:            # hysteresis: must clearly cross the midpoint
            d = int(round(self.position))
        o = self.octave
        if o == 0:
            o = 1 if y < -0.6 else (-1 if y > 0.6 else 0)
        elif o == 1 and y > -0.4:
            o = 0 if y < 0.6 else -1
        elif o == -1 and y < 0.4:
            o = 0 if y > -0.6 else 1
        changed = d != self.degree or o != self.octave or self.changed
        self.degree, self.octave, self.changed = d, o, False
        return changed

    def degree_to_midi(self, degree: int) -> int:
        n = self.size
        octv, idx = divmod(degree, n)
        return self.root + 12 * octv + self.intervals[idx]

    def notes(self, chord=(0,), octave_shift: int = 0, lo: int = 0, hi: int = 127) -> list[float]:
        """MIDI notes for the current stick position, stacked by scale steps, folded into lo..hi."""
        from .voices import fold

        out = []
        for c in chord:
            m = self.degree_to_midi(self.degree + c) + 12 * (self.octave + octave_shift)
            out.append(fold(m, lo, hi))
        return out

    def ribbon(self):
        """[(degree, midi, name)] for the two octaves the X axis covers (for the UI)."""
        return [(d, self.degree_to_midi(d), note_name(self.degree_to_midi(d))) for d in range(-self.size, self.size + 1)]

    def drum_tune(self) -> float:
        """Drum banks: stick X tunes the kit in scale steps (half the melodic range). Returns playback rate."""
        d = max(-3, min(4, int(round(self.position * 0.6))))
        semis = self.degree_to_midi(d) - self.root
        return 2 ** (semis / 12.0)
