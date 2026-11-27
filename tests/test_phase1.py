"""Offline tests: no sound card, no controller, no window needed."""
import os
import time
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import numpy as np  # noqa: E402

from app import config, controller_mapping as cm, sound_generator as sg  # noqa: E402
from app.audio_engine import AudioEngine  # noqa: E402
from app.controller import identify, radial_deadzone, trigger_deadzone  # noqa: E402
from app.instruments import BANKS  # noqa: E402

CLASSIC = BANKS[0].pads


class Kit:
    """Tiny helper: play a bank's sample pads straight into an engine."""

    def __init__(self, pads):
        self.pads = pads

    def play(self, eng, b):
        p = self.pads[b]
        eng.trigger(p.sound, sg.get(p.sound), p.gain, p.pan, p.chokes)


class TestSounds(unittest.TestCase):
    def test_all_sounds_clean(self):
        for name in sg.GENERATORS:
            s = sg.get(name)
            with self.subTest(name=name):
                self.assertEqual(s.dtype, np.float32)
                self.assertTrue(np.all(np.isfinite(s)))
                self.assertLessEqual(float(np.max(np.abs(s))), 1.0)
                self.assertGreater(float(np.max(np.abs(s))), 0.3, "too quiet")
                if name != "vinyl":   # vinyl is a seamless loop, not a one-shot
                    self.assertLess(abs(float(s[-1])), 1e-3, "tail would click")
                    self.assertLess(len(s), 2 * config.SAMPLE_RATE, "one-shots should be < 2 s")

    def test_cache_returns_same_object(self):
        self.assertIs(sg.get("kick"), sg.get("kick"))
        self.assertFalse(sg.get("kick").flags.writeable)

    def test_synthesis_is_fast(self):
        sg._cache.clear()
        t = time.perf_counter()
        sg.preload()
        self.assertLess(time.perf_counter() - t, 1.0)


class TestMixer(unittest.TestCase):
    def setUp(self):
        self.eng = AudioEngine(block_size=256)  # never started: render() runs offline
        self.kit = Kit(CLASSIC)

    def render(self, blocks):
        return np.concatenate([self.eng.render(256) for _ in range(blocks)])

    def test_single_hit_is_audible(self):
        self.kit.play(self.eng, cm.CROSS)
        out = self.render(20)
        self.assertGreater(np.max(np.abs(out)), 0.3)

    def test_button_mashing_never_clips(self):
        # 200 presses of every pad in one block = worst-case mashing
        for _ in range(200):
            for b in cm.FACE_BUTTONS:
                self.kit.play(self.eng, b)
        out = self.render(200)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertLessEqual(float(np.max(np.abs(out))), 1.0)
        self.assertLessEqual(self.eng.active_voices, config.MAX_VOICES)

    def test_per_sound_cap(self):
        for _ in range(20):
            self.kit.play(self.eng, cm.CROSS)
        self.render(1)
        self.render(2)  # let steal fades (96 samples) finish
        self.assertLessEqual(self.eng.active_voices, config.MAX_VOICES_PER_SOUND)

    def test_closed_hat_chokes_open_hat(self):
        self.kit.play(self.eng, cm.TRIANGLE)
        self.render(2)
        self.kit.play(self.eng, cm.SQUARE)
        self.render(2)
        names = [v.name for v in self.eng._voices]
        self.assertNotIn("hat_open", names)
        self.assertIn("hat_closed", names)

    def test_voices_end(self):
        self.kit.play(self.eng, cm.TRIANGLE)
        self.render(int(config.SAMPLE_RATE / 256) + 2)  # > 1 second
        self.assertEqual(self.eng.active_voices, 0)

    def test_render_is_fast_enough_for_realtime(self):
        for b in cm.FACE_BUTTONS * 6:
            self.kit.play(self.eng, b)
        t = time.perf_counter()
        self.render(100)
        per_block_ms = (time.perf_counter() - t) * 1000 / 100
        budget = 1000 * 256 / config.SAMPLE_RATE
        self.assertLess(per_block_ms, budget * 0.25, f"{per_block_ms:.3f} ms per block")

    def test_panic_silences(self):
        for b in cm.FACE_BUTTONS:
            self.kit.play(self.eng, b)
        self.render(1)
        self.eng.panic()
        self.render(3)
        self.assertEqual(self.eng.active_voices, 0)


class TestOutputChoice(unittest.TestCase):
    DEVS = ["Tiger Lake-H HD Audio Controller HDMI / DisplayPort 1 Output",
            "Tiger Lake-H HD Audio Controller Speaker + Headphones",
            "DualSense Wireless Controller Analog Surround 4.0"]

    def test_avoids_controller_when_it_is_default(self):
        from app.audio_engine import choose_output
        dev, _ = choose_output(None, self.DEVS[2], self.DEVS)
        self.assertEqual(dev, self.DEVS[1])  # laptop speakers, not HDMI, not the pad

    def test_keeps_normal_default(self):
        from app.audio_engine import choose_output
        self.assertIsNone(choose_output(None, self.DEVS[1], self.DEVS)[0])

    def test_explicit_request_wins(self):
        from app.audio_engine import choose_output
        self.assertEqual(choose_output("dualsense", self.DEVS[1], self.DEVS)[0], self.DEVS[2])
        self.assertIsNone(choose_output("nonexistent", self.DEVS[1], self.DEVS)[0])


class TestInput(unittest.TestCase):
    def test_deadzone(self):
        self.assertEqual(radial_deadzone(0.05, 0.05), (0.0, 0.0))
        x, y = radial_deadzone(1.0, 0.0)
        self.assertAlmostEqual(x, 1.0)
        x, _ = radial_deadzone(0.5, 0.0)
        self.assertTrue(0.3 < x < 0.5)
        self.assertEqual(trigger_deadzone(0.02), 0.0)
        self.assertAlmostEqual(trigger_deadzone(1.0), 1.0)

    def test_face_buttons_mapped_everywhere(self):
        sdl = set(cm.SDL_BUTTONS.values())
        keys = set(cm.KEYBOARD.values())
        raw = set(cm.DEFAULT_RAW["buttons"].values())
        for b in cm.FACE_BUTTONS:
            self.assertIn(b, sdl)
            self.assertIn(b, keys)
            self.assertIn(b, raw)
            self.assertIn(b, CLASSIC)

    def test_identify_dualsense(self):
        self.assertEqual(identify("whatever", "030000004c050000e60c000011810000"), "DualSense")
        self.assertEqual(identify("Sony Interactive Entertainment DualSense Wireless Controller", "0" * 32), "DualSense")
        self.assertEqual(identify("Xbox Controller", "030000005e0400008e02000000000000"), "")


if __name__ == "__main__":
    unittest.main()
