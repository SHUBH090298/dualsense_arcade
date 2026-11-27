"""Tutorial: launch prompt, every lesson completed by actually doing it, skip and exit."""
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
from app.arcade import Arcade  # noqa: E402
from app.audio_engine import AudioEngine  # noqa: E402
from app.input_manager import InputEvent, InputManager  # noqa: E402
from app.tutorial import Tutorial  # noqa: E402


class UIStub:
    def __init__(self):
        self.view = "hud"

    def handle_request(self, r):
        if r == cm.VISUAL:
            self.view = "viz" if self.view == "hud" else "hud"


class TutorialBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        pygame.joystick.init()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._dirs = (config.PERFORMANCES_DIR, config.RECORDINGS_DIR)
        config.PERFORMANCES_DIR, config.RECORDINGS_DIR = self.tmp / "p", self.tmp / "r"
        self.eng = AudioEngine(block_size=256)
        self.inp = InputManager()
        self.inp.pads.active = None
        self.arc = Arcade(self.eng, self.inp, dict(config.DEFAULT_SETTINGS))
        self.ui = UIStub()
        self.tut = Tutorial(self.arc, self.ui)
        self.tut.NICE_TIME = 0.0
        self.axes = {k: 0.0 for k in cm.AXES}

    def tearDown(self):
        config.PERFORMANCES_DIR, config.RECORDINGS_DIR = self._dirs

    # same routing as main.py
    def send(self, b, down):
        (self.inp.state.held.add if down else self.inp.state.held.discard)(b)
        e = InputEvent(b, down, "pad", time.perf_counter())
        if not self.tut.consume(e):
            self.arc.handle(e)
        self.frame()

    def frame(self, n=2):
        for _ in range(n):
            self.arc.update(dict(self.axes))
            self.tut.update(self.arc.axes)
            while self.arc.ui_requests:
                r = self.arc.ui_requests.popleft()
                if r == cm.CALIBRATE and self.tut.active:
                    self.tut.skip()
                else:
                    self.ui.handle_request(r)
            self.eng.render(256)

    def tap(self, *bs):
        for b in bs:
            self.send(b, True)
            self.send(b, False)

    def stick(self, **kw):
        self.axes.update(kw)
        self.frame()


class TestPrompt(TutorialBase):
    def test_yes_no_escape(self):
        self.tut.ask()
        self.tap(cm.R1)                                   # ignored while the question is up
        self.assertEqual(self.arc.bank_i, 0)
        self.assertTrue(self.tut.prompt)
        self.tap(cm.CIRCLE)
        self.assertFalse(self.tut.prompt)
        self.assertFalse(self.tut.active)
        self.tut.ask()
        self.tut.escape()
        self.assertFalse(self.tut.prompt or self.tut.active)
        self.tut.ask()
        self.tap(cm.CROSS)
        self.assertTrue(self.tut.active)
        self.assertEqual(self.tut.i, 0)


class TestFullTutorial(TutorialBase):
    def expect(self, i):
        self.assertTrue(self.tut.active, f"tutorial ended early at lesson {self.tut.i}")
        self.assertEqual(self.tut.i, i, f"stuck on '{self.tut.lesson.title}': "
                                        f"{[(g.label, g.done) for g in self.tut.lesson.goals]}")

    def test_every_lesson_by_doing_it(self):
        t = self.tut
        t.start()
        self.expect(0)
        self.tap(cm.CROSS, cm.CIRCLE, cm.SQUARE, cm.TRIANGLE)              # 1 pads
        self.expect(1)
        self.tap(cm.R1, cm.L1)                                              # 2 banks
        self.expect(2)
        self.stick(LX=-0.9)                                                 # 3 drum tuning
        self.stick(LX=0.9)
        self.tap(cm.CROSS)
        self.stick(LX=0.0, LY=-0.9)
        self.stick(LY=0.0)
        self.expect(3)
        self.assertEqual(self.arc.bank.name, "SYNTH ARCADE")
        self.send(cm.SQUARE, True)                                          # 4 scale playground
        for x in (0.2, 0.45, 0.7, 0.95, 0.5):
            self.stick(LX=x)
        self.stick(LY=-0.9)
        self.send(cm.SQUARE, False)
        self.stick(LX=0.0, LY=0.0)
        self.expect(4)
        self.tap(cm.L3)                                                     # 5 scale change
        self.expect(5)
        for kw in ({"RX": -0.9}, {"RX": 0.9}, {"RX": 0.0, "RY": -0.9}, {"RY": 0.9}, {"RY": 0.0}):
            self.stick(**kw)                                                # 6 XY
        self.expect(6)
        self.stick(L2=1.0, R2=1.0)                                          # 7 triggers
        self.stick(L2=0.0, R2=0.0)
        self.expect(7)
        self.assertFalse(self.arc.seq_on)
        self.tap(cm.OPTIONS)                                                # 8 groove
        self.expect(8)
        self.tap(cm.UP, cm.DOWN)                                            # 9 tempo
        self.expect(9)
        self.tap(cm.R3)                                                     # 10 random groove
        self.expect(10)
        self.send(cm.OPTIONS, True)                                         # 11 groove style
        self.tap(cm.RIGHT)
        self.send(cm.OPTIONS, False)
        self.expect(11)
        self.send(cm.OPTIONS, True)                                         # 12 key
        self.tap(cm.UP)
        self.send(cm.OPTIONS, False)
        self.expect(12)
        self.tap(cm.RIGHT, cm.RIGHT)                                        # 13 modes
        self.expect(13)
        self.tap(cm.PS)                                                     # 14 visualizer
        self.assertEqual(self.ui.view, "viz")
        self.tap(cm.PS)
        self.expect(14)
        self.tap(cm.CREATE, cm.CROSS, cm.CIRCLE, cm.CREATE)                 # 15 record
        self.expect(15)
        self.assertEqual(len(list((self.tmp / "p").glob("*.json"))), 1)
        self.tap(cm.CROSS)                                                  # 16 finish
        self.frame(3)
        self.assertFalse(t.active)
        self.assertTrue(t.finished)
        # clean starting state afterwards
        self.assertEqual((self.arc.mode_i, self.arc.bank_i), (0, 0))
        self.assertFalse(self.arc.seq_on)
        self.assertFalse(self.arc.rec.active)
        self.assertEqual(self.ui.view, "hud")


class TestSkipAndExit(TutorialBase):
    def test_l3_r3_skips(self):
        self.tut.start()
        self.inp.state.held |= {cm.L3, cm.R3}
        e = lambda b, d: self.arc.handle(InputEvent(b, d, "pad", time.perf_counter()))  # noqa: E731
        e(cm.L3, True)
        e(cm.R3, True)
        self.inp.state.held -= {cm.L3, cm.R3}
        e(cm.L3, False)
        e(cm.R3, False)
        self.frame()
        self.assertEqual(self.tut.i, 1)
        self.assertTrue(self.tut.active)

    def test_hold_l1_r1_leaves(self):
        self.tut.start()
        self.inp.state.held |= {cm.L1, cm.R1}
        t0 = time.perf_counter()
        while self.tut.active and time.perf_counter() - t0 < 3:
            self.frame(1)
            time.sleep(0.05)
        self.assertFalse(self.tut.active)
        self.assertFalse(self.tut.finished)


if __name__ == "__main__":
    unittest.main()
