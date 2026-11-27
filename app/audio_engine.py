"""Real-time audio engine: a small NumPy mixer running inside SDL's audio callback.

Why not pygame.mixer?  pygame.mixer can only fire-and-forget static Sounds. Later
phases need things it cannot do: changing the pitch of a voice *while it plays*
(Scale Playground), master-bus filter/delay/reverb driven by the sticks, and
capturing the exact output to WAV. Owning the mix buffer gives us all of that,
and pygame-ce already bundles SDL2's audio device, so there is no extra dependency.

Threading model
  * The UI thread calls trigger()/note_on()/retune()... -> appends a command to a
    deque (atomic), or swaps a whole params dict.
  * SDL's audio thread calls _callback() every BLOCK_SIZE frames: drains the
    deque, runs the sequencer (sample-accurate), mixes voices, runs the master
    effects, limits, feeds the scope / WAV tap, and writes float32 stereo.
  * The audio thread never waits on the UI, so frame-rate hiccups cannot stall sound.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import glob
import os
import sys
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from . import config
from .effects import MasterFX
from .sequencer import Sequencer
from .voices import SampleVoice, SynthVoice


# ---------------------------------------------------------------- SDL via ctypes
# pygame's AudioDevice.pause()/close() call SDL while *holding the GIL*. SDL then waits
# for the audio thread, which may itself be waiting for the GIL inside our callback
# -> deadlock on shutdown (reproduced in testing). ctypes calls release the GIL, so we
# drive pause/close through the very same bundled libSDL2 that pygame loaded.
SDL_INIT_AUDIO = 0x10
SDL_AUDIO_PAUSED = 2
_sdl = None


def _sdl_lib():
    global _sdl
    if _sdl is None:
        import pygame

        libdir = os.path.join(os.path.dirname(pygame.__file__), "..", "pygame_ce.libs")
        cands = sorted(glob.glob(os.path.join(libdir, "libSDL2-2*.so*")))
        if not cands:  # pygame built against system SDL
            name = ctypes.util.find_library("SDL2")
            cands = [name] if name else []
        if not cands:
            raise OSError("could not locate libSDL2 used by pygame")
        lib = ctypes.CDLL(cands[0])
        lib.SDL_GetAudioDeviceStatus.argtypes = [ctypes.c_uint32]
        lib.SDL_PauseAudioDevice.argtypes = [ctypes.c_uint32, ctypes.c_int]
        lib.SDL_CloseAudioDevice.argtypes = [ctypes.c_uint32]
        lib.SDL_InitSubSystem.argtypes = [ctypes.c_uint32]
        lib.SDL_GetCurrentAudioDriver.restype = ctypes.c_char_p
        lib.SDL_GetDefaultAudioInfo.argtypes = [ctypes.POINTER(ctypes.c_char_p), ctypes.c_void_p, ctypes.c_int]
        lib.SDL_free.argtypes = [ctypes.c_void_p]
        _sdl = lib
    return _sdl


# ---------------------------------------------------------------- output device choice
# A USB DualSense is also a 4-channel sound card (speaker/headphone jack + haptic
# motors), and PulseAudio usually makes it the default output the moment it is
# plugged in. Then the drums come out as *vibration* instead of sound. So unless
# the user explicitly asks for it, never play through the controller.
CONTROLLER_AUDIO = ("dualsense", "wireless controller")
_PREFER = ("speaker", "headphone", "analog")
_AVOID = ("hdmi", "displayport")


def output_devices() -> list[str]:
    from pygame._sdl2 import audio as sdl_audio

    try:
        return list(sdl_audio.get_audio_device_names(False))
    except Exception:
        return []


def default_output_name() -> str | None:
    """Name of the sound server's current default output (SDL >= 2.24)."""
    lib = _sdl_lib()
    name = ctypes.c_char_p()
    spec = ctypes.create_string_buffer(64)  # SDL_AudioSpec is 32 bytes; we don't read it
    try:
        if lib.SDL_GetDefaultAudioInfo(ctypes.byref(name), spec, 0) != 0 or not name.value:
            return None
        value = name.value.decode(errors="replace")
        lib.SDL_free(ctypes.cast(name, ctypes.c_void_p))
        return value
    except Exception:
        return None


