"""Gamepad detection, hot-plugging, dead zones and event translation.

Buttons are taken from the SDL *event queue*, not polled, so a press+release
that happens between two frames is never lost (important for fast drumming).
Analog values are polled once per frame and run through dead zones.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pygame
from pygame._sdl2 import controller as sdl_controller

from . import config
from . import controller_mapping as cm

DUALSENSE_PIDS = {"e60c": "DualSense", "f20d": "DualSense Edge"}  # little-endian in SDL GUIDs
SONY_VID = "4c05"


def radial_deadzone(x: float, y: float, dz: float | None = None) -> tuple[float, float]:
    """Circular dead zone with rescale, so output still reaches 1.0 at full throw."""
    dz = config.STICK_DEADZONE if dz is None else dz
    mag = math.hypot(x, y)
    if mag < dz:
        return 0.0, 0.0
    scale = min(1.0, (mag - dz) / (1.0 - dz)) / mag
    return x * scale, y * scale


def trigger_deadzone(v: float, dz: float | None = None) -> float:
    dz = config.TRIGGER_DEADZONE if dz is None else dz
    if v <= dz:
        return 0.0
    return min(1.0, (v - dz) / (1.0 - dz))


def identify(name: str, guid: str) -> str:
    """Return 'DualSense', 'DualSense Edge', or '' (unknown pad)."""
    g = guid.lower()
    if g[8:12] == SONY_VID:
        model = DUALSENSE_PIDS.get(g[16:20])
        if model:
            return model
    n = name.lower()
    if "dualsense" in n or "ps5" in n:
        return "DualSense"
    return ""


@dataclass
class PadEvent:
    button: str
    down: bool


class Pad:
    """One opened device, either via GameController (mapped) or raw Joystick (fallback)."""

    def __init__(self, device_index: int):
        self.joy = pygame.joystick.Joystick(device_index)
        self.instance_id = self.joy.get_instance_id()
        self.guid = self.joy.get_guid()
        self.raw_name = self.joy.get_name()
        self.ctrl = None
        if sdl_controller.is_controller(device_index):
            self.ctrl = sdl_controller.Controller(device_index)
        self.backend = "SDL GameController" if self.ctrl else "raw joystick (fallback mapping)"
        self.model = identify(self.raw_name, self.guid)
        self.raw_map = None if self.ctrl else cm.load_raw_mapping()
        self.hat_state = {cm.UP: False, cm.DOWN: False, cm.LEFT: False, cm.RIGHT: False}

    @property
    def label(self) -> str:
        return self.model or self.raw_name

    def mapping_string(self) -> str:
        try:
            return str(self.ctrl.get_mapping()) if self.ctrl else ""
        except Exception:
            return ""

    def read_axes(self) -> dict[str, float]:
        raw = {k: 0.0 for k in cm.AXES}
        try:
            if self.ctrl:
                for axis, name in cm.SDL_AXES.items():
                    raw[name] = self.ctrl.get_axis(axis) / 32767.0
            else:
                n = self.joy.get_numaxes()
                for idx, name in self.raw_map["axes"].items():
                    i = int(idx)
                    if i < n:
                        v = self.joy.get_axis(i)
                        if name in ("L2", "R2") and self.raw_map.get("trigger_rest_negative", True):
                            v = (v + 1.0) / 2.0
                        raw[name] = v
        except pygame.error:
            # Handle closed underneath us: reopen it rather than silently reading 0 forever.
            try:
                self.joy.init()
                if self.ctrl is not None:
                    self.ctrl.init()
            except pygame.error:
                pass
        self.last_raw = raw
        lx, ly = radial_deadzone(raw["LX"], raw["LY"])
        rx, ry = radial_deadzone(raw["RX"], raw["RY"])
        return {
            "LX": lx, "LY": ly, "RX": rx, "RY": ry,
            "L2": trigger_deadzone(max(0.0, raw["L2"])),
            "R2": trigger_deadzone(max(0.0, raw["R2"])),
        }

    def close(self) -> None:
        for obj in (self.ctrl, self.joy):
            try:
                if obj is not None:
                    obj.quit()
            except Exception:
                pass


class ControllerManager:
    """Owns the active pad. Survives disconnects and picks a DualSense if several pads are present."""

    def __init__(self):
        if not pygame.joystick.get_init():
            pygame.joystick.init()
        sdl_controller.init()
        self.pads: dict[int, Pad] = {}
        self.active: Pad | None = None
        self.status_msg = "No controller - plug in your DualSense (USB) or use the keyboard"
        self.just_disconnected = False
        # SDL sends DEVICEADDED for pads that were already plugged in at startup,
        # but scan anyway in case events were consumed before we existed.
        for i in range(pygame.joystick.get_count()):
            self._open(i)

    # ------------------------------------------------ hotplug
    def _open(self, device_index: int) -> None:
        # SDL also sends DEVICEADDED for pads that were already plugged in at startup.
        # Check the instance id *before* creating a Pad: pygame returns the same
        # Joystick/Controller object for the same device, so opening and closing a
        # "duplicate" would close the real one (sticks then silently read 0).
        try:
            iid = pygame.joystick.Joystick(device_index).get_instance_id()
        except pygame.error as e:
            self.status_msg = f"Controller found but could not be opened: {e}"
            return
        if iid in self.pads:
            return
        try:
            pad = Pad(device_index)
        except pygame.error as e:
            self.status_msg = f"Controller found but could not be opened: {e}"
            return
        self.pads[pad.instance_id] = pad
        self._choose_active()

    def _close(self, instance_id: int) -> None:
        pad = self.pads.pop(instance_id, None)
        if pad is None:
            return
        was_active = pad is self.active
        pad.close()
        if was_active:
            self.active = None
            self.just_disconnected = True
            self._choose_active()
            if self.active is None:
                self.status_msg = "CONTROLLER DISCONNECTED - reconnect it, keyboard still works"

    def select(self, instance_id: int) -> bool:
        """Make a specific connected pad the active one (e.g. when several are plugged in)."""
        pad = self.pads.get(instance_id)
        if pad is None:
            return False
        self.active = pad
        self.status_msg = f"Connected: {pad.label} via {pad.backend}"
        return True

    def _choose_active(self) -> None:
        if self.active and self.active.instance_id in self.pads:
            return
        pads = sorted(self.pads.values(), key=lambda p: (p.model == "", p.ctrl is None))
        self.active = pads[0] if pads else None
        if self.active:
            self.status_msg = f"Connected: {self.active.label} via {self.active.backend}"

    # ------------------------------------------------ events
    def handle_event(self, ev) -> list[PadEvent]:
        """Translate one pygame event. Returns logical button events for the *active* pad only."""
        t = ev.type
        if t == pygame.JOYDEVICEADDED:
            self._open(ev.device_index)
            return []
        if t == pygame.JOYDEVICEREMOVED:
            self._close(ev.instance_id)
            return []
        pad = self.active
        if pad is None:
            return []
        if t in (pygame.CONTROLLERBUTTONDOWN, pygame.CONTROLLERBUTTONUP):
            if pad.ctrl is None or ev.instance_id != pad.instance_id:
                return []
            name = cm.SDL_BUTTONS.get(ev.button)
            return [PadEvent(name, t == pygame.CONTROLLERBUTTONDOWN)] if name else []
        # Raw joystick events are only used when SDL has no GameController mapping
        # (otherwise every press would be handled twice).
        if pad.ctrl is not None or getattr(ev, "instance_id", None) != pad.instance_id:
            return []
        if t in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
            name = pad.raw_map["buttons"].get(str(ev.button))
            return [PadEvent(name, t == pygame.JOYBUTTONDOWN)] if name else []
        if t == pygame.JOYHATMOTION and ev.hat == pad.raw_map.get("hat", 0):
            hx, hy = ev.value
            want = {cm.LEFT: hx < 0, cm.RIGHT: hx > 0, cm.UP: hy > 0, cm.DOWN: hy < 0}
            out = []
            for b, on in want.items():
                if on != pad.hat_state[b]:
                    pad.hat_state[b] = on
                    out.append(PadEvent(b, on))
            return out
        return []

    def read_axes(self) -> dict[str, float]:
        if self.active is None:
            return {k: 0.0 for k in cm.AXES}
        return self.active.read_axes()

    @property
    def connected(self) -> bool:
        return self.active is not None

    def set_light(self, rgb: tuple[int, int, int]) -> None:
        """DualSense light bar colour (fun later for bank colours). Silently ignored if unsupported."""
        try:
            if self.active and self.active.ctrl:
                self.active.ctrl.set_led(pygame.Color(*rgb))
        except Exception:
            pass

    def rumble(self, low: float, high: float, ms: int) -> None:
        try:
            if self.active and self.active.ctrl:
                self.active.ctrl.rumble(low, high, ms)
        except Exception:
            pass

    def shutdown(self) -> None:
        for p in list(self.pads.values()):
            p.close()
        self.pads.clear()
        self.active = None
