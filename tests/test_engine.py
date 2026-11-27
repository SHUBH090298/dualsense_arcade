"""Phase 3-6 tests: DSP correctness, effect safety, synth voices, sequencer timing,
random grooves, scale playground. Offline, no hardware."""
import os
import time
import unittest

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import numpy as np  # noqa: E402

from app import config  # noqa: E402
from app import controller_mapping as cm  # noqa: E402
from app import random_groove  # noqa: E402
from app.audio_engine import AudioEngine  # noqa: E402
from app.beat_patterns import PRESETS  # noqa: E402
from app.effects import Biquad, MasterFX, hp_coeffs, lp_coeffs  # noqa: E402
from app.instruments import BANKS, preload_all  # noqa: E402
from app import sound_generator as sg  # noqa: E402
from app.scale_engine import SCALES, ScaleEngine  # noqa: E402
from app.voices import SynthVoice  # noqa: E402

SR = config.SAMPLE_RATE
rng = np.random.default_rng(0)


def ref_biquad(x, c):
    b0, b1, b2, a1, a2 = c
    y = np.zeros_like(x)
    x1 = x2 = y1 = y2 = 0.0
    for i, v in enumerate(x):
        o = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, o
        y[i] = o
    return y


class TestBiquad(unittest.TestCase):
    def test_matches_reference_across_blocks(self):
        x = rng.uniform(-1, 1, 3000)
        for c in (lp_coeffs(800, 0.7), lp_coeffs(150, 4.0), hp_coeffs(2000, 0.8), lp_coeffs(5000, 0.3)):
            ref = ref_biquad(x, c)
            bq = Biquad(1)
            out, pos = [], 0
            for n in (256, 1, 2, 100, 256, 37, 256) * 6:
                if pos >= len(x):
                    break
                out.append(bq.process(x[pos:pos + n], c))
                pos += n
            got = np.concatenate(out)
            self.assertLess(np.max(np.abs(got - ref[:len(got)])), 1e-4, c)

    def test_stereo(self):
        x = rng.uniform(-1, 1, (512, 2))
        c = lp_coeffs(1000, 1.0)
        y = Biquad(2).process(x, c)
        self.assertLess(np.max(np.abs(y[:, 1] - ref_biquad(x[:, 1], c))), 1e-4)


