"""Logical button names and the tables that translate hardware/keyboard input into them.

Two input paths:
  1. SDL GameController API (preferred). SDL ships a DualSense driver + mapping
     database, so buttons arrive already named by *position*:
     A = bottom (Cross), B = right (Circle), X = left (Square), Y = top (Triangle).
  2. Raw joystick fallback for pads SDL doesn't recognise. Indices vary between
     drivers, so the defaults below can be overridden by generated/controller_mapping.json
     (created by `scripts/controller_test.py --wizard`).
"""
from __future__ import annotations

import json

import pygame

from . import config

# ---------------------------------------------------------------- logical names
CROSS, CIRCLE, SQUARE, TRIANGLE = "CROSS", "CIRCLE", "SQUARE", "TRIANGLE"
L1, R1, L3, R3 = "L1", "R1", "L3", "R3"
UP, DOWN, LEFT, RIGHT = "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"
OPTIONS, CREATE, PS, TOUCHPAD, MUTE = "OPTIONS", "CREATE", "PS", "TOUCHPAD", "MUTE"
# keyboard-only actions
SEQ_TOGGLE, VOL_DOWN, VOL_UP, QUIT = "SEQ_TOGGLE", "VOL_DOWN", "VOL_UP", "QUIT"
RANDOM_GROOVE, GROOVE_PREV, GROOVE_NEXT = "RANDOM_GROOVE", "GROOVE_PREV", "GROOVE_NEXT"
SCALE_NEXT, KEY_DOWN, KEY_UP = "SCALE_NEXT", "KEY_DOWN", "KEY_UP"
RECORD, REPLAY, VISUAL, CALIBRATE, HELP = "RECORD", "REPLAY", "VISUAL", "CALIBRATE", "HELP"
FULLSCREEN, ONBOARD, GAMIFY, PANIC, HAPTICS = "FULLSCREEN", "ONBOARD", "GAMIFY", "PANIC", "HAPTICS"

FACE_BUTTONS = (CROSS, CIRCLE, SQUARE, TRIANGLE)
ALL_BUTTONS = FACE_BUTTONS + (L1, R1, L3, R3, UP, DOWN, LEFT, RIGHT, OPTIONS, CREATE, PS, TOUCHPAD, MUTE)

AXES = ("LX", "LY", "RX", "RY", "L2", "R2")

# ---------------------------------------------------------------- SDL GameController
# SDL_GameControllerButton values. pygame only exports constants up to DPAD_RIGHT,
# so MISC1 (DualSense mic-mute) and TOUCHPAD (click) use their raw SDL numbers.
SDL_BUTTONS = {
    pygame.CONTROLLER_BUTTON_A: CROSS,
    pygame.CONTROLLER_BUTTON_B: CIRCLE,
    pygame.CONTROLLER_BUTTON_X: SQUARE,
    pygame.CONTROLLER_BUTTON_Y: TRIANGLE,
    pygame.CONTROLLER_BUTTON_BACK: CREATE,
    pygame.CONTROLLER_BUTTON_GUIDE: PS,
    pygame.CONTROLLER_BUTTON_START: OPTIONS,
    pygame.CONTROLLER_BUTTON_LEFTSTICK: L3,
    pygame.CONTROLLER_BUTTON_RIGHTSTICK: R3,
    pygame.CONTROLLER_BUTTON_LEFTSHOULDER: L1,
    pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: R1,
    pygame.CONTROLLER_BUTTON_DPAD_UP: UP,
    pygame.CONTROLLER_BUTTON_DPAD_DOWN: DOWN,
    pygame.CONTROLLER_BUTTON_DPAD_LEFT: LEFT,
    pygame.CONTROLLER_BUTTON_DPAD_RIGHT: RIGHT,
    15: MUTE,      # SDL_CONTROLLER_BUTTON_MISC1
    20: TOUCHPAD,  # SDL_CONTROLLER_BUTTON_TOUCHPAD
}

SDL_AXES = {
    pygame.CONTROLLER_AXIS_LEFTX: "LX",
    pygame.CONTROLLER_AXIS_LEFTY: "LY",
    pygame.CONTROLLER_AXIS_RIGHTX: "RX",
    pygame.CONTROLLER_AXIS_RIGHTY: "RY",
    pygame.CONTROLLER_AXIS_TRIGGERLEFT: "L2",
    pygame.CONTROLLER_AXIS_TRIGGERRIGHT: "R2",
}

