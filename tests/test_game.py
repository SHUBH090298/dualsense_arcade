"""Game-logic tests (banks, modes, Scale Playground, combos, routing, recording/replay)
plus the separate audio process. Headless: dummy video + dummy audio."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

from app import config  # noqa: E402
from app import controller_mapping as cm  # noqa: E402
from app.achievements import Gamification  # noqa: E402
from app.arcade import Arcade  # noqa: E402
from app.audio_engine import AudioEngine  # noqa: E402
from app.input_manager import InputEvent, InputManager  # noqa: E402
from app.instruments import BANKS  # noqa: E402
from app.performance_modes import LABELS, MODES, route  # noqa: E402
from app.scale_engine import SCALES  # noqa: E402


def ev(b, down=True, source="key"):
    return InputEvent(b, down, source, time.perf_counter())


class GameBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        pygame.joystick.init()

    def setUp(self):
        self.eng = AudioEngine(block_size=256)          # offline: rendered by hand
        self.inp = InputManager()
        self.inp.pads.active = None                     # ignore any real controller on this machine
        self.settings = dict(config.DEFAULT_SETTINGS)
        self.arc = Arcade(self.eng, self.inp, self.settings)
        self.axes = {k: 0.0 for k in cm.AXES}

    def tap(self, b):
        self.inp.state.held.add(b)
        self.arc.handle(ev(b, True))
        self.inp.state.held.discard(b)
        self.arc.handle(ev(b, False))

    def render(self, blocks=4):
        for _ in range(blocks):
            self.eng.render(256)


class TestBanksAndModes(GameBase):
    def test_bank_cycle_wraps_and_sets_kit(self):
        names = []
        for _ in range(len(BANKS) + 1):
            names.append(self.arc.bank.name)
            self.tap(cm.R1)
        self.assertEqual(names[0], names[-1])
        self.assertEqual(len(set(names)), len(BANKS))
        self.tap(cm.L1)
        self.assertEqual(self.arc.bank.name, BANKS[0].name)

    def test_every_pad_in_every_bank_makes_sound(self):
        for i, bank in enumerate(BANKS):
            self.arc._apply_bank(i)
            for b in cm.FACE_BUTTONS:
                self.eng.panic()
                self.render(8)
                self.arc.handle(ev(b, True))
                self.render(6)
                with self.subTest(bank=bank.name, pad=b):
                    self.assertGreater(float(abs(self.eng.last_block).max()), 0.005)
                self.arc.handle(ev(b, False))

    def test_modes_switch_bank_and_autostart_groove(self):
        self.arc.set_mode([m.name for m in MODES].index("BASS ARCADE"))
        self.assertEqual(self.arc.bank.name, "BASS ARCADE")
        self.arc.set_mode([m.name for m in MODES].index("DJ MODE"))
        self.assertTrue(self.arc.seq_on)

    def test_bpm_limits(self):
        for _ in range(100):
            self.tap(cm.UP)
        self.assertEqual(self.arc.bpm, 180)
        for _ in range(100):
            self.tap(cm.DOWN)
        self.assertEqual(self.arc.bpm, 60)


class TestScalePlaygroundLive(GameBase):
    def test_held_synth_note_follows_the_stick(self):
        self.arc._apply_bank([b.name for b in BANKS].index("BASS ARCADE"))
        self.arc.handle(ev(cm.CROSS, True))            # hold SUB
        self.render(2)
        v = [x for x in self.eng._voices if x.owner == cm.CROSS][0]
        start = v.target.copy()
        self.axes["LX"] = 0.8
        self.arc.update(self.axes)                     # stick moves while the note is held
        self.render(2)
        self.assertNotEqual(float(v.target[0]), float(start[0]))
        self.assertIn(int(v.target[0]) % 12, {(57 + i) % 12 for i in SCALES["MINOR PENTATONIC"]})
        self.arc.handle(ev(cm.CROSS, False))
        self.render(2)
        self.assertIsNotNone(v.rel_t, "releasing the button releases the note")


class TestCombos(GameBase):
    def test_l3_r3_opens_calibration_once_and_fires_nothing_else(self):
        groove, scale = self.arc.groove_name, self.arc.scale.scale
        self.inp.state.held |= {cm.L3, cm.R3}           # both clicks arrive in the same poll
        self.arc.handle(ev(cm.L3, True))
        self.arc.handle(ev(cm.R3, True))
        self.inp.state.held -= {cm.L3, cm.R3}
        self.arc.handle(ev(cm.L3, False))
        self.arc.handle(ev(cm.R3, False))
        self.assertEqual(list(self.arc.ui_requests), [cm.CALIBRATE])
        self.assertEqual(self.arc.groove_name, groove)
        self.assertEqual(self.arc.scale.scale, scale)

    def test_single_clicks(self):
        self.tap(cm.L3)
        self.assertNotEqual(self.arc.scale.scale, "MINOR PENTATONIC")
        self.tap(cm.R3)
        self.assertTrue(self.arc.groove_name.startswith("RANDOM"))
        self.assertTrue(self.arc.seq_on)

    def test_options_tap_vs_options_combo(self):
        self.tap(cm.OPTIONS)
        self.assertTrue(self.arc.seq_on)
        g = self.arc.groove_i
        self.arc.handle(ev(cm.OPTIONS, True))
        self.arc.handle(ev(cm.RIGHT, True))             # OPTIONS + right = next groove, not next mode
        self.arc.handle(ev(cm.OPTIONS, False))
        self.assertEqual(self.arc.groove_i, g + 1)
        self.assertEqual(self.arc.mode_i, 0)
        self.assertTrue(self.arc.seq_on, "a combo must not toggle the groove")


class TestRouting(unittest.TestCase):
    def test_all_maps_bounded_and_neutral(self):
        for name in LABELS:
            p, v, _ = route({k: 0.0 for k in cm.AXES}, name)
            self.assertEqual(p.get("filter", 0.0), 0.0, name)
            self.assertEqual(p.get("delay", 0.0), 0.0, name)
            for rx in (-1, 1):
                for ry in (-1, 1):
                    p, v, _ = route({"LX": 0, "LY": 0, "RX": rx, "RY": ry, "L2": 1, "R2": 1}, name)
                    self.assertLessEqual(p.get("feedback", 0), 0.85, name)
                    for val in list(p.values()) + list(v.values()):
                        self.assertLessEqual(abs(val), 1.0, (name, p, v))


class TestAchievements(unittest.TestCase):
    def test_combo_and_unlocks(self):
        g = Gamification(True)
        got = []
        for i in range(40):
            got += g.on_hit(i * 0.25, "DRUM ARCADE")
        titles = [t for t, _ in got]
        self.assertIn("PLAYER ONE READY", titles)
        self.assertIn("RHYTHM DETECTED", titles)
        self.assertIn("BEAT MACHINE", titles)
        self.assertEqual(len(titles), len(set(titles)), "each achievement fires once")
        g.on_frame(100.0, 0, 0)
        self.assertEqual(g.combo, 0)

    def test_disabled_is_silent(self):
        g = Gamification(False)
        self.assertEqual(g.on_hit(0, "DRUM ARCADE"), [])


class TestRecordReplay(GameBase):
    def test_roundtrip(self):
        tmp = Path(tempfile.mkdtemp())
        old_p, old_r = config.PERFORMANCES_DIR, config.RECORDINGS_DIR
        config.PERFORMANCES_DIR, config.RECORDINGS_DIR = tmp / "perf", tmp / "rec"
        try:
            self.eng.ok = True                          # let the WAV writer run on the offline engine
            self.arc.toggle_record()
            for b in (cm.R1, cm.CROSS, cm.CIRCLE, cm.UP):
                self.tap(b)
                self.render(20)
            self.arc.toggle_record()
            self.arc.wav.engine.record_stop()
            perf = sorted((tmp / "perf").glob("*.json"))
            wav = sorted((tmp / "rec").glob("*.wav"))
            self.assertEqual(len(perf), 1)
            self.assertEqual(len(wav), 1)
            data = json.loads(perf[0].read_text())
            btns = [e["b"] for e in data["events"] if e["k"] == "btn" and e["d"]]
            self.assertEqual(btns, [cm.R1, cm.CROSS, cm.CIRCLE, cm.UP])
            self.assertGreater(wav[0].stat().st_size, 44 + 1000)
            # replay from a different state reproduces the bank / BPM changes
            self.arc._apply_bank(4)
            self.arc.set_bpm(150)
            self.arc.start_replay(perf[0])
            self.assertEqual(self.arc.bank.name, BANKS[0].name)
            t0 = time.perf_counter()
            while self.arc.replay.active and time.perf_counter() - t0 < 5:
                self.arc.update(self.axes)
                time.sleep(0.01)
            self.assertEqual(self.arc.bank.name, BANKS[1].name)
            self.assertEqual(self.arc.bpm, 102)
            self.assertFalse(self.arc.rec.active, "a replay must never start a recording")
        finally:
            config.PERFORMANCES_DIR, config.RECORDINGS_DIR = old_p, old_r


class TestAudioProcess(unittest.TestCase):
    def test_proxy_end_to_end(self):
        from app.audio_process import EngineProxy
        from app.beat_patterns import PRESETS

        e = EngineProxy(volume=0.0)
        try:
            self.assertTrue(e.wait_ready(30), e.error)
            e.set_kit({role: (None, g, name) for role, (name, g) in BANKS[0].kit.items()})
            e.trigger("kick")
            e.note_on("CROSS", BANKS[4].pads[cm.CROSS].patch, [45])
            e.seq.set_pattern(PRESETS[1])
            e.bpm = 140.0
            e.seq.start()
            tmp = Path(tempfile.mkdtemp()) / "t.wav"
            e.record_start(tmp)
            time.sleep(0.8)
            self.assertGreater(e.active_voices, 0)
            self.assertTrue(e.seq.running)
            self.assertGreaterEqual(e.seq.step, 0)
            self.assertGreater(e.record_seconds, 0.3)
            self.assertTrue(any(r == "kick" for r, _ in list(e.hits)))
            self.assertIs(e.seq.pattern, PRESETS[1])
            snap = e.snapshot()
            self.assertEqual(snap["errors"], 0)
            e.record_stop()
            time.sleep(0.3)
            self.assertGreater(tmp.stat().st_size, 44 + 48000)
        finally:
            e.stop()
        self.assertFalse(e.alive, "audio process must exit on stop")


if __name__ == "__main__":
    unittest.main()
