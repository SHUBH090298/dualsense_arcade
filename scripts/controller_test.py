"""Controller test & mapping verification (terminal, no window).

  .venv/bin/python scripts/controller_test.py            # live monitor: every button/axis, mapped + raw
  .venv/bin/python scripts/controller_test.py --check    # guided checklist, writes a report + fallback mapping
  .venv/bin/python scripts/controller_test.py --sticks   # only the sticks/triggers part of --check

The --check report lands in generated/controller_report.txt; paste it back if anything fails.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config as _cfg  # noqa: E402,F401  (sets env before numpy/pygame load)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")  # no window needed
# SDL normally swallows Ctrl+C/SIGTERM and turns them into a QUIT event; in a terminal
# tool we want Python's KeyboardInterrupt instead (Ctrl+C quits / skips a step).
os.environ["SDL_NO_SIGNAL_HANDLERS"] = "1"

from app import config  # noqa: E402

config.apply_sdl_hints()

import pygame  # noqa: E402
from pygame._sdl2 import controller as sdl_controller  # noqa: E402

from app import controller_mapping as cm  # noqa: E402
from app.controller import Pad  # noqa: E402

REPORT = config.GENERATED / "controller_report.txt"
CHECK_BUTTONS = [
    (cm.CROSS, "CROSS (X)"), (cm.CIRCLE, "CIRCLE (O)"), (cm.SQUARE, "SQUARE"), (cm.TRIANGLE, "TRIANGLE"),
    (cm.L1, "L1"), (cm.R1, "R1"),
    (cm.UP, "D-PAD UP"), (cm.DOWN, "D-PAD DOWN"), (cm.LEFT, "D-PAD LEFT"), (cm.RIGHT, "D-PAD RIGHT"),
    (cm.L3, "LEFT STICK CLICK (L3)"), (cm.R3, "RIGHT STICK CLICK (R3)"),
    (cm.OPTIONS, "OPTIONS"), (cm.CREATE, "CREATE"), (cm.PS, "PS button (optional - skip with Ctrl+C)"),
]


def init() -> None:
    pygame.display.init()
    pygame.display.set_mode((1, 1))
    pygame.joystick.init()
    sdl_controller.init()


def wait_for_pad() -> Pad:
    print("Waiting for a controller... (plug in the DualSense via USB)")
    while True:
        for ev in pygame.event.get():
            if ev.type == pygame.JOYDEVICEADDED:
                return Pad(ev.device_index)
        if pygame.joystick.get_count():
            return Pad(0)
        time.sleep(0.05)


def describe(pad: Pad) -> list[str]:
    j = pad.joy
    lines = [
        f"SDL version     : {pygame.get_sdl_version()}  pygame-ce {pygame.version.ver}",
        f"name            : {pad.raw_name}",
        f"guid            : {pad.guid}",
        f"identified as   : {pad.model or 'NOT a recognised DualSense'}",
        f"backend         : {pad.backend}",
        f"raw counts      : {j.get_numbuttons()} buttons, {j.get_numaxes()} axes, {j.get_numhats()} hats",
    ]
    try:
        lines.append(f"power level     : {j.get_power_level()}")
    except Exception:
        pass
    if pad.ctrl:
        lines.append(f"SDL mapping     : {pad.mapping_string()}")
    return lines


def monitor(pad: Pad) -> None:
    print("\n".join(describe(pad)))
    print("\nPress buttons / move sticks. Ctrl+C to quit.\n")
    last_axes: dict[str, float] = {}
    while True:
        for ev in pygame.event.get():
            t = ev.type
            if t == pygame.CONTROLLERBUTTONDOWN:
                print(f"  mapped DOWN  {cm.SDL_BUTTONS.get(ev.button, f'? sdl#{ev.button}')}")
            elif t == pygame.CONTROLLERBUTTONUP:
                print(f"  mapped up    {cm.SDL_BUTTONS.get(ev.button, f'? sdl#{ev.button}')}")
            elif t == pygame.JOYBUTTONDOWN:
                print(f"  raw    DOWN  button index {ev.button}")
            elif t == pygame.JOYHATMOTION:
                print(f"  raw    hat {ev.hat} = {ev.value}")
            elif t == pygame.JOYDEVICEREMOVED:
                print("  !! controller disconnected - waiting for reconnect")
                pad = wait_for_pad()
                print("  reconnected:", pad.label, "via", pad.backend)
        axes = pad.read_axes()
        changed = {k: v for k, v in axes.items() if abs(v - last_axes.get(k, 0.0)) > 0.15}
        if changed:
            last_axes.update(changed)
            print("  axes  " + "  ".join(f"{k}={axes[k]:+.2f}" for k in cm.AXES))
        time.sleep(0.005)


def next_press(timeout: float = 15.0):
    """Wait for the next button press; return (mapped_name or None, raw_index or None, hat_value or None)."""
    mapped = raw = hat = None
    end = time.time() + timeout
    while time.time() < end:
        for ev in pygame.event.get():
            if ev.type == pygame.CONTROLLERBUTTONDOWN:
                mapped = cm.SDL_BUTTONS.get(ev.button, f"sdl#{ev.button}")
            elif ev.type == pygame.JOYBUTTONDOWN:
                raw = ev.button
            elif ev.type == pygame.JOYHATMOTION and ev.value != (0, 0):
                hat = ev.value
        if mapped or raw is not None or hat:
            time.sleep(0.05)  # let the paired mapped/raw event arrive
            for ev in pygame.event.get():
                if ev.type == pygame.CONTROLLERBUTTONDOWN and not mapped:
                    mapped = cm.SDL_BUTTONS.get(ev.button, f"sdl#{ev.button}")
                elif ev.type == pygame.JOYBUTTONDOWN and raw is None:
                    raw = ev.button
                elif ev.type == pygame.JOYHATMOTION and ev.value != (0, 0):
                    hat = ev.value
            return mapped, raw, hat
        time.sleep(0.005)
    return None, None, None


def drain(seconds: float = 0.4) -> None:
    end = time.time() + seconds
    while time.time() < end:
        pygame.event.get()
        time.sleep(0.01)


def sweep(pad: Pad, prompt: str, keys: tuple[str, ...], seconds: float = 4.0) -> dict[str, tuple[float, float]]:
    print(f"\n>> {prompt} ({seconds:.0f} s)")
    lo = {k: 0.0 for k in keys}
    hi = {k: 0.0 for k in keys}
    end = time.time() + seconds
    while time.time() < end:
        pygame.event.get()
        a = pad.read_axes()
        for k in keys:
            lo[k] = min(lo[k], a[k])
            hi[k] = max(hi[k], a[k])
        time.sleep(0.005)
    return {k: (lo[k], hi[k]) for k in keys}


# direction name -> (axis, sign). SDL: stick up = negative Y.
STICK_DIRS = {
    "LX": (("LEFT", -1), ("RIGHT", +1)), "LY": (("UP", -1), ("DOWN", +1)),
    "RX": (("LEFT", -1), ("RIGHT", +1)), "RY": (("UP", -1), ("DOWN", +1)),
    "L2": (("L2 FULL", +1),), "R2": (("R2 FULL", +1),),
}


def range_sweep(pad: Pad, prompt: str, keys: tuple[str, ...], timeout: float = 15.0,
                target: float = 0.9) -> dict[str, tuple[float, float]]:
    """Wait until every direction has been reached (or timeout), with a live checklist."""
    print(f"\n>> {prompt}  (finishes automatically, max {timeout:.0f} s)")
    lo = {k: 0.0 for k in keys}
    hi = {k: 0.0 for k in keys}
    goals = [(k, name, sign) for k in keys for name, sign in STICK_DIRS[k]]
    start = time.time()
    done_at = None
    while time.time() - start < timeout:
        pygame.event.get()
        a = pad.read_axes()
        for k in keys:
            lo[k] = min(lo[k], a[k])
            hi[k] = max(hi[k], a[k])
        reached = [(hi[k] if sign > 0 else -lo[k]) >= target for k, _, sign in goals]
        line = "   " + "   ".join(f"{name} {'OK' if r else '..'}" for (_, name, _), r in zip(goals, reached))
        print(f"\r{line}   {timeout - (time.time() - start):4.1f}s ", end="", flush=True)
        if all(reached):
            done_at = done_at or time.time()
            if time.time() - done_at > 0.3:
                break
        time.sleep(0.01)
    print()
    return {k: (lo[k], hi[k]) for k in keys}


def missing_dirs(k: str, lo: float, hi: float, target: float = 0.9) -> list[str]:
    return [name for name, sign in STICK_DIRS[k] if (hi if sign > 0 else -lo) < target]


def check(pad: Pad, buttons: bool = True) -> int:
    lines = describe(pad)
    print("\n".join(lines))
    results, raw_buttons, fails = [], {}, 0
    if buttons:
        print("\nGuided check: press each button when asked (15 s timeout each).")
    try:
        for logical, label in (CHECK_BUTTONS if buttons else []):
            drain(0.3)
            print(f"\n>> Press {label}")
            mapped, raw, hat = next_press()
            ok = mapped == logical if pad.ctrl else raw is not None or hat is not None
            if raw is not None and logical not in (cm.UP, cm.DOWN, cm.LEFT, cm.RIGHT):
                raw_buttons[str(raw)] = logical
            status = "OK " if ok else "FAIL"
            fails += 0 if ok else 1
            msg = f"[{status}] {label:28s} mapped={mapped} raw_button={raw} hat={hat}"
            print("   " + msg)
            results.append(msg)
    except KeyboardInterrupt:
        results.append("[SKIP] remaining buttons skipped by user")
        print("\n   skipped")

    rest = sweep(pad, "HANDS OFF the controller (measuring stick drift at rest)", cm.AXES, 2.5)
    for k, (lo, hi) in rest.items():
        drift = max(abs(lo), abs(hi))
        ok = drift < 0.05
        fails += 0 if ok else 1
        results.append(f"[{'OK ' if ok else 'FAIL'}] rest {k:2s} min={lo:+.2f} max={hi:+.2f}  (after dead zone)")

    for prompt, keys in (("Push the LEFT stick fully left, right, up and down", ("LX", "LY")),
                         ("Push the RIGHT stick fully left, right, up and down", ("RX", "RY")),
                         ("Squeeze L2 and R2 all the way", ("L2", "R2"))):
        drain(0.2)
        r = range_sweep(pad, prompt, keys)
        for k, (lo, hi) in r.items():
            miss = missing_dirs(k, lo, hi)
            fails += 1 if miss else 0
            note = f"  never reached: {', '.join(miss)}" if miss else ""
            results.append(f"[{'FAIL' if miss else 'OK '}] range {k:2s} min={lo:+.2f} max={hi:+.2f}{note}")
    print("\nNote: SDL reports stick UP as negative Y. That is expected.")

    if raw_buttons and not pad.ctrl:
        mapping = {"buttons": raw_buttons, "axes": cm.DEFAULT_RAW["axes"], "hat": 0,
                   "trigger_rest_negative": True}
        config.RAW_MAPPING_FILE.write_text(json.dumps(mapping, indent=2))
        results.append(f"wrote raw fallback mapping -> {config.RAW_MAPPING_FILE}")

    summary = f"RESULT: {'ALL OK' if fails == 0 else f'{fails} problem(s)'}"
    REPORT.write_text("\n".join(lines + [""] + results + ["", summary]) + "\n")
    print("\n" + "\n".join(results))
    print(f"\n{summary}\nReport saved to {REPORT}")
    return 0 if fails == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="guided checklist + report")
    ap.add_argument("--sticks", action="store_true", help="only the stick/trigger part of --check")
    args = ap.parse_args()
    init()
    try:
        pad = wait_for_pad()
    except KeyboardInterrupt:
        return 0
    try:
        if args.check or args.sticks:
            return check(pad, buttons=not args.sticks)
        return monitor(pad) or 0
    except KeyboardInterrupt:
        return 0
    finally:
        pad.close()
        pygame.quit()


if __name__ == "__main__":
    sys.exit(main())
