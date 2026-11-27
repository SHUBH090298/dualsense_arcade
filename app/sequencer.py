"""Sample-accurate step sequencer. Runs inside the audio callback.

It never looks at the UI frame rate: each audio block it computes which 1/16
steps (and 1/32 rolls) fall inside the block and returns them with their exact
sample offsets. The UI thread only flips attributes (running, bpm, pattern) and
reads `step` / `events` for visuals.
"""
from __future__ import annotations

from collections import deque

from . import config
from .beat_patterns import PRESETS, Pattern

SR = config.SAMPLE_RATE


class Sequencer:
    def __init__(self):
        self.pattern: Pattern = PRESETS[0]
        self.pending: Pattern | None = None   # swapped in at the next bar line
        self.running = False
        self._want_running = False
        self.bpm = 100.0
        self.step = -1                         # last fired step (for visuals)
        self.bar_step = 0                      # index within the pattern
        self.next_time = 0.0                   # absolute sample time of the next step
        self.queue: list = []                  # future (time, role, velocity) roll hits
        self.events: deque = deque(maxlen=64)  # (sample_time, step, roles) for the UI
        self.mute: set = set()

    # ---------------- UI-thread API (plain attribute writes are atomic enough)
    def start(self):
        self._want_running = True

    def stop(self):
        self._want_running = False

    def toggle(self):
        self._want_running = not self._want_running

    @property
    def is_on(self) -> bool:
        return self._want_running

    def set_pattern(self, p: Pattern, immediate: bool = False):
        if immediate or not self.running:
            self.pattern = p
            self.bar_step = 0 if not self.running else self.bar_step % p.steps
        else:
            self.pending = p

    # ---------------- audio thread
    def step_len(self) -> float:
        return 60.0 / self.bpm / 4.0 * SR

    def process(self, clock: int, n: int) -> list:
        """Return [(offset_in_block, role, velocity)] for this block."""
        if self._want_running and not self.running:
            self.running = True
            self.bar_step = 0
            self.next_time = float(clock)
            self.queue.clear()
        elif not self._want_running and self.running:
            self.running = False
            self.queue.clear()
            self.step = -1
        out = []
        end = clock + n
        if self.running:
            while self.next_time < end:
                if self.bar_step % 16 == 0 and self.pending is not None:  # next bar line
                    self.pattern, self.pending = self.pending, None
                    self.bar_step = 0
                p = self.pattern
                s = self.bar_step % p.steps
                sl = self.step_len()
                t = self.next_time
                roles = []
                for role, vel, rat in p.hits(s):
                    if role in self.mute:
                        continue
                    roles.append(role)
                    for k in range(rat):
                        ht = t + k * sl / rat
                        v = vel * (1.0 if k == 0 else 0.8)
                        if ht < end:
                            out.append((max(0, int(ht - clock)), role, v))
                        else:
                            self.queue.append((ht, role, v))
                self.events.append((int(t), s, tuple(roles)))
                self.step = s
                swing = p.swing * sl
                self.next_time += sl + (swing if s % 2 == 0 else -swing)
                self.bar_step = (s + 1) % p.steps
        if self.queue:
            due = [q for q in self.queue if q[0] < end]
            if due:
                self.queue = [q for q in self.queue if q[0] >= end]
                out += [(max(0, int(q[0] - clock)), q[1], q[2]) for q in due]
        return out