class TestEffectsSafety(unittest.TestCase):
    def test_max_everything_stays_bounded_and_decays(self):
        fx = MasterFX()
        p = {"filter": -0.9, "reso": 1, "mod": 1, "drive": 1, "crush": 1, "delay": 1, "feedback": 1, "reverb": 1}
        peak = 0.0
        for i in range(int(10 * SR / 256)):
            x = rng.uniform(-0.8, 0.8, (256, 2)).astype(np.float32)
            p["filter"] = np.sin(i / 50)     # sweep both ways
            p["stutter"] = 1.0 if (i // 40) % 2 else 0.0
            y = fx.process(x, p, 140)
            self.assertTrue(np.all(np.isfinite(y)))
            peak = max(peak, float(np.max(np.abs(y))))
        self.assertLess(peak, 6.0, "effects must not explode before the limiter")
        # silence in, tails must die away (no runaway feedback)
        for _ in range(int(12 * SR / 256)):
            y = fx.process(np.zeros((256, 2), np.float32), {"feedback": 1.0}, 140)
        self.assertLess(float(np.max(np.abs(y))), 0.05)

    def test_neutral_is_transparent(self):
        fx = MasterFX()
        x = rng.uniform(-0.5, 0.5, (256, 2)).astype(np.float32)
        y = fx.process(x, {}, 120)
        self.assertLess(float(np.max(np.abs(y - x))), 1e-5)


class TestSynth(unittest.TestCase):
    def freq(self, sig):
        z = np.where(np.diff(np.signbit(sig)))[0]
        return SR / (2 * np.mean(np.diff(z)))

    def test_glide_to_new_note_and_release(self):
        from app.voices import Osc, Patch
        p = Patch("t", (Osc("sine"),), attack=0.002, sustain=1.0, cutoff=20000, glide=0.02, keytrack=0)
        v = SynthVoice(p, [57])            # A3 = 220 Hz
        a = np.concatenate([v.render(256)[0] for _ in range(40)])
        self.assertAlmostEqual(self.freq(a[4000:]), 220, delta=3)
        v.retune([69])                     # A4 while still sounding
        b = np.concatenate([v.render(256)[0] for _ in range(40)])
        self.assertAlmostEqual(self.freq(b[6000:]), 440, delta=5)
        v.release()
        alive = True
        for _ in range(400):
            _, alive = v.render(256)
            if not alive:
                break
        self.assertFalse(alive)

    def test_all_patches_clean(self):
        for bank in BANKS:
            for pad in bank.pads.values():
                if pad.patch:
                    v = SynthVoice(pad.patch, [60, 64, 67][:len(pad.patch.chord)])
                    v.mod = {"cutoff": 1.0, "reso": 1.0, "wobble": 1.0, "vibrato": 1.0, "bpm": 120}
                    out = np.concatenate([v.render(256)[0] for _ in range(80)])
                    with self.subTest(patch=pad.patch.name):
                        self.assertTrue(np.all(np.isfinite(out)))
                        self.assertLess(float(np.max(np.abs(out))), 2.5)
                        self.assertGreater(float(np.max(np.abs(out))), 0.02)


class TestSequencer(unittest.TestCase):
    def test_sample_accurate_steps(self):
        e = AudioEngine(block_size=256)
        e.bpm = 120.0                                   # 1/16 = 6000 samples
        e.set_kit({"kick": (sg.get("kick"), 1.0, "kick")})
        from app.beat_patterns import parse
        e.seq.set_pattern(parse("t", "t", 0.0, {"kick": "X...X...X...X..."}))
        e.seq.start()
        for _ in range(400):
            e.render(256)
        # step events carry their exact sample times
        times = [t for t, s, roles in e.seq.events if "kick" in roles]
        self.assertGreaterEqual(len(times), 5)
        self.assertTrue(all(d == 24000 for d in np.diff(times)), np.diff(times))

    def test_swing_and_bar_swap(self):
        e = AudioEngine(block_size=256)
        e.bpm = 100.0
        e.set_kit({r: (sg.get("kick"), 1.0, r) for r in ("kick", "snare", "chh", "ohh", "perc")})
        e.seq.set_pattern(PRESETS[0])     # hip-hop, swing 0.14
        e.seq.start()
        for _ in range(60):
            e.render(256)
        ev = list(e.seq.events)
        d = np.diff([t for t, _, _ in ev])
        self.assertGreater(len(set(np.round(d))), 1, "swing should alternate step lengths")
        e.seq.set_pattern(PRESETS[1])     # house: swapped at the next bar line
        for _ in range(400):
            e.render(256)
        self.assertIs(e.seq.pattern, PRESETS[1])

    def test_presets_valid(self):
        for p in PRESETS:
            self.assertIn(p.steps, (16, 32))
            self.assertEqual(p.hits(0)[0][0], "kick")


class TestRandomGroove(unittest.TestCase):
    def test_structure(self):
        for style in random_groove.STYLE_NAMES:
            for seed in range(30):
                p = random_groove.generate(style, seed)
                with self.subTest(style=style, seed=seed):
                    self.assertEqual(p.steps, 32)
                    self.assertEqual(p.vel["kick"][0], 1.0)            # always lands on the 1
                    self.assertEqual(p.vel["kick"][16], 1.0)
                    for b in random_groove.STYLES[style]["backbeat"]:
                        self.assertEqual(p.vel["snare"][b], 1.0)
                    self.assertGreater(sum(v > 0 for v in p.vel["chh"] + p.vel["ohh"]), 8)
                    self.assertLessEqual(sum(v > 0 for v in p.vel["kick"]), 16)   # at most half the steps

    def test_deterministic(self):
        self.assertEqual(random_groove.generate("funk", 7).vel, random_groove.generate("funk", 7).vel)


class TestScalePlayground(unittest.TestCase):
    def test_random_waggling_stays_in_scale_and_range(self):
        for name, iv in SCALES.items():
            s = ScaleEngine(57, name)
            allowed = {(57 + i) % 12 for i in iv}
            for _ in range(500):
                s.update(rng.uniform(-1, 1), rng.uniform(-1, 1))
                for m in s.notes((0, 2, 4), lo=36, hi=72):
                    self.assertIn(int(m) % 12, allowed)
                    self.assertTrue(36 <= m <= 72)

    def test_centre_is_root_and_hysteresis(self):
        s = ScaleEngine()
        s.update(0, 0)
        self.assertEqual(s.notes()[0], 57)
        s.update(0.11, 0)          # 0.55 degrees: not yet across (hysteresis)
        self.assertEqual(s.degree, 0)
        s.update(0.14, 0)          # 0.7 degrees: moves
        self.assertEqual(s.degree, 1)
        s.update(0.09, 0)          # small wobble back: stays
        self.assertEqual(s.degree, 1)
        s.update(0, -0.9)
        self.assertEqual(s.octave, 1)


class TestEngineStress(unittest.TestCase):
    def test_every_bank_mashed_with_max_fx(self):
        preload_all()
        e = AudioEngine(block_size=256)
        e.params = {"filter": 0.6, "reso": 1, "drive": 1, "crush": 0.5, "delay": 1, "feedback": 1, "reverb": 1, "mod": 0.5}
        e.voice_mod.update({"cutoff": 1, "reso": 1, "wobble": 1})
        e.seq.start()
        e.set_kit({r: (sg.get(s), g, s) for r, (s, g) in BANKS[0].kit.items()})
        worst = 0.0
        timings = []
        for _attempt in range(3):              # best of 3: other programs may be using the CPU
            t = time.perf_counter()
            blocks = 0
            for bank in BANKS:
                for _ in range(30):
                    for b, pad in bank.pads.items():
                        if pad.patch:
                            e.note_on(b, pad.patch, [57, 60, 64][:len(pad.patch.chord)])
                        else:
                            e.trigger(pad.sound, sg.get(pad.sound), pad.gain)
                    out = e.render(256)
                    blocks += 1
                    worst = max(worst, float(np.max(np.abs(out))))
                    self.assertTrue(np.all(np.isfinite(out)))
            timings.append((time.perf_counter() - t) / blocks * 1000)
        per_block = min(timings)
        self.assertLessEqual(worst, 1.0)
        budget = 1000 * 256 / SR
        # extreme case (every pad of every bank at once, all effects maxed) must still fit the block
        self.assertLess(per_block, budget * 0.8, f"{per_block:.2f} ms per 5.3 ms block under worst-case load")


if __name__ == "__main__":
    unittest.main()
