"""Central configuration. Tweak values here rather than scattering constants."""
from __future__ import annotations

import os
from pathlib import Path

# We never use NumPy's BLAS (no matrix maths); without this OpenBLAS spins up one
# busy thread per core at import (~2 s of wasted CPU on a 16-thread laptop).
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

ROOT = Path(__file__).resolve().parent.parent
GENERATED = ROOT / "generated"
PERFORMANCES_DIR = GENERATED / "performances"
RECORDINGS_DIR = GENERATED / "recordings"
CACHE_DIR = GENERATED / "cache"
# Optional raw-joystick mapping override, written by scripts/controller_test.py --wizard
RAW_MAPPING_FILE = GENERATED / "controller_mapping.json"

# ---------------------------------------------------------------- audio
SAMPLE_RATE = 48_000
# Frames per audio callback. 256 @ 48 kHz = 5.3 ms. Lower = less latency, more CPU risk.
# Override with env DUALBEAT_BLOCK=128 / 512 or `main.py --block N`.
BLOCK_SIZE = int(os.environ.get("DUALBEAT_BLOCK", "256"))
CHANNELS = 2
# Output device: substring of its name (e.g. "speaker", "headphones", "dualsense").
# None = automatic: the system default, unless that is the DualSense itself.
AUDIO_DEVICE = os.environ.get("DUALBEAT_AUDIO_DEVICE") or None
MAX_VOICES = 32            # global polyphony cap (oldest voice is faded out when exceeded)
MAX_VOICES_PER_SOUND = 4   # stops button-mashing one pad from stacking into a wall of volume
MASTER_VOLUME = 0.8        # 0..1, adjustable at runtime with - / =
LIMITER_CEILING = 0.89     # ~ -1 dBFS; the soft clipper sits above this
STEAL_FADE_SAMPLES = 96    # 2 ms fade when a voice is choked / stolen (prevents clicks)

# ---------------------------------------------------------------- input
STICK_DEADZONE = 0.12      # radial dead zone (fraction of full throw)
TRIGGER_DEADZONE = 0.04
INPUT_HZ = 250             # input polling rate: a press reaches the audio engine within ~4 ms
RENDER_FPS = 60            # screen redraw rate (decoupled from input). Audio depends on neither.

# Let the controller keep working while the window is unfocused (e.g. while OBS
# or a phone-mirroring app has focus during a recording).
SDL_HINTS = {
    # Draw the window with plain X11 shared memory, not OpenGL. We render in software
    # anyway, and this avoids a crash when Python comes from conda: conda's old
    # libstdc++ stops the system Mesa driver (iris) from loading -> GLX BadValue.
    "SDL_FRAMEBUFFER_ACCELERATION": "0",
    "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS": "1",
    "SDL_JOYSTICK_HIDAPI_PS5": "1",
}


def apply_sdl_hints() -> None:
    """Must run before pygame.init()."""
    for k, v in SDL_HINTS.items():
        os.environ.setdefault(k, v)
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")


# ---------------------------------------------------------------- persistent settings
import json as _json  # noqa: E402

SETTINGS_FILE = GENERATED / "settings.json"
DEFAULT_SETTINGS = {
    "onboarding": True,        # show the quick-start overlay on launch
    "gamification": True,      # combo counter + achievements
    "haptics": False,          # small controller rumble on kicks
    "visual_mode": "hud",      # "hud" or "viz"
    "volume": MASTER_VOLUME,
    "stick_deadzone": STICK_DEADZONE,
    "trigger_deadzone": TRIGGER_DEADZONE,
    "fullscreen": False,
}


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        if SETTINGS_FILE.exists():
            s.update({k: v for k, v in _json.loads(SETTINGS_FILE.read_text()).items() if k in DEFAULT_SETTINGS})
    except Exception as e:
        print(f"[settings] ignoring unreadable {SETTINGS_FILE}: {e}")
    return s


def save_settings(s: dict) -> None:
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(_json.dumps(s, indent=2))
    except Exception as e:
        print(f"[settings] could not save: {e}")