def _is_controller(name: str) -> bool:
    n = name.lower()
    return any(c in n for c in CONTROLLER_AUDIO)


def choose_output(requested: str | None, default: str | None, devices: list[str]) -> tuple[str | None, str]:
    """Return (device name to open or None for system default, human-readable reason)."""
    if requested:
        for d in devices:
            if requested.lower() in d.lower():
                return d, "chosen with --audio-device"
        return None, f"no output matches '{requested}', using system default"
    if default and not _is_controller(default):
        return None, "system default"
    others = [d for d in devices if not _is_controller(d)]
    if not others:
        return None, "only the controller can play audio"
    ranked = sorted(others, key=lambda d: (any(a in d.lower() for a in _AVOID),
                                           not any(p in d.lower() for p in _PREFER)))
    why = "system default is the DualSense (it would only vibrate)" if default else "default unknown"
    return ranked[0], why


# ---------------------------------------------------------------- stats
@dataclass
class EngineStats:
    callbacks: int = 0
    late_callbacks: int = 0        # gap between callbacks > 1.8x block period
    errors: int = 0
    last_error: str = ""
    voices_stolen: int = 0
    triggers: int = 0
    queue_latency_ms: deque = field(default_factory=lambda: deque(maxlen=512))
    callback_ms: deque = field(default_factory=lambda: deque(maxlen=512))
    limiter_gain: float = 1.0
    peak: float = 0.0


