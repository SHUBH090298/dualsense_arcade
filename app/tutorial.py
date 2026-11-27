"""Launch prompt + interactive tutorial covering every control.

Each lesson lists goals ("push the stick left", "press R1"...). Goals are checked
live from button events and the game state; when all are done the lesson says
NICE! and moves on. L3+R3 (or Tab) skips a lesson, holding L1+R1 (or Esc) leaves.
The tutorial never draws: ui.py renders it from the state exposed here.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import controller_mapping as cm
from .instruments import bank_index

C, O, S, T = cm.CROSS, cm.CIRCLE, cm.SQUARE, cm.TRIANGLE


@dataclass
class Goal:
    label: str
    test: object                    # callable(tutorial) -> bool
    icon: str | None = None         # a face button to draw next to the label
    done: bool = False


@dataclass
class Lesson:
    title: str
    text: str
    keys: str                       # keyboard equivalent ("" = controller only)
    highlight: tuple = ()           # controller parts to pulse on the virtual DualSense
    panel: str | None = None        # HUD area to pulse: scale | xy | groove | fx | bpm | bank | mode | pads
    goals: list = field(default_factory=list)
    setup: object = None            # callable(tutorial) run when the lesson starts


class Obs:
    """What the player did since the current lesson started."""

    def __init__(self, arc, ui):
        self.pressed: set = set()
        self.lo = {k: 0.0 for k in cm.AXES}
        self.hi = {k: 0.0 for k in cm.AXES}
        self.bank_changes = 0
        self.mode_changes = 0
        self.scale_changes = 0
        self.key_changes = 0
        self.bpm_up = self.bpm_down = False
        self.random = 0
        self.style_changes = 0
        self.seq_started = False
        self.views: list = []
        self.rec_started = self.rec_saved = False
        self.held_square = False
        self.retunes = 0
        self.octave_moves = 0
        self.tuned_hit = False
        self.last = self._state(arc, ui)

    @staticmethod
    def _state(arc, ui):
        return dict(bank=arc.bank_i, mode=arc.mode_i, scale=arc.scale.scale, root=arc.scale.root, bpm=arc.bpm,
                    groove=arc.groove_name, groove_i=arc.groove_i, seq=arc.seq_on, view=ui.view, rec=arc.rec.active,
                    note=(arc.scale.degree, arc.scale.octave), octave=arc.scale.octave)


def _lessons() -> list[Lesson]:
    L = Lesson
    G = Goal
    return [
        L("THE FOUR PADS", "The face buttons are your instruments. Hit each one - the sound starts the moment you press.",
          "A  S  D  F", (C, O, S, T), "pads",
          goals=[G("CROSS", lambda t: C in t.o.pressed, C), G("CIRCLE", lambda t: O in t.o.pressed, O),
                 G("SQUARE", lambda t: S in t.o.pressed, S), G("TRIANGLE", lambda t: T in t.o.pressed, T)],
          setup=lambda t: t.bank("CLASSIC BEAT")),
        L("SOUND BANKS", "L1 and R1 swap the whole sound set: drums, lo-fi, house, synths, bass, chaos. Try one, then come back.",
          "Q  /  E", (cm.L1, cm.R1), "bank",
          goals=[G("R1 = next bank", lambda t: cm.R1 in t.o.pressed and t.o.bank_changes > 0),
                 G("L1 = previous bank", lambda t: cm.L1 in t.o.pressed)]),
        L("DRUM TUNING", "In drum banks the LEFT STICK tunes the kit. Push it left and right while you play. Push UP for tight, short drums.",
          "(controller only)", ("LSTICK", C), "scale",
          goals=[G("stick left", lambda t: t.o.lo["LX"] < -0.6), G("stick right", lambda t: t.o.hi["LX"] > 0.6),
                 G("stick up = tight", lambda t: t.o.lo["LY"] < -0.6), G("hit a pad while tuned", lambda t: t.o.tuned_hit)],
          setup=lambda t: t.bank("CLASSIC BEAT")),
        L("SCALE PLAYGROUND", "Synth bank! HOLD SQUARE (a chord) and slowly move the LEFT STICK left and right - every note fits. "
          "Up / down = octave.", "(controller only)", (S, "LSTICK"), "scale",
          goals=[G("hold SQUARE", lambda t: t.o.held_square, S), G("change notes while holding", lambda t: t.o.retunes >= 3),
                 G("octave up or down", lambda t: t.o.octave_moves > 0)],
          setup=lambda t: t.bank("SYNTH ARCADE")),
        L("CHANGE THE SCALE", "Click the LEFT STICK (L3) to try another scale: pentatonic, blues, major, minor, dorian, hirajoshi.",
          "K", ("L3",), "scale",
          goals=[G("click L3", lambda t: t.o.scale_changes > 0)]),
        L("XY EFFECTS", "The RIGHT STICK messes with the sound. Left = low-pass, right = high-pass, up = echo, down = pulse. "
          "Keep playing while you move it!", "(controller only)", ("RSTICK",), "xy",
          goals=[G("right stick left", lambda t: t.o.lo["RX"] < -0.7), G("right stick right", lambda t: t.o.hi["RX"] > 0.7),
                 G("right stick up", lambda t: t.o.lo["RY"] < -0.7), G("right stick down", lambda t: t.o.hi["RY"] > 0.7)],
          setup=lambda t: t.bank("CLASSIC BEAT")),
        L("TRIGGERS", "L2 adds reverb, R2 adds drive. The harder you squeeze, the stronger it gets.", "(controller only)",
          ("L2", "R2"), "fx",
          goals=[G("squeeze L2", lambda t: t.o.hi["L2"] > 0.8), G("squeeze R2", lambda t: t.o.hi["R2"] > 0.8)]),
        L("START THE GROOVE", "Tap OPTIONS to start a drum groove. Then play along on top of it.", "Space",
          (cm.OPTIONS,), "groove",
          goals=[G("tap OPTIONS", lambda t: t.o.seq_started)],
          setup=lambda t: t.arc.engine.seq.stop() if t.arc.seq_on else None),
        L("TEMPO", "D-pad UP and DOWN change the speed (BPM). Hold to change it quickly.", "Up / Down arrows",
          (cm.UP, cm.DOWN), "bpm",
          goals=[G("faster (UP)", lambda t: t.o.bpm_up), G("slower (DOWN)", lambda t: t.o.bpm_down)]),
        L("RANDOM GROOVE", "Click the RIGHT STICK (R3) for a brand-new random beat. Press it again for a different style!",
          "G", ("R3",), "groove",
          goals=[G("click R3", lambda t: t.o.random > 0)]),
        L("GROOVE STYLE", "HOLD OPTIONS and press D-pad LEFT or RIGHT to pick a groove style: hip-hop, house, techno, trap, funk.",
          "[  /  ]", (cm.OPTIONS, cm.LEFT, cm.RIGHT), "groove",
          goals=[G("OPTIONS + LEFT/RIGHT", lambda t: t.o.style_changes > 0)]),
        L("CHANGE KEY", "HOLD OPTIONS and press D-pad UP or DOWN to move everything to a new key.", ",  /  .",
          (cm.OPTIONS, cm.UP, cm.DOWN), "scale",
          goals=[G("OPTIONS + UP/DOWN", lambda t: t.o.key_changes > 0)]),
        L("PERFORMANCE MODES", "D-pad LEFT / RIGHT switches modes: Drum, Beat Builder, Bass, Synth, Chaos, DJ. Each one remaps "
          "the sticks. Try two!", "Left / Right arrows", (cm.LEFT, cm.RIGHT), "mode",
          goals=[G("switch mode", lambda t: t.o.mode_changes >= 1), G("switch again", lambda t: t.o.mode_changes >= 2)]),
        L("VISUALIZER", "Press PS for the Performance Visualizer - perfect for filming Reels. Press PS again to come back.",
          "V", (cm.PS,), None,
          goals=[G("PS: visualizer", lambda t: "viz" in t.o.views), G("PS: back to the HUD", lambda t: "viz" in t.o.views and t.ui.view == "hud")]),
        L("RECORD", "Press CREATE to start recording, play a few hits, then press CREATE again. You get a WAV + a replay file "
          "(P replays it).", "R", (cm.CREATE,), None,
          goals=[G("CREATE: start", lambda t: t.o.rec_started), G("CREATE: stop + save", lambda t: t.o.rec_saved)]),
        L("YOU'RE READY", "Extras: L3 + R3 together = controller test & calibration. Keyboard: H all controls, P replay, "
          "F11 fullscreen, - / = volume, Backspace silence, C combos, B rumble, O cheat sheet, Esc quit.",
          "A", (C,), None,
          goals=[G("press CROSS to finish", lambda t: C in t.o.pressed, C)]),
    ]


class Tutorial:
    NICE_TIME = 1.3

    def __init__(self, arcade, ui):
        self.arc = arcade
        self.ui = ui
        self.prompt = False          # "Want a tutorial?" on screen
        self.active = False
        self.lessons = _lessons()
        self.i = 0
        self.o: Obs | None = None
        self.nice_t = None           # when the current lesson was completed
        self.exit_hold_t = None
        self.finished = False

    # ------------------------------------------------ flow
    @property
    def lesson(self) -> Lesson:
        return self.lessons[self.i]

    def ask(self) -> None:
        self.prompt = True

    def answer(self, yes: bool) -> None:
        self.prompt = False
        if yes:
            self.start()
        else:
            self.arc.say("No tutorial - press H any time for all controls")

    def start(self) -> None:
        self.lessons = _lessons()
        self.active, self.finished, self.i = True, False, 0
        self._begin()

    def _begin(self) -> None:
        les = self.lesson
        if les.setup:
            les.setup(self)
        self.o = Obs(self.arc, self.ui)
        self.nice_t = None

    def skip(self) -> None:
        if self.active:
            self._next()

    def _next(self) -> None:
        if self.i + 1 >= len(self.lessons):
            self.finish(completed=True)
        else:
            self.i += 1
            self._begin()

    def finish(self, completed: bool = False) -> None:
        """Leave the tutorial and put the app in a clean starting state."""
        self.active = False
        self.finished = completed
        a = self.arc
        if a.rec.active:
            a.toggle_record()
        if a.seq_on:
            a.engine.seq.stop()
        for b in list(a.held_tonal):
            a.release_pad(b)
        a.mode_i = 0
        if a.bank_i != 0:
            a._apply_bank(0)
        self.ui.view = "hud"
        if completed:
            a._emit("ach", "TUTORIAL COMPLETE", "You know every control. Now go wild")
        else:
            a.say("Tutorial closed - press H any time for all controls")

    def escape(self) -> None:
        """Esc: answers 'no' to the prompt, or leaves the tutorial."""
        if self.prompt:
            self.answer(False)
        elif self.active:
            self.finish(completed=False)

    def bank(self, name: str) -> None:
        i = bank_index(name)
        if self.arc.bank_i != i:
            self.arc._apply_bank(i)

    # ------------------------------------------------ input
    def consume(self, e) -> bool:
        """Called for every button event before the game sees it. True = swallowed."""
        if self.prompt:
            if e.down and e.button == cm.CROSS:
                self.answer(True)
            elif e.down and e.button == cm.CIRCLE:
                self.answer(False)
            return True                          # nothing else happens while the question is on screen
        if self.active and e.down and self.o is not None:
            self.o.pressed.add(e.button)
            if e.button in cm.FACE_BUTTONS and abs(self.arc.axes.get("LX", 0)) > 0.3:
                self.o.tuned_hit = True
        return False

    def update(self, axes: dict) -> None:
        if not self.active or self.o is None:
            return
        o, a, now = self.o, self.arc, time.perf_counter()
        for k in cm.AXES:
            o.lo[k] = min(o.lo[k], axes[k])
            o.hi[k] = max(o.hi[k], axes[k])
        st = Obs._state(a, self.ui)
        last = o.last
        if st["bank"] != last["bank"]:
            o.bank_changes += 1
        if st["mode"] != last["mode"]:
            o.mode_changes += 1
        if st["scale"] != last["scale"]:
            o.scale_changes += 1
        if st["root"] != last["root"]:
            o.key_changes += 1
        if st["bpm"] > last["bpm"]:
            o.bpm_up = True
        if st["bpm"] < last["bpm"]:
            o.bpm_down = True
        if st["groove"] != last["groove"] and st["groove"].startswith("RANDOM"):
            o.random += 1
        if st["groove_i"] != last["groove_i"]:
            o.style_changes += 1
        if st["seq"] and not last["seq"]:
            o.seq_started = True
        if st["view"] != last["view"]:
            o.views.append(st["view"])
        if st["rec"] and not last["rec"]:
            o.rec_started = True
        if last["rec"] and not st["rec"]:
            o.rec_saved = True
        if cm.SQUARE in a.held_tonal:
            o.held_square = True
        if a.held_tonal and st["note"] != last["note"]:
            o.retunes += 1
        if st["octave"] != last["octave"] and st["octave"] != 0:
            o.octave_moves += 1
        o.last = st

        # hold L1 + R1 to leave
        held = a.inp.state.held
        if cm.L1 in held and cm.R1 in held:
            self.exit_hold_t = self.exit_hold_t or now
            if now - self.exit_hold_t > 1.5:
                self.exit_hold_t = None
                self.finish(completed=False)
                return
        else:
            self.exit_hold_t = None

        les = self.lesson
        for g in les.goals:
            if not g.done and g.test(self):
                g.done = True
        if self.nice_t is None and all(g.done for g in les.goals):
            self.nice_t = now
        if self.nice_t is not None and now - self.nice_t > self.NICE_TIME:
            self._next()

    @property
    def exit_progress(self) -> float:
        return 0.0 if self.exit_hold_t is None else min(1.0, (time.perf_counter() - self.exit_hold_t) / 1.5)
