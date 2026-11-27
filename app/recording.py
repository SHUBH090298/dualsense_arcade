"""Performance recording and replay, plus WAV capture of the exact audio output.

* EventRecorder: every logical button press/release, stick/trigger movement and
  generated groove, timestamped, plus the starting state. Saved as JSON.
* Replayer: feeds a saved performance back through the normal input handler, so
  bank/mode/BPM changes and notes reproduce exactly.
* WavRecorder: taps the engine's final output (after effects + limiter). The audio
  thread only hands int16 bytes to a queue; a writer thread does the disk I/O.
"""
from __future__ import annotations

import json
import queue
import threading
import time
import wave
from pathlib import Path

import numpy as np

from . import config


def stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


class EventRecorder:
    def __init__(self):
        self.active = False
        self.events: list = []
        self.t0 = 0.0
        self.initial: dict = {}
        self._last_axes = None
        self._last_axes_t = -1.0

    def start(self, initial_state: dict) -> None:
        self.active = True
        self.events = []
        self.t0 = time.perf_counter()
        self.initial = initial_state
        self._last_axes = None

    def add(self, kind: str, **data) -> None:
        if self.active:
            self.events.append({"t": round(time.perf_counter() - self.t0, 4), "k": kind, **data})

    def axes(self, axes: dict) -> None:
        """Log stick/trigger positions at most 50x per second, only when they move."""
        if not self.active:
            return
        now = time.perf_counter() - self.t0
        if now - self._last_axes_t < 0.02:
            return
        r = {k: round(v, 3) for k, v in axes.items()}
        if r != self._last_axes:
            self._last_axes = r
            self._last_axes_t = now
            self.events.append({"t": round(now, 4), "k": "axes", "v": r})

    def stop(self, path: Path) -> Path:
        self.active = False
        data = {"version": 1, "duration": round(time.perf_counter() - self.t0, 3),
                "initial": self.initial, "events": self.events}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, separators=(",", ":")))
        return path


class Replayer:
    def __init__(self):
        self.active = False
        self.data: dict = {}
        self.i = 0
        self.t0 = 0.0
        self.path: Path | None = None

    def load(self, path: Path) -> dict:
        self.data = json.loads(Path(path).read_text())
        self.path = Path(path)
        return self.data

    def start(self) -> None:
        self.active = True
        self.i = 0
        self.t0 = time.perf_counter()

    def stop(self) -> None:
        self.active = False

    @property
    def progress(self) -> float:
        d = self.data.get("duration", 1) or 1
        return min(1.0, (time.perf_counter() - self.t0) / d)

    def due(self) -> list:
        if not self.active:
            return []
        now = time.perf_counter() - self.t0
        ev = self.data.get("events", [])
        out = []
        while self.i < len(ev) and ev[self.i]["t"] <= now:
            out.append(ev[self.i])
            self.i += 1
        if self.i >= len(ev) and now >= self.data.get("duration", 0):
            self.active = False
        return out


def latest_performance() -> Path | None:
    files = sorted(config.PERFORMANCES_DIR.glob("*.json"))
    return files[-1] if files else None


class WavWriter:
    """Writes the engine's final output to a 16-bit WAV. Lives next to the engine (audio
    process). The audio thread only hands int16 bytes to a queue; a thread does disk I/O."""

    MAX_SECONDS = 20 * 60   # safety cap: 20 minutes (~230 MB of 16-bit stereo)

    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.frames = 0
        self.error = ""
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        wf = wave.open(str(path), "wb")
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(config.SAMPLE_RATE)
        self._thread = threading.Thread(target=self._writer, args=(wf,), daemon=True)
        self._thread.start()

    def push(self, block: np.ndarray) -> None:   # audio thread: must be cheap and never block
        if self.frames >= self.MAX_SECONDS * config.SAMPLE_RATE:
            return
        self._q.put((np.clip(block, -1, 1) * 32767).astype("<i2").tobytes())
        self.frames += len(block)

    def _writer(self, wf) -> None:
        try:
            while True:
                item = self._q.get()
                if item is None:
                    break
                wf.writeframes(item)
        except Exception as e:  # disk full etc. -> report, keep the app alive
            self.error = str(e)
        finally:
            wf.close()

    def close(self) -> Path:
        self._q.put(None)
        self._thread.join(timeout=5)
        return self.path


class WavRecorder:
    """UI-side handle: asks the engine (local or in the audio process) to record its output."""

    MAX_SECONDS = WavWriter.MAX_SECONDS

    def __init__(self, engine):
        self.engine = engine
        self.active = False
        self.path: Path | None = None

    @property
    def seconds(self) -> float:
        return self.engine.record_seconds

    def start(self, path: Path) -> None:
        self.path = Path(path)
        self.engine.record_start(self.path)
        self.active = True

    def stop(self) -> Path | None:
        if not self.active:
            return None
        self.active = False
        self.engine.record_stop()
        return self.path