# ---------------------------------------------------------------- engine
class AudioEngine:
    SCOPE = 2048
    remote = False    # EngineProxy (audio in its own process) sets True

    def __init__(self, sample_rate: int = config.SAMPLE_RATE, block_size: int = config.BLOCK_SIZE):
        self.sr = sample_rate
        self.block = block_size
        self.master_volume = config.MASTER_VOLUME
        self.ok = False
        self.error = ""
        self.device_name = "none"
        self.device_reason = ""
        # substring of an output name, e.g. "speaker"; None = automatic choice
        self.requested_device = config.AUDIO_DEVICE
        self.stats = EngineStats()
        self._cmds: deque = deque()
        self._voices: list = []
        self._loops: dict = {}
        self._dev = None
        self._devid = 0
        self.driver = "none"
        self._lim_gain = 1.0
        self._last_cb_t = 0.0
        self._sample_clock = 0
        self._consecutive_errors = 0
        self.last_block = np.zeros((block_size, 2), np.float32)
        self.scope = np.zeros(self.SCOPE, np.float32)      # recent mono output for visuals
        # performance state written by the UI thread (whole-object swaps are atomic)
        self.params: dict = {}
        self.voice_mod: dict = {}
        self.bpm = 100.0
        self.seq = Sequencer()
        self.kit: dict = {}          # role -> (sample array, gain, name)
        self.hits: deque = deque(maxlen=128)   # (role, velocity) fired by the sequencer, for visuals
        self.fx = MasterFX()
        self.tap = None              # callable(np.ndarray) receiving the final output (WAV recorder)

    def start(self) -> bool:
        # The callback needs the GIL. Default switch interval is 5 ms, which is a
        # whole audio block; 1 ms keeps the UI thread from starving the audio thread.
        sys.setswitchinterval(0.001)
        try:
            import pygame
            from pygame._sdl2 import audio as sdl_audio

            # pygame.init() opens an SDL_mixer stream we never use; close it so we
            # don't hold a second stream open on the sound server.
            if pygame.mixer.get_init():
                pygame.mixer.quit()
            lib = _sdl_lib()
            if lib.SDL_InitSubSystem(SDL_INIT_AUDIO) != 0:
                raise RuntimeError("SDL audio subsystem failed to initialise")
            devices = output_devices()
            default = default_output_name()
            target, why = choose_output(self.requested_device, default, devices)
            before = {i for i in range(1, 33) if lib.SDL_GetAudioDeviceStatus(i) != 0}
            # allowed_changes=0: SDL converts to whatever the hardware wants, so
            # our callback always sees float32 stereo at self.sr.
            self._dev = sdl_audio.AudioDevice(
                target, False, self.sr, sdl_audio.AUDIO_F32, config.CHANNELS, self.block, 0, self._callback
            )
            ours = [i for i in range(1, 33)
                    if i not in before and lib.SDL_GetAudioDeviceStatus(i) == SDL_AUDIO_PAUSED]
            if not ours:
                raise RuntimeError("could not identify the opened SDL audio device")
            self._devid = ours[0]
            self.block = self._dev.chunksize
            drv = lib.SDL_GetCurrentAudioDriver()
            self.driver = drv.decode() if drv else "?"
            self.device_name = target or default or "system default"
            self.device_reason = why
            lib.SDL_PauseAudioDevice(self._devid, 0)
            self.ok = True
        except Exception as e:  # no sound card, PulseAudio down, etc. -> run silently, don't crash
            self.ok = False
            self.error = f"{type(e).__name__}: {e}"
            self._dev = None
        return self.ok

    def stop(self) -> None:
        if self._devid:
            lib = _sdl_lib()
            lib.SDL_PauseAudioDevice(self._devid, 1)   # GIL released during these calls
            lib.SDL_CloseAudioDevice(self._devid)
            self._devid = 0
        self._dev = None  # pygame's own close on dealloc is a harmless no-op now
        self.ok = False

    # ------------------------------------------------ UI-thread API (non-blocking)
    def _cmd(self, *c):
        self._cmds.append((c[0], time.perf_counter()) + c[1:])

    def trigger(self, name: str, data: np.ndarray, gain: float = 1.0, pan: float = 0.0, chokes: tuple = (),
                rate: float = 1.0, decay: float = 1.0) -> None:
        """Start a one-shot sample. `chokes` = sound names to fade out (closed hat chokes open hat)."""
        self._cmd("trig", name, data, gain, pan, chokes, rate, decay)

    def note_on(self, owner: str, patch, midis, velocity: float = 1.0, pan: float = 0.0) -> None:
        """Start a synth voice owned by e.g. 'CROSS'. Pitch can be changed later with retune()."""
        self._cmd("on", owner, patch, list(midis), velocity, pan)

    def note_off(self, owner: str) -> None:
        self._cmd("off", owner)

    def retune(self, owner: str, midis) -> None:
        self._cmd("retune", owner, list(midis))

    def choke(self, *names: str) -> None:
        self._cmd("choke", names)

    def start_loop(self, name: str, data: np.ndarray, gain: float) -> None:
        self._cmd("loop", name, data, gain)

    def stop_loop(self, name: str) -> None:
        self._cmd("unloop", name)

    def panic(self) -> None:
        """Fade out everything (used on controller disconnect / bank reset)."""
        self._cmd("panic")

    def set_kit(self, kit: dict) -> None:
        self.kit = kit

    # WAV capture of the final output (after effects + limiter)
    def record_start(self, path) -> None:
        from .recording import WavWriter

        self.record_stop()
        self._wav = WavWriter(path)
        self.tap = self._wav.push

    def record_stop(self):
        w = getattr(self, "_wav", None)
        self.tap = None
        self._wav = None
        return w.close() if w else None

    @property
    def record_seconds(self) -> float:
        w = getattr(self, "_wav", None)
        return w.frames / self.sr if w else 0.0

    @property
    def active_voices(self) -> int:
        return len(self._voices)

    @property
    def sample_clock(self) -> int:
        return self._sample_clock

    def snapshot(self) -> dict:
        s = self.stats
        q = list(s.queue_latency_ms)
        c = list(s.callback_ms)
        period = 1000.0 * self.block / self.sr
        return {
            "ok": self.ok,
            "error": self.error,
            "block": self.block,
            "block_ms": period,
            "voices": len(self._voices),
            "triggers": s.triggers,
            "queue_ms_avg": float(np.mean(q)) if q else 0.0,
            "queue_ms_max": float(np.max(q)) if q else 0.0,
            "cb_ms_avg": float(np.mean(c)) if c else 0.0,
            "cb_ms_max": float(np.max(c)) if c else 0.0,
            "cb_load": (float(np.mean(c)) / period) if c else 0.0,
            "late": s.late_callbacks,
            "errors": s.errors,
            "last_error": s.last_error,
            "stolen": s.voices_stolen,
            "peak": s.peak,
            "limiter_gain": s.limiter_gain,
            "est_engine_ms": (float(np.mean(q)) if q else 0.0) + 2 * period,
        }

    # ------------------------------------------------ audio thread
    def _callback(self, _dev, mem) -> None:
        t0 = time.perf_counter()
        out = np.frombuffer(mem, dtype=np.float32)
        try:
            n = len(out) // config.CHANNELS
            block = self.render(n, now=t0)
            out[:] = block.reshape(-1)
            self._consecutive_errors = 0
        except Exception as e:  # never let an exception kill the audio thread
            out[:] = 0.0
            self.stats.errors += 1
            self.stats.last_error = f"{type(e).__name__}: {e}"
            self._consecutive_errors += 1
            if self._consecutive_errors > 3:   # something is stuck: drop voices and effects state
                self._voices = []
                self.fx = MasterFX()
        t1 = time.perf_counter()
        st = self.stats
        st.callbacks += 1
        st.callback_ms.append((t1 - t0) * 1000.0)
        if self._last_cb_t and (t0 - self._last_cb_t) > 1.8 * self.block / self.sr:
            st.late_callbacks += 1
        self._last_cb_t = t0

    def _add(self, v) -> None:
        voices = self._voices
        fade = config.STEAL_FADE_SAMPLES
        same = [x for x in voices if x.group == v.group and x.fade_left < 0]
        cap = config.MAX_VOICES_PER_SOUND if isinstance(v, SampleVoice) else 6
        if len(same) >= cap:
            same[0].start_fade(fade)
            self.stats.voices_stolen += 1
        live = [x for x in voices if x.fade_left < 0]
        if len(live) >= config.MAX_VOICES:
            live[0].start_fade(fade)
            self.stats.voices_stolen += 1
        voices.append(v)
        self.stats.triggers += 1

    def _drain(self, now: float) -> None:
        cmds = self._cmds
        fade = config.STEAL_FADE_SAMPLES
        while cmds:
            cmd = cmds.popleft()
            kind = cmd[0]
            self.stats.queue_latency_ms.append((now - cmd[1]) * 1000.0)
            if kind == "trig":
                _, _, name, data, gain, pan, chokes, rate, decay = cmd
                if chokes:
                    for v in self._voices:
                        if v.name in chokes:
                            v.start_fade(fade)
                self._add(SampleVoice(name, data, gain, pan, rate, decay))
            elif kind == "on":
                _, _, owner, patch, midis, vel, pan = cmd
                for v in self._voices:          # re-pressing a held pad replaces its note
                    if v.owner == owner and isinstance(v, SynthVoice):
                        v.release()
                        v.owner = None
                sv = SynthVoice(patch, midis, vel, pan, owner)
                sv.mod = self.voice_mod
                self._add(sv)
            elif kind == "off":
                for v in self._voices:
                    if v.owner == cmd[2]:
                        v.release()
                        v.owner = None
            elif kind == "retune":
                for v in self._voices:
                    if v.owner == cmd[2] and isinstance(v, SynthVoice):
                        v.retune(cmd[3])
            elif kind == "choke":
                for v in self._voices:
                    if v.name in cmd[2]:
                        v.start_fade(fade)
            elif kind == "loop":
                _, _, name, data, gain = cmd
                if name not in self._loops:
                    self._loops[name] = SampleVoice(name, data, gain, 0.0, loop=True)
            elif kind == "unloop":
                lv = self._loops.get(cmd[2])
                if lv:
                    lv.start_fade(int(0.4 * self.sr))
            elif kind == "panic":
                for v in self._voices:
                    v.start_fade(fade * 4)

    def render(self, n: int, now: float | None = None) -> np.ndarray:
        """Mix the next n frames. Public so tests and offline export can render without a device."""
        self._drain(time.perf_counter() if now is None else now)
        out = np.empty((n, 2), np.float32)
        pos = 0
        while pos < n:                       # effects need chunks <= 256 frames
            m = min(256, n - pos)
            out[pos:pos + m] = self._render_chunk(m)
            pos += m
        out *= self.master_volume
        out = self._limit(out)
        mono = out.mean(axis=1)
        self.scope = np.concatenate((self.scope[len(mono):], mono))[-self.SCOPE:]
        self.last_block = out
        tap = self.tap
        if tap is not None:
            tap(out)
        return out

    def _render_chunk(self, n: int) -> np.ndarray:
        seq = self.seq
        seq.bpm = self.bpm
        kit = self.kit
        for off, role, vel in seq.process(self._sample_clock, n):
            k = kit.get(role)
            if k is not None:
                data, gain, name = k
                chokes = ("ohh",) if role == "chh" else ()
                if chokes:
                    for v in self._voices:
                        if v.name == "seq:ohh":
                            v.start_fade(config.STEAL_FADE_SAMPLES)
                v = SampleVoice("seq:" + role, data, gain * vel, 0.1 if role in ("chh", "ohh") else 0.0)
                v.offset = off
                self._add(v)
                self.hits.append((role, vel))

        self.voice_mod["bpm"] = self.bpm
        mix = np.zeros((n, 2), np.float32)
        alive = []
        for v in self._voices:
            chunk, still = v.render(n)
            if chunk is not None:
                m = len(chunk)
                mix[:m, 0] += chunk * v.gl
                mix[:m, 1] += chunk * v.gr
            if still:
                alive.append(v)
        self._voices = alive
        for name, lv in list(self._loops.items()):
            chunk, still = lv.render(n)
            if chunk is not None:
                mix[:len(chunk), 0] += chunk * lv.gl
                mix[:len(chunk), 1] += chunk * lv.gr
            if not still:
                del self._loops[name]

        if not np.isfinite(mix).all():
            mix = np.nan_to_num(mix)
        mix = self.fx.process(mix, self.params, self.bpm)
        self._sample_clock += n
        return mix

    def _limit(self, x: np.ndarray) -> np.ndarray:
        """Block-level peak limiter with a gain ramp (no zipper noise) + soft clipper safety net."""
        ceiling = config.LIMITER_CEILING
        peak = float(np.max(np.abs(x))) if len(x) else 0.0
        target = min(1.0, ceiling / peak) if peak > 1e-9 else 1.0
        g0 = self._lim_gain
        if target < g0:
            g1 = target                                  # fast attack
        else:
            g1 = g0 + (target - g0) * 0.02               # ~120 ms release at 256-frame blocks
        if g0 != 1.0 or g1 != 1.0:
            x *= np.linspace(g0, g1, len(x), dtype=np.float32)[:, None]
        self._lim_gain = g1
        knee = ceiling
        a = np.abs(x)
        over = a > knee
        if over.any():
            x[over] = np.sign(x[over]) * (knee + (1 - knee) * np.tanh((a[over] - knee) / (1 - knee)))
        np.clip(x, -1.0, 1.0, out=x)
        st = self.stats
        st.limiter_gain = g1
        st.peak = max(float(np.max(np.abs(x))) if len(x) else 0.0, st.peak * 0.9)
        return x
