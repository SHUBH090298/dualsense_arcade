"""DualBeat Arcade - a PS5 DualSense music playground.

Launch: ./scripts/launch.sh   (or .venv/bin/python main.py --help)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from app import config

config.apply_sdl_hints()

import pygame  # noqa: E402  (hints must be set before pygame initialises SDL)

from app import controller_mapping as cm  # noqa: E402


def parse_args():
    ap = argparse.ArgumentParser(description="DualBeat Arcade - PS5 controller music playground")
    ap.add_argument("--block", type=int, default=config.BLOCK_SIZE, help="audio block size in frames (128/256/512)")
    ap.add_argument("--audio-device", metavar="NAME", default=config.AUDIO_DEVICE,
                    help='play through the output whose name contains NAME (e.g. "speaker", "dualsense")')
    ap.add_argument("--list-audio", action="store_true", help="list audio outputs and exit")
    ap.add_argument("--fullscreen", action="store_true", help="start fullscreen (F11 toggles)")
    ap.add_argument("--size", default="1280x720", help="window size, e.g. 1600x900")
    ap.add_argument("--viz", action="store_true", help="start in Performance Visualizer mode")
    ap.add_argument("--no-onboarding", action="store_true", help="skip the quick-start cheat sheet")
    ap.add_argument("--no-tutorial-prompt", action="store_true", help="don't ask about the tutorial at launch")
    ap.add_argument("--tutorial", action="store_true", help="start the tutorial straight away")
    ap.add_argument("--replay", metavar="FILE", help="replay a saved performance (.json) on start")
    ap.add_argument("--in-process-audio", action="store_true",
                    help="debug: run audio inside the UI process (heavy visuals can then cause clicks)")
    return ap.parse_args()


def list_audio() -> int:
    from app.audio_engine import SDL_INIT_AUDIO, _sdl_lib, default_output_name, output_devices

    _sdl_lib().SDL_InitSubSystem(SDL_INIT_AUDIO)
    default = default_output_name()
    print("Audio outputs (use any part of a name with --audio-device):")
    for d in output_devices():
        print(f"  {'*' if d == default else ' '} {d}")
    print("  (* = current system default)")
    return 0


def set_display(size, fullscreen: bool):
    if fullscreen:
        info = pygame.display.get_desktop_sizes()[0]
        return pygame.display.set_mode(info, pygame.FULLSCREEN)
    return pygame.display.set_mode(size, pygame.RESIZABLE)


def main() -> int:
    args = parse_args()
    # Init only what we use. A plain pygame.init() would also open pygame's own mixer
    # on the default output (the DualSense, if plugged in) for a moment.
    pygame.display.init()
    pygame.font.init()
    pygame.joystick.init()
    if args.list_audio:
        return list_audio()

    from app.arcade import Arcade
    from app.audio_engine import AudioEngine
    from app.audio_process import EngineProxy
    from app.input_manager import InputManager
    from app.instruments import preload_all
    from app.tutorial import Tutorial
    from app.ui import UI

    settings = config.load_settings()
    # 1. audio first: the audio process boots (SDL audio + sound synthesis) while we set up the window
    if args.in_process_audio:
        engine = AudioEngine(block_size=args.block)
        engine.requested_device = args.audio_device
        engine.master_volume = settings["volume"]
    else:
        engine = EngineProxy(block=args.block, device=args.audio_device, volume=settings["volume"])
    config.STICK_DEADZONE = settings["stick_deadzone"]
    config.TRIGGER_DEADZONE = settings["trigger_deadzone"]
    if args.no_onboarding:
        settings["onboarding"] = False
    if args.viz:
        settings["visual_mode"] = "viz"
    fullscreen = args.fullscreen or settings.get("fullscreen", False)
    try:
        win = tuple(int(v) for v in args.size.lower().split("x"))
    except ValueError:
        win = (1280, 720)

    pygame.display.set_caption("DualBeat Arcade")
    screen = set_display(win, fullscreen)
    pygame.key.set_repeat()          # no key auto-repeat: one press = one hit

    # 2. sounds  3. controller  4. game + visuals
    t0 = time.perf_counter()
    if engine.remote:
        engine.wait_ready()
        synth_ms = engine.synth_ms
    else:
        engine.start()
        preload_all()
        synth_ms = (time.perf_counter() - t0) * 1000
    inp = InputManager()
    arcade = Arcade(engine, inp, settings)
    ui = UI(screen, arcade, engine, inp, settings)
    tutorial = Tutorial(arcade, ui)
    ui.tutorial = tutorial
    if args.tutorial:
        tutorial.start()
    elif not args.no_tutorial_prompt:
        tutorial.ask()               # every launch: "Want a quick tutorial?"
    arcade.say(f"Sounds ready in {synth_ms:.0f} ms  |  audio: {engine.device_name}" if engine.ok
               else f"AUDIO FAILED: {engine.error}")
    if args.replay:
        arcade.start_replay(Path(args.replay))

    clock = pygame.time.Clock()
    render_period = 1.0 / config.RENDER_FPS
    next_render = 0.0
    frame_dt = 0.0
    try:
        while not inp.quit_requested:
            # Input is polled at INPUT_HZ and sounds fire straight from the handler,
            # so they never wait for a redraw. Drawing happens at RENDER_FPS.
            frame_dt += clock.tick(config.INPUT_HZ) / 1000.0
            for e in inp.poll():
                if e.button == cm.QUIT:
                    if e.down:
                        if tutorial.prompt or tutorial.active:
                            tutorial.escape()            # Esc leaves the tutorial instead of the app
                        else:
                            inp.quit_requested = True
                    continue
                if tutorial.consume(e):
                    continue
                if ui.calibration_input(e):
                    continue
                if e.down and e.button == cm.FULLSCREEN:
                    fullscreen = not fullscreen
                    settings["fullscreen"] = fullscreen
                    screen = set_display(win, fullscreen)
                    ui.screen = screen
                    ui.resize(screen.get_size())
                    continue
                if e.down and e.button in cm.FACE_BUTTONS and ui.onboarding:
                    ui.onboarding = False
                arcade.handle(e)
            for ev in inp.other_events:
                if ev.type in (pygame.VIDEORESIZE, pygame.WINDOWRESIZED, pygame.WINDOWSIZECHANGED):
                    screen = pygame.display.get_surface()
                    ui.screen = screen
                    ui.resize(screen.get_size())
            arcade.update(inp.state.axes)
            tutorial.update(arcade.axes)
            while arcade.ui_requests:
                r = arcade.ui_requests.popleft()
                if r == cm.CALIBRATE and tutorial.active:
                    tutorial.skip()                      # L3+R3 / Tab = skip lesson during the tutorial
                else:
                    ui.handle_request(r)

            now = time.perf_counter()
            if now < next_render:
                continue
            next_render = max(next_render + render_period, now)
            dt, frame_dt = min(frame_dt, 0.1), 0.0
            ui.draw(dt)
            pygame.display.flip()
    finally:
        if arcade.rec.active:
            arcade.toggle_record()       # never lose a recording on quit
        settings["volume"] = engine.master_volume
        config.save_settings(settings)
        engine.stop()
        inp.pads.shutdown()
        pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
