"""Audio engine latency + stress test (uses your real sound card; you will hear drums).

  .venv/bin/python scripts/latency_test.py [--block 256] [--seconds 8] [--quiet]

Measures the engine itself (in this process). The app runs the engine in its own
process (app/audio_process.py) so UI drawing cannot add the "UI hog" delays below.

Phases:
  1. steady 8th-note beat      -> baseline timing
  2. button-mash bursts         -> polyphony / voice stealing / limiter
  3. same, with the main thread hogging the CPU in pure Python
                                -> proves UI work cannot starve the audio thread
What it can measure: time from trigger() to the sound entering the mix buffer,
callback cost, and late callbacks (dropouts). What it cannot: the OS/sound-card
buffer after that. For true press-to-ear latency see README "Measuring latency".
"""
from __future__ import annotations

import argparse
import os
import random
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config as _cfg  # noqa: E402,F401  (sets env before numpy/pygame load)
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import numpy as np  # noqa: E402
import pygame  # noqa: E402

from app import controller_mapping as cm  # noqa: E402
from app.audio_engine import AudioEngine  # noqa: E402
from app import sound_generator as sg  # noqa: E402
from app.instruments import BANKS  # noqa: E402


class Kit:
    """Plays the Classic Beat bank's four drum pads straight into the engine."""

    def __init__(self, pads):
        self.pads = pads
        self.data = {p.sound: sg.get(p.sound) for p in pads.values()}

    def play(self, eng, b):
        p = self.pads[b]
        eng.trigger(p.sound, self.data[p.sound], p.gain, p.pan, p.chokes)


def busy(ms: float) -> None:
    end = time.perf_counter() + ms / 1000
    x = 0
    while time.perf_counter() < end:
        x += 1  # pure-Python loop holds the GIL like heavy UI code would


def run_phase(eng: AudioEngine, kit: Kit, name: str, seconds: float, pattern: str, hog: bool) -> dict:
    eng.stats.queue_latency_ms.clear()
    eng.stats.callback_ms.clear()
    late0, stolen0 = eng.stats.late_callbacks, eng.stats.voices_stolen
    end = time.perf_counter() + seconds
    step = 60 / 120 / 2  # 8th notes @ 120 BPM
    nxt = time.perf_counter()
    i = 0
    peak = 0.0
    seq = [cm.CROSS, cm.SQUARE, cm.CIRCLE, cm.SQUARE]
    while time.perf_counter() < end:
        now = time.perf_counter()
        if now >= nxt:
            if pattern == "steady":
                kit.play(eng, seq[i % 4])
            else:
                for _ in range(random.randint(4, 12)):  # a mash burst
                    kit.play(eng, random.choice(cm.FACE_BUTTONS))
            i += 1
            nxt += step
        peak = max(peak, eng.stats.peak)
        if hog:
            busy(12)  # a 12 ms stall each "frame" = a badly overloaded UI
        else:
            time.sleep(0.001)
    s = eng.snapshot()
    q = np.array(eng.stats.queue_latency_ms) if eng.stats.queue_latency_ms else np.zeros(1)
    return {
        "phase": name,
        "q_avg": q.mean(), "q_p99": np.percentile(q, 99), "q_max": q.max(),
        "cb_avg": s["cb_ms_avg"], "cb_max": s["cb_ms_max"], "load": s["cb_load"],
        "late": eng.stats.late_callbacks - late0, "stolen": eng.stats.voices_stolen - stolen0,
        "peak": peak,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--block", type=int, default=256)
    ap.add_argument("--seconds", type=float, default=6.0)
    ap.add_argument("--quiet", action="store_true", help="master volume 0.15")
    ap.add_argument("--audio-device", metavar="NAME", default=None, help='output whose name contains NAME')
    args = ap.parse_args()

    pygame.display.init()  # no pygame.init(): it would open pygame's mixer too
    t = time.perf_counter()
    kit = Kit(BANKS[0].pads)
    synth_ms = (time.perf_counter() - t) * 1000
    eng = AudioEngine(block_size=args.block)
    eng.requested_device = args.audio_device
    if not eng.start():
        print("Audio device failed to open:", eng.error)
        return 2
    if args.quiet:
        eng.master_volume = 0.15
    time.sleep(0.3)
    print(f"device: {eng.device_name}  block={eng.block} frames ({1000*eng.block/eng.sr:.2f} ms)  synth+cache={synth_ms:.0f} ms")
    cpu0 = time.process_time()
    wall0 = time.perf_counter()
    rows = [
        run_phase(eng, kit, "steady beat", args.seconds, "steady", False),
        run_phase(eng, kit, "button mash", args.seconds, "mash", False),
        run_phase(eng, kit, "mash + UI hog", args.seconds, "mash", True),
    ]
    cpu = (time.process_time() - cpu0) / (time.perf_counter() - wall0)
    eng.stop()

    print(f"\n{'phase':14s} {'queue avg':>9s} {'p99':>6s} {'max':>6s} | {'cb avg':>6s} {'cb max':>6s} {'load':>5s} | {'late':>4s} {'stolen':>6s} {'peak':>5s}")
    for r in rows:
        print(f"{r['phase']:14s} {r['q_avg']:8.2f}ms {r['q_p99']:5.2f} {r['q_max']:6.2f} | "
              f"{r['cb_avg']:6.3f} {r['cb_max']:6.3f} {r['load']*100:4.0f}% | {r['late']:4d} {r['stolen']:6d} {r['peak']:5.2f}")
    period = 1000 * eng.block / eng.sr
    base = rows[0]
    print(f"\nEngine-side latency (queue + 2 blocks): ~{base['q_avg'] + 2*period:.1f} ms; OS sound server adds its buffer on top.")
    print(f"Process CPU (incl. the deliberate hog phase): {cpu*100:.0f}% of one core;"
          f" peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024:.0f} MB")

    problems = []
    if any(r["peak"] > 1.0 for r in rows):
        problems.append("output exceeded full scale")
    if rows[0]["late"] + rows[1]["late"] > 2:
        problems.append("late callbacks under normal load (try --block 512)")
    if base["q_p99"] > period + 1.0:
        problems.append("trigger queue latency higher than one block")
    if rows[2]["q_p99"] > 2 * period + 2:
        problems.append("UI-thread load is delaying audio triggers")
    print("\nRESULT:", "PASS" if not problems else "ISSUES: " + "; ".join(problems))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