# ---------------------------------------------------------------- raw joystick fallback
# Default = Linux kernel hid-playstation (evdev) layout for a DualSense.
DEFAULT_RAW = {
    "buttons": {"0": CROSS, "1": CIRCLE, "2": TRIANGLE, "3": SQUARE, "4": L1, "5": R1,
                "8": CREATE, "9": OPTIONS, "10": PS, "11": L3, "12": R3, "13": TOUCHPAD},
    # axis index -> name ; triggers on raw joysticks rest at -1 and go to +1
    "axes": {"0": "LX", "1": "LY", "2": "L2", "3": "RX", "4": "RY", "5": "R2"},
    "trigger_rest_negative": True,
    "hat": 0,  # D-pad delivered as hat 0
}


def load_raw_mapping() -> dict:
    m = json.loads(json.dumps(DEFAULT_RAW))
    try:
        if config.RAW_MAPPING_FILE.exists():
            user = json.loads(config.RAW_MAPPING_FILE.read_text())
            for k in ("buttons", "axes"):
                if isinstance(user.get(k), dict):
                    m[k] = {str(i): str(v) for i, v in user[k].items()}
            for k in ("trigger_rest_negative", "hat"):
                if k in user:
                    m[k] = user[k]
    except Exception as e:
        print(f"[mapping] ignoring bad {config.RAW_MAPPING_FILE}: {e}")
    return m


# ---------------------------------------------------------------- keyboard fallback
KEYBOARD = {
    pygame.K_a: CROSS,
    pygame.K_s: CIRCLE,
    pygame.K_d: SQUARE,
    pygame.K_f: TRIANGLE,
    pygame.K_q: L1,
    pygame.K_e: R1,
    pygame.K_UP: UP,
    pygame.K_DOWN: DOWN,
    pygame.K_LEFT: LEFT,
    pygame.K_RIGHT: RIGHT,
    pygame.K_z: LEFT,
    pygame.K_x: RIGHT,
    pygame.K_SPACE: SEQ_TOGGLE,
    pygame.K_RETURN: OPTIONS,
    pygame.K_g: RANDOM_GROOVE,
    pygame.K_LEFTBRACKET: GROOVE_PREV,
    pygame.K_RIGHTBRACKET: GROOVE_NEXT,
    pygame.K_k: SCALE_NEXT,
    pygame.K_COMMA: KEY_DOWN,
    pygame.K_PERIOD: KEY_UP,
    pygame.K_r: RECORD,
    pygame.K_p: REPLAY,
    pygame.K_v: VISUAL,
    pygame.K_TAB: CALIBRATE,
    pygame.K_h: HELP,
    pygame.K_F11: FULLSCREEN,
    pygame.K_o: ONBOARD,
    pygame.K_c: GAMIFY,
    pygame.K_b: HAPTICS,
    pygame.K_BACKSPACE: PANIC,
    pygame.K_MINUS: VOL_DOWN,
    pygame.K_EQUALS: VOL_UP,
    pygame.K_ESCAPE: QUIT,
}

# (controller, keyboard, action) - shown in the H help overlay and the README
CONTROLS = [
    ("CROSS / CIRCLE / SQUARE / TRIANGLE", "A  S  D  F", "Play the four instruments"),
    ("LEFT STICK", "-", "Scale Playground: change notes (drum banks: tune + decay)"),
    ("RIGHT STICK", "-", "XY effects (filter / echo / wobble...)"),
    ("L2  /  R2", "-", "Reverb  /  drive (mode dependent)"),
    ("L1  /  R1", "Q  /  E", "Previous / next sound bank"),
    ("D-PAD UP / DOWN", "Up / Down", "BPM (hold to repeat)"),
    ("D-PAD LEFT / RIGHT", "Left / Right, Z / X", "Previous / next mode"),
    ("OPTIONS", "Space", "Start / stop the groove"),
    ("OPTIONS + D-PAD L/R", "[  /  ]", "Change groove style"),
    ("OPTIONS + D-PAD U/D", ",  /  .", "Change key"),
    ("R3 (click right stick)", "G", "RANDOM GROOVE"),
    ("L3 (click left stick)", "K", "Next scale"),
    ("CREATE", "R", "Record performance + WAV"),
    ("PS", "V", "Arcade HUD / Performance Visualizer"),
    ("L3 + R3 together", "Tab", "Controller test & calibration"),
    ("-", "P", "Replay last performance"),
    ("-", "H / O / C / B", "Help / onboarding / combos / haptics"),
    ("-", "F11 / - = / Backspace", "Fullscreen / volume / silence everything"),
    ("-", "Esc", "Quit"),
]
