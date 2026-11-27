"""Runs the audio engine in its own process.

Why: Python has one GIL per process. In a single process, heavy UI drawing can
delay the audio callback by a few milliseconds, which was measured as audible
1 ms dropouts (recorded from PulseAudio's monitor). In a separate process the
audio thread never competes with the UI, so the low-latency 256-frame block stays
glitch-free.

UI process  --(pipe: tiny command tuples)-->  audio process: AudioEngine + SDL audio
UI process  <--(shared memory: scope, stats, sequencer position, hit counters)--

EngineProxy mirrors the AudioEngine API used by the game, so the rest of the app
does not care which side of the pipe the engine lives on.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import signal
import threading
import time
from collections import deque

import numpy as np

from . import config

ROLES = ("kick", "snare", "chh", "ohh", "perc")
SCOPE = 2048
# shared stats layout (float64 slots)
F = {n: i for i, n in enumerate((
    "callbacks", "late", "errors", "voices", "peak", "limiter_gain", "cb_avg", "cb_max", "q_avg", "q_max",
    "seq_running", "seq_step", "seq_next", "seq_len", "clock", "last_cb", "pattern_serial", "wav_frames",
    "triggers", "stolen", "block", "alive", *[f"hit_{r}" for r in ROLES]))}


# ---------------------------------------------------------------- child side
def _serve(conn, scope_shm, stats_shm, opts: dict) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)      # the UI process decides when we stop
    config.apply_sdl_hints()
    if opts.get("block"):
        config.BLOCK_SIZE = opts["block"]
    from . import sound_generator as sg
    from .audio_engine import AudioEngine
    from .beat_patterns import Pattern
    from .instruments import preload_all

    eng = AudioEngine(block_size=opts.get("block") or config.BLOCK_SIZE)
    eng.requested_device = opts.get("device")
    eng.master_volume = opts.get("volume", config.MASTER_VOLUME)
    ok = eng.start()
    t0 = time.perf_counter()
    preload_all()
    conn.send({"ok": ok, "error": eng.error, "device_name": eng.device_name, "device_reason": eng.device_reason,
               "driver": eng.driver, "block": eng.block, "synth_ms": (time.perf_counter() - t0) * 1000})

    scope = np.frombuffer(scope_shm, dtype=np.float32)
    st = np.frombuffer(stats_shm, dtype=np.float64)
    serial_of: dict = {}
    hits = {r: 0 for r in ROLES}
    running = [True]

    def telemetry():
        tick = 0
        sn = eng.snapshot()
        while running[0]:
            tick += 1
            if tick % 8 == 0:              # latency/CPU statistics ~10x per second is plenty
                sn = eng.snapshot()
            scope[:] = eng.scope
            seq = eng.seq
            while eng.hits:
                role, _ = eng.hits.popleft()
                if role in hits:
                    hits[role] += 1
            vals = {"callbacks": eng.stats.callbacks, "late": sn["late"], "errors": sn["errors"], "voices": sn["voices"],
                    "peak": sn["peak"], "limiter_gain": sn["limiter_gain"], "cb_avg": sn["cb_ms_avg"],
                    "cb_max": sn["cb_ms_max"], "q_avg": sn["queue_ms_avg"], "q_max": sn["queue_ms_max"],
                    "seq_running": 1.0 if seq.running else 0.0, "seq_step": seq.step, "seq_next": seq.next_time,
                    "seq_len": seq.step_len(), "clock": eng.sample_clock, "last_cb": eng._last_cb_t,
                    "pattern_serial": serial_of.get(id(seq.pattern), 0), "wav_frames": eng.record_seconds * eng.sr,
                    "triggers": sn["triggers"], "stolen": sn["stolen"], "block": eng.block, "alive": time.perf_counter(),
                    **{f"hit_{r}": hits[r] for r in ROLES}}
            for k, v in vals.items():
                st[F[k]] = v
            time.sleep(0.012)

    th = threading.Thread(target=telemetry, daemon=True)
    th.start()
    try:
        while True:
            try:
                cmd = conn.recv()
            except (EOFError, OSError):
                break                                     # UI process went away
            op, args = cmd[0], cmd[1:]
            if op == "quit":
                break
            elif op == "trig":
                name, data, gain, pan, chokes, rate, decay = args
                eng.trigger(name, data if data is not None else sg.get(name), gain, pan, chokes, rate, decay)
            elif op == "on":
                eng.note_on(*args)
            elif op == "off":
                eng.note_off(*args)
            elif op == "retune":
                eng.retune(*args)
            elif op == "choke":
                eng.choke(*args[0])
            elif op == "loop":
                name, data, gain = args
                eng.start_loop(name, data if data is not None else sg.get(name), gain)
            elif op == "unloop":
                eng.stop_loop(args[0])
            elif op == "panic":
                eng.panic()
            elif op == "kit":
                eng.set_kit({role: (sg.get(n), g, n) for role, (n, g) in args[0].items()})
            elif op == "params":
                eng.params = args[0]
            elif op == "vmod":
                eng.voice_mod.update(args[0])
            elif op == "bpm":
                eng.bpm = args[0]
            elif op == "volume":
                eng.master_volume = args[0]
            elif op == "seq":
                getattr(eng.seq, args[0])()
            elif op == "pattern":
                p = Pattern.from_dict(args[0])
                serial_of[id(p)] = args[1]
                eng.seq.set_pattern(p, args[2])
            elif op == "rec_start":
                eng.record_start(args[0])
            elif op == "rec_stop":
                eng.record_stop()
    finally:
        running[0] = False
        eng.record_stop()
        eng.stop()
        st[F["alive"]] = -1.0


# ---------------------------------------------------------------- UI side
class _Stats:
    def __init__(self, st):
        self._st = st

    @property
    def peak(self):
        return float(self._st[F["peak"]])

    @property
    def late_callbacks(self):
        return int(self._st[F["late"]])

    @property
    def callbacks(self):
        return int(self._st[F["callbacks"]])


class _VoiceMod(dict):
    def __init__(self, proxy):
        super().__init__()
        self._p = proxy

    def update(self, d=(), **kw):
        d = dict(d, **kw)
        if any(self.get(k) != v for k, v in d.items()):
            super().update(d)
            self._p._send("vmod", d)


class _SeqProxy:
    def __init__(self, proxy):
        self._p = proxy
        self._on = False
        self.patterns: dict = {}
        self._serial = 0
        self._last_pattern = None

    def start(self):
        self._on = True
        self._p._send("seq", "start")

    def stop(self):
        self._on = False
        self._p._send("seq", "stop")

    def toggle(self):
        self._on = not self._on
        self._p._send("seq", "toggle")

    @property
    def is_on(self):
        return self._on

    def set_pattern(self, p, immediate=False):
        self._serial += 1
        self.patterns[self._serial] = p
        if len(self.patterns) > 64:
            self.patterns.pop(min(self.patterns))
        self._last_pattern = p
        self._p._send("pattern", p.to_dict(), self._serial, immediate)

    @property
    def pattern(self):
        s = int(self._p._st[F["pattern_serial"]])
        return self.patterns.get(s) or self._last_pattern

    @property
    def running(self):
        return self._p._st[F["seq_running"]] > 0.5

    @property
    def step(self):
        return int(self._p._st[F["seq_step"]])

    @property
    def next_time(self):
        return float(self._p._st[F["seq_next"]])

    def step_len(self):
        return float(self._p._st[F["seq_len"]]) or 60.0 / 100 / 4 * config.SAMPLE_RATE


class EngineProxy:
    """Same surface as AudioEngine, backed by the audio process."""

    remote = True

    def __init__(self, block: int | None = None, device: str | None = None, volume: float = config.MASTER_VOLUME):
        ctx = mp.get_context("spawn")      # fresh interpreter: no forked SDL/X11 state
        self._scope = ctx.RawArray("f", SCOPE)
        self._stats = ctx.RawArray("d", len(F))
        self._st = np.frombuffer(self._stats, dtype=np.float64)
        self._sc = np.frombuffer(self._scope, dtype=np.float32)
        parent, child = ctx.Pipe()
        self._conn = parent
        self._proc = ctx.Process(target=_serve, args=(child, self._scope, self._stats,
                                                      {"block": block, "device": device, "volume": volume}),
                                 daemon=True, name="dualbeat-audio")
        self._proc.start()
        child.close()
        self.ok = False
        self.error = "audio process starting"
        self.device_name = "starting"
        self.device_reason = ""
        self.driver = "?"
        self.block = block or config.BLOCK_SIZE
        self.sr = config.SAMPLE_RATE
        self.synth_ms = 0.0
        self._volume = volume
        self._params: dict = {}
        self._bpm = 100.0
        self.voice_mod = _VoiceMod(self)
        self.seq = _SeqProxy(self)
        self.stats = _Stats(self._st)
        self._hits_seen = {r: 0 for r in ROLES}
        self._hits: deque = deque(maxlen=128)
        self._lock = threading.Lock()

    # lifecycle
    def wait_ready(self, timeout: float = 20.0) -> bool:
        if self._conn.poll(timeout):
            info = self._conn.recv()
            self.ok, self.error = info["ok"], info["error"]
            self.device_name, self.device_reason = info["device_name"], info["device_reason"]
            self.driver, self.block, self.synth_ms = info["driver"], info["block"], info["synth_ms"]
        else:
            self.ok, self.error = False, "audio process did not start in time"
        return self.ok

    def start(self) -> bool:            # AudioEngine-compatible
        return self.wait_ready()

    def stop(self) -> None:
        try:
            self._send("quit")
        except Exception:
            pass
        self._proc.join(timeout=5)
        if self._proc.is_alive():
            self._proc.terminate()
        self.ok = False

    def _send(self, *cmd) -> None:
        with self._lock:
            try:
                self._conn.send(cmd)
            except (BrokenPipeError, OSError):
                self.ok = False
                self.error = "audio process stopped"

    @property
    def alive(self) -> bool:
        return self._proc.is_alive()

    # commands (the sample arrays stay in the audio process; only names cross the pipe)
    @staticmethod
    def _known(name: str) -> bool:
        from .sound_generator import GENERATORS
        return name in GENERATORS

    def trigger(self, name, data=None, gain=1.0, pan=0.0, chokes=(), rate=1.0, decay=1.0):
        self._send("trig", name, None if self._known(name) else data, gain, pan, tuple(chokes), rate, decay)

    def note_on(self, owner, patch, midis, velocity=1.0, pan=0.0):
        self._send("on", owner, patch, list(midis), velocity, pan)

    def note_off(self, owner):
        self._send("off", owner)

    def retune(self, owner, midis):
        self._send("retune", owner, list(midis))

    def choke(self, *names):
        self._send("choke", names)

    def start_loop(self, name, data=None, gain=1.0):
        self._send("loop", name, None if self._known(name) else data, gain)

    def stop_loop(self, name):
        self._send("unloop", name)

    def panic(self):
        self._send("panic")

    def set_kit(self, kit: dict):
        self._send("kit", {role: (name, g) for role, (_, g, name) in kit.items()})

    def record_start(self, path):
        self._send("rec_start", str(path))

    def record_stop(self):
        self._send("rec_stop")

    @property
    def record_seconds(self) -> float:
        return float(self._st[F["wav_frames"]]) / self.sr

    # state written by the game
    @property
    def params(self):
        return self._params

    @params.setter
    def params(self, p):
        if p != self._params:
            self._params = p
            self._send("params", p)

    @property
    def bpm(self):
        return self._bpm

    @bpm.setter
    def bpm(self, v):
        if v != self._bpm:
            self._bpm = v
            self._send("bpm", v)

    @property
    def master_volume(self):
        return self._volume

    @master_volume.setter
    def master_volume(self, v):
        self._volume = v
        self._send("volume", v)

    # state read by the UI
    @property
    def scope(self) -> np.ndarray:
        return self._sc.copy()

    @property
    def hits(self) -> deque:
        for r in ROLES:
            n = int(self._st[F[f"hit_{r}"]])
            new = n - self._hits_seen[r]
            if new > 0:
                self._hits.extend([(r, 1.0)] * min(new, 4))
                self._hits_seen[r] = n
        return self._hits

    @property
    def sample_clock(self) -> int:
        return int(self._st[F["clock"]])

    @property
    def _last_cb_t(self) -> float:
        return float(self._st[F["last_cb"]])     # perf_counter is CLOCK_MONOTONIC: comparable across processes

    @property
    def active_voices(self) -> int:
        return int(self._st[F["voices"]])

    def snapshot(self) -> dict:
        st = self._st
        period = 1000.0 * self.block / self.sr
        return {"ok": self.ok and self.alive, "error": self.error, "block": self.block, "block_ms": period,
                "voices": int(st[F["voices"]]), "triggers": int(st[F["triggers"]]), "queue_ms_avg": st[F["q_avg"]],
                "queue_ms_max": st[F["q_max"]], "cb_ms_avg": st[F["cb_avg"]], "cb_ms_max": st[F["cb_max"]],
                "cb_load": st[F["cb_avg"]] / period, "late": int(st[F["late"]]), "errors": int(st[F["errors"]]),
                "last_error": "", "stolen": int(st[F["stolen"]]), "peak": st[F["peak"]],
                "limiter_gain": st[F["limiter_gain"]], "est_engine_ms": st[F["q_avg"]] + 2 * period}
