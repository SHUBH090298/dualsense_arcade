"""Arcade gamification: combo counter, streaks and silly achievements.

Purely cosmetic: it only reads what happened and returns messages for the UI.
It never touches the audio. Toggle with C (saved in settings).
"""
from __future__ import annotations

from collections import deque

ACHIEVEMENTS = {
    "first": ("PLAYER ONE READY", "First hit. The arcade is open"),
    "rhythm": ("RHYTHM DETECTED", "Eight hits, steady timing"),
    "beatmachine": ("BEAT MACHINE", "32-hit combo"),
    "human": ("HUMAN DRUM MACHINE", "16 hits locked to the groove"),
    "impressive": ("UNNECESSARY BUT IMPRESSIVE", "10 hits in one second"),
    "chaos": ("CHAOS ENGINE", "50 hits in Chaos Mode"),
    "dj": ("THE DJ HAS ENTERED THE CHAT", "DJ Mode unlocked"),
    "theory": ("ABSOLUTELY NO MUSIC THEORY", "20 different stick notes played"),
    "noise": ("UNLOCKED: RANDOM NOISE", "Your first random groove"),
    "neighbours": ("YOUR NEIGHBOURS ARE CONCERNED", "Both triggers floored for 3 seconds"),
    "bankhop": ("SOUND TOURIST", "Visited all six sound banks"),
    "combo100": ("ARCADE LEGEND", "100-hit combo"),
}


class Gamification:
    COMBO_GAP = 0.9   # seconds between hits before the combo breaks

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.combo = 0
        self.best = 0
        self.last_hit = -10.0
        self.unlocked: set = set()
        self.recent = deque(maxlen=16)      # hit times
        self.locked_hits = 0
        self.chaos_hits = 0
        self.notes_seen: set = set()
        self.banks_seen: set = set()
        self.loud_since = None

    def _unlock(self, key: str, out: list) -> None:
        if key not in self.unlocked:
            self.unlocked.add(key)
            out.append(ACHIEVEMENTS[key])

    def on_hit(self, t: float, mode: str, grid_error_ms: float | None = None, note: str | None = None) -> list:
        out: list = []
        if not self.enabled:
            return out
        self.combo = self.combo + 1 if t - self.last_hit < self.COMBO_GAP else 1
        self.best = max(self.best, self.combo)
        self.last_hit = t
        self.recent.append(t)
        self._unlock("first", out)
        if self.combo >= 32:
            self._unlock("beatmachine", out)
        if self.combo >= 100:
            self._unlock("combo100", out)
        if len(self.recent) >= 10 and t - self.recent[-10] <= 1.0:
            self._unlock("impressive", out)
        if len(self.recent) >= 9:
            gaps = [b - a for a, b in zip(list(self.recent)[-9:], list(self.recent)[-8:])]
            mean = sum(gaps) / len(gaps)
            if 0.12 < mean < 1.0 and max(abs(g - mean) for g in gaps) < 0.18 * mean:
                self._unlock("rhythm", out)
        if grid_error_ms is not None:
            self.locked_hits = self.locked_hits + 1 if grid_error_ms < 35 else 0
            if self.locked_hits >= 16:
                self._unlock("human", out)
        if mode == "CHAOS MODE":
            self.chaos_hits += 1
            if self.chaos_hits >= 50:
                self._unlock("chaos", out)
        if note:
            self.notes_seen.add(note)
            if len(self.notes_seen) >= 20:
                self._unlock("theory", out)
        return out

    def on_event(self, kind: str, value: str = "") -> list:
        out: list = []
        if not self.enabled:
            return out
        if kind == "mode" and value == "DJ MODE":
            self._unlock("dj", out)
        elif kind == "random_groove":
            self._unlock("noise", out)
        elif kind == "bank":
            self.banks_seen.add(value)
            if len(self.banks_seen) >= 6:
                self._unlock("bankhop", out)
        return out

    def on_frame(self, t: float, l2: float, r2: float) -> list:
        out: list = []
        if not self.enabled:
            return out
        if t - self.last_hit > self.COMBO_GAP:
            self.combo = 0
        if l2 > 0.9 and r2 > 0.9:
            if self.loud_since is None:
                self.loud_since = t
            elif t - self.loud_since > 3.0:
                self._unlock("neighbours", out)
        else:
            self.loud_since = None
        return out
