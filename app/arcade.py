"""The game logic: turns logical button events + stick positions into music.

Owns the musical state (bank, mode, BPM, scale, groove), talks to the audio
engine, records/replays performances and emits visual events for the UI.
Rendering lives in ui.py; this module never draws.
"""
from __future__ import annotations

import math
import random
import time
from collections import deque
from dataclasses import dataclass

from . import config
from . import controller_mapping as cm
from . import sound_generator as sg
from .achievements import Gamification
from .beat_patterns import PRESETS, Pattern
from .instruments import BANKS, bank_index
from .performance_modes import LABELS, MODES, fx_map, route
from .random_groove import STYLE_NAMES, generate
from .recording import EventRecorder, Replayer, WavRecorder, latest_performance, stamp
from .scale_engine import ScaleEngine, note_name

BPM_MIN, BPM_MAX = 60, 180
# buttons that are part of a performance (recorded + replayed); everything else is app control
MUSICAL = set(cm.FACE_BUTTONS) | {cm.L1, cm.R1, cm.L3, cm.R3, cm.UP, cm.DOWN, cm.LEFT, cm.RIGHT, cm.OPTIONS,
                                  cm.SEQ_TOGGLE, cm.RANDOM_GROOVE, cm.GROOVE_PREV, cm.GROOVE_NEXT, cm.SCALE_NEXT,
                                  cm.KEY_DOWN, cm.KEY_UP}
STYLE_OF_PRESET = {"HIP-HOP": "boom bap", "HOUSE": "house", "TECHNO": "techno", "TRAP": "trap", "FUNK": "funk"}


@dataclass
class VisualEvent:
    kind: str           # hit | release | bank | mode | groove | scale | ach | rec | info | replay
    a: object = None
    b: object = None
    c: object = None
    t: float = 0.0


class Arcade:
    def __init__(self, engine, inp, settings: dict):
        self.engine = engine
        self.inp = inp
        self.settings = settings
        self.bank_i = 0
        self.mode_i = 0
        self.bpm = 100
        self.scale = ScaleEngine()
        self.groove_i = 0
        self.groove_name = PRESETS[0].name
        self.events: deque[VisualEvent] = deque(maxlen=256)
        self.held_tonal: dict[str, object] = {}   # button -> PadDef with a synth patch
        self.last_notes: dict[str, list] = {}     # button -> note names last played (for labels)
        self.game = Gamification(settings.get("gamification", True))
        self.rec = EventRecorder()
        self.wav = WavRecorder(engine)
        self.replay = Replayer()
        self.replay_axes = None
        self.options_down = False
        self.options_combo = False
        self.combo_sticks: set = set()
        self.repeat_t = 0.0
        self.axes = {k: 0.0 for k in cm.AXES}
        self.fx_show = {}
        self.chaos_rng = random.Random(7)
        self.toast = ""          # short status text for the UI
        self.toast_t = 0.0
        self.ui_requests: deque = deque()   # actions the UI must handle (fullscreen, help, ...)
        engine.bpm = self.bpm
        engine.seq.set_pattern(PRESETS[0])
        self._apply_bank(0, announce=False)

    # ------------------------------------------------ properties for the UI
    @property
    def bank(self):
        return BANKS[self.bank_i]

    @property
    def mode(self):
        return MODES[self.mode_i]

    @property
    def fx_map(self) -> str:
        return fx_map(self.mode, self.bank.rs_map)

    @property
    def fx_labels(self):
        return LABELS[self.fx_map]

    @property
    def seq_on(self) -> bool:
        return self.engine.seq.is_on

    def _data(self, name: str):
        """Sample array for an in-process engine; the audio process has its own copy."""
        return None if self.engine.remote else sg.get(name)

    def say(self, text: str) -> None:
        self.toast, self.toast_t = text, time.perf_counter()

    def _emit(self, kind, a=None, b=None, c=None) -> None:
        self.events.append(VisualEvent(kind, a, b, c, time.perf_counter()))

    def _achieve(self, msgs) -> None:
        for title, sub in msgs:
            self._emit("ach", title, sub)

    # ------------------------------------------------ state changes
    def _apply_bank(self, i: int, announce: bool = True, banner: bool = True) -> None:
        old = self.bank
        self.bank_i = i % len(BANKS)
        new = self.bank
        if old.ambience and (old is not new or not announce):
            self.engine.stop_loop(old.ambience[0])
        if new.ambience:
            self.engine.start_loop(new.ambience[0], self._data(new.ambience[0]), new.ambience[1])
        self.engine.set_kit({role: (self._data(s), g, s) for role, (s, g) in new.kit.items()})
        self.inp.pads.set_light(new.color)
        if announce:
            if banner:
                self._emit("bank", new.name, new.color, new.blurb)
            self._achieve(self.game.on_event("bank", new.name))
            self.rec.add("state", bank=new.name)

    def set_mode(self, i: int) -> None:
        self.mode_i = i % len(MODES)
        m = self.mode
        if m.bank:
            self._apply_bank(bank_index(m.bank), banner=False)   # the mode banner says it all
        if m.autostart and not self.seq_on:
            self.engine.seq.start()
        self._emit("mode", m.name, m.color, m.hint)
        self._achieve(self.game.on_event("mode", m.name))

    def set_bpm(self, bpm: int) -> None:
        self.bpm = max(BPM_MIN, min(BPM_MAX, int(bpm)))
        self.engine.bpm = float(self.bpm)

    def set_groove(self, i: int) -> None:
        self.groove_i = i % len(PRESETS)
        p = PRESETS[self.groove_i]
        self._use_pattern(p)

    def _use_pattern(self, p: Pattern) -> None:
        self.engine.seq.set_pattern(p)
        self.groove_name = p.name
        self._emit("groove", p.name)
        self.rec.add("pattern", p=p.to_dict())

    def random_groove(self) -> None:
        style = STYLE_OF_PRESET.get(PRESETS[self.groove_i].name, None)
        if self.groove_name.startswith("RANDOM"):
            style = self.chaos_rng.choice(STYLE_NAMES)    # repeated presses: surprise me
        p = generate(style, seed=random.randrange(1_000_000))
        self._use_pattern(p)
        if not self.seq_on:
            self.engine.seq.start()
        self._achieve(self.game.on_event("random_groove"))

    def toggle_seq(self) -> None:
        self.engine.seq.toggle()
        self._emit("info", "GROOVE " + ("ON" if self.seq_on else "OFF"))

    def snapshot_state(self) -> dict:
        return {"bank": self.bank.name, "mode": self.mode.name, "bpm": self.bpm, "root": self.scale.root,
                "scale": self.scale.scale, "seq_on": self.seq_on,
                "pattern": self.engine.seq.pattern.to_dict()}

    def restore_state(self, s: dict) -> None:
        self.mode_i = [m.name for m in MODES].index(s["mode"])
        self._apply_bank(bank_index(s["bank"]))
        self.set_bpm(s["bpm"])
        self.scale.root, self.scale.scale = s["root"], s["scale"]
        self.engine.seq.set_pattern(Pattern.from_dict(s["pattern"]), immediate=True)
        self.groove_name = s["pattern"]["name"]
        (self.engine.seq.start if s["seq_on"] else self.engine.seq.stop)()

    # ------------------------------------------------ recording
    def toggle_record(self) -> None:
        if self.rec.active:
            name = self._rec_name
            perf = self.rec.stop(config.PERFORMANCES_DIR / f"{name}.json")
            wav = self.wav.stop()
            self._emit("rec", False, f"SAVED {perf.stem}", wav)
            self.say(f"Saved {wav.name if wav else ''} + {perf.name}")
        else:
            if self.replay.active:
                self.replay.stop()
            self._rec_name = f"dualbeat_{stamp()}"
            self.rec.start(self.snapshot_state())
            if self.engine.ok:
                self.wav.start(config.RECORDINGS_DIR / f"{self._rec_name}.wav")
            self._emit("rec", True, "RECORDING")

    def start_replay(self, path=None) -> None:
        if self.rec.active:
            return
        path = path or latest_performance()
        if not path:
            self.say("Nothing recorded yet - press CREATE (or R) to record")
            return
        data = self.replay.load(path)
        self.engine.panic()
        self.restore_state(data["initial"])
        self.replay.start()
        self._emit("replay", True, path.stem)

    def stop_replay(self) -> None:
        if self.replay.active:
            self.replay.stop()
            self.replay_axes = None
            for b in list(self.held_tonal):
                self.engine.note_off(b)
            self.held_tonal.clear()
            self._emit("replay", False, "")

    # ------------------------------------------------ input
    def handle(self, e) -> None:
        """Process one logical button event (from pad, keyboard or replay)."""
        b, down = e.button, e.down
        if e.source == "replay" and b not in MUSICAL:
            return                          # a replay never records, replays or changes the view
        if e.source != "replay" and b in MUSICAL:
            self.rec.add("btn", b=b, d=down)

        if b in cm.FACE_BUTTONS:
            (self.press_pad if down else self.release_pad)(b)
            return
        if b == cm.OPTIONS:
            if down:
                self.options_down, self.options_combo = True, False
            else:
                self.options_down = False
                if not self.options_combo:
                    self.toggle_seq()
            return
        if b in (cm.L3, cm.R3):
            other = cm.R3 if b == cm.L3 else cm.L3
            if down:
                if other in self.inp.state.held and not self.combo_sticks:
                    self.combo_sticks = {cm.L3, cm.R3}   # fire once, even if both clicks arrive together
                    self.ui_requests.append(cm.CALIBRATE)
                return
            if b in self.combo_sticks:
                self.combo_sticks.discard(b)             # swallow both releases of the combo
                return
            if b == cm.R3:
                self.random_groove()
            else:
                self.scale.next_scale()
                self._emit("scale", self.scale.key_name)
            return
        if not down:
            return

        if self.options_down and b in (cm.LEFT, cm.RIGHT, cm.UP, cm.DOWN):
            self.options_combo = True
            if b in (cm.LEFT, cm.RIGHT):
                self.set_groove(self.groove_i + (1 if b == cm.RIGHT else -1))
            else:
                self.scale.transpose(1 if b == cm.UP else -1)
                self._emit("scale", self.scale.key_name)
            return

        if b == cm.L1:
            self._apply_bank(self.bank_i - 1)
        elif b == cm.R1:
            self._apply_bank(self.bank_i + 1)
        elif b in (cm.UP, cm.DOWN):
            self.set_bpm(self.bpm + (2 if b == cm.UP else -2))
            self.repeat_t = time.perf_counter() + 0.45
        elif b in (cm.LEFT, cm.RIGHT):
            self.set_mode(self.mode_i + (1 if b == cm.RIGHT else -1))
        elif b in (cm.L3, cm.R3):
            pass   # stick clicks act on release (see below) so L3+R3 can be a clean combo
        elif b == cm.SEQ_TOGGLE:
            self.toggle_seq()
        elif b == cm.RANDOM_GROOVE:
            self.random_groove()
        elif b in (cm.GROOVE_PREV, cm.GROOVE_NEXT):
            self.set_groove(self.groove_i + (1 if b == cm.GROOVE_NEXT else -1))
        elif b == cm.SCALE_NEXT:
            self.scale.next_scale()
            self._emit("scale", self.scale.key_name)
        elif b in (cm.KEY_DOWN, cm.KEY_UP):
            self.scale.transpose(1 if b == cm.KEY_UP else -1)
            self._emit("scale", self.scale.key_name)
        elif b in (cm.CREATE, cm.RECORD):
            self.toggle_record()
        elif b == cm.REPLAY:
            self.stop_replay() if self.replay.active else self.start_replay()
        elif b == cm.VOL_UP:
            self.engine.master_volume = min(1.0, round(self.engine.master_volume + 0.05, 2))
            self.settings["volume"] = self.engine.master_volume
            self.say(f"Volume {int(self.engine.master_volume * 100)}%")
        elif b == cm.VOL_DOWN:
            self.engine.master_volume = max(0.0, round(self.engine.master_volume - 0.05, 2))
            self.settings["volume"] = self.engine.master_volume
            self.say(f"Volume {int(self.engine.master_volume * 100)}%")
        elif b == cm.PANIC:
            self.engine.panic()
            self.held_tonal.clear()
            self.say("Silenced")
        elif b == cm.GAMIFY:
            self.game.enabled = self.settings["gamification"] = not self.game.enabled
            self.say("Combos & achievements " + ("ON" if self.game.enabled else "OFF"))
        elif b == cm.HAPTICS:
            self.settings["haptics"] = not self.settings.get("haptics", False)
            self.say("Controller rumble on kicks " + ("ON" if self.settings["haptics"] else "OFF"))
        elif b in (cm.PS, cm.VISUAL, cm.CALIBRATE, cm.HELP, cm.FULLSCREEN, cm.ONBOARD):
            self.ui_requests.append(cm.VISUAL if b == cm.PS else b)

    # ------------------------------------------------ playing
    def _pad_notes(self, pad) -> list:
        p = pad.patch
        return self.scale.notes(p.chord, p.octave, p.lo, p.hi)

    def press_pad(self, b: str) -> None:
        pad = self.bank.pads.get(b)
        if pad is None:
            return
        now = time.perf_counter()
        chaos = self.mode.chaos
        pan = pad.pan + (self.chaos_rng.uniform(-0.6, 0.6) if chaos else 0.0)
        note_label = None
        if pad.kind == "synth":
            notes = self._pad_notes(pad)
            self.engine.note_on(b, pad.patch, notes, 1.0, pan)
            self.held_tonal[b] = pad
            names = [note_name(m) for m in notes]
            self.last_notes[b] = names
            note_label = names[0]
        else:
            name = pad.sound
            if pad.variants:
                name = self.chaos_rng.choice(pad.variants)
            rate, decay = 1.0, 1.0
            if not self.bank.tonal:
                rate = self.scale.drum_tune()
                decay = 1.0 - 0.7 * max(0.0, -self.axes["LY"])   # stick up = tight
            if chaos or pad.variants:
                semis = self.scale.degree_to_midi(self.chaos_rng.randint(-3, 4)) - self.scale.root
                rate *= 2 ** (semis / 12)
            self.engine.trigger(name, self._data(name), pad.gain, pan, pad.chokes, rate, decay)
            if rate != 1.0:
                st = round(12 * math.log2(rate))
                self.last_notes[b] = [f"{st:+d} st" if st else ""]
            else:
                self.last_notes[b] = []
            if chaos and self.chaos_rng.random() < 0.12:     # random beat-repeat burst
                self._glitch_until = now + 0.12
        if pad.fx == "kick" and self.settings.get("haptics"):
            self.inp.pads.rumble(0.55, 0.15, 60)
        self._emit("hit", b, pad, note_label)
        self._achieve(self.game.on_hit(now, self.mode.name, self.grid_error_ms(now),
                                       note_label if pad.kind == "synth" else None))

    def grid_error_ms(self, now: float):
        """How far a hit landed from the groove's nearest 1/16 step (None if the groove is off)."""
        seq, eng = self.engine.seq, self.engine
        if not seq.running or not eng.ok:
            return None
        audio_now = eng.sample_clock + (now - eng._last_cb_t) * config.SAMPLE_RATE
        sl = seq.step_len()
        phase = ((audio_now - (seq.next_time - sl)) / sl) % 1.0
        return min(phase, 1.0 - phase) * sl / config.SAMPLE_RATE * 1000

    def release_pad(self, b: str) -> None:
        if b in self.held_tonal:
            self.engine.note_off(b)
            del self.held_tonal[b]
        self._emit("release", b)

    # ------------------------------------------------ per-frame
    _glitch_until = 0.0

    def update(self, live_axes: dict) -> None:
        now = time.perf_counter()
        # replay drives events and sticks
        if self.replay.active:
            for ev in self.replay.due():
                k = ev["k"]
                if k == "btn":
                    from .input_manager import InputEvent
                    self.handle(InputEvent(ev["b"], ev["d"], "replay", now))
                elif k == "axes":
                    self.replay_axes = ev["v"]
                elif k == "pattern":
                    p = Pattern.from_dict(ev["p"])
                    self.engine.seq.set_pattern(p)
                    self.groove_name = p.name
            if not self.replay.active:
                self.stop_replay()
        axes = self.replay_axes if (self.replay.active and self.replay_axes) else live_axes
        self.axes = axes
        self.rec.axes(axes)

        # BPM auto-repeat while the D-pad is held
        held = self.inp.state.held
        if now > self.repeat_t and self.repeat_t and not self.options_down:
            if cm.UP in held:
                self.set_bpm(self.bpm + 2)
                self.repeat_t = now + 0.09
            elif cm.DOWN in held:
                self.set_bpm(self.bpm - 2)
                self.repeat_t = now + 0.09
            else:
                self.repeat_t = 0.0

        # Scale Playground: retune held synth notes when the stick lands on a new note
        if self.scale.update(axes["LX"], axes["LY"]):
            for b, pad in self.held_tonal.items():
                notes = self._pad_notes(pad)
                self.engine.retune(b, notes)
                self.last_notes[b] = [note_name(m) for m in notes]
            if self.held_tonal or self.bank.tonal:
                self._emit("note", note_name(self.scale.notes()[0]))

        params, vmod, show = route(axes, self.fx_map)
        if now < self._glitch_until:
            params["stutter"] = 1.0
        self.engine.params = params
        self.engine.voice_mod.update(vmod)
        self.fx_show = show
        self._achieve(self.game.on_frame(now, axes["L2"], axes["R2"]))
        if self.wav.active and self.wav.seconds >= WavRecorder.MAX_SECONDS:
            self.toggle_record()
