"""End-to-end controller path test using an SDL *virtual* gamepad (no hardware needed).

Exercises: hotplug add -> GameController open -> button events -> logical names ->
analog dead zones -> disconnect (held buttons released) -> reconnect.
It cannot prove your physical DualSense's mapping; scripts/controller_test.py --check does that.
"""
import ctypes
import os
import time
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

from app import controller_mapping as cm  # noqa: E402
from app.audio_engine import _sdl_lib  # noqa: E402
from app.input_manager import InputManager  # noqa: E402


class SDL_VirtualJoystickDesc(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint16), ("type", ctypes.c_uint16), ("naxes", ctypes.c_uint16),
        ("nbuttons", ctypes.c_uint16), ("nhats", ctypes.c_uint16), ("vendor_id", ctypes.c_uint16),
        ("product_id", ctypes.c_uint16), ("padding", ctypes.c_uint16), ("button_mask", ctypes.c_uint32),
        ("axis_mask", ctypes.c_uint32), ("name", ctypes.c_char_p), ("userdata", ctypes.c_void_p),
        ("Update", ctypes.c_void_p), ("SetPlayerIndex", ctypes.c_void_p), ("Rumble", ctypes.c_void_p),
        ("RumbleTriggers", ctypes.c_void_p), ("SetLED", ctypes.c_void_p), ("SendEffect", ctypes.c_void_p),
    ]


class VirtualPad:
    """A fake standard gamepad: button i == SDL_GameControllerButton i, axis i == SDL axis i."""

    def __init__(self, lib):
        self.lib = lib
        lib.SDL_JoystickAttachVirtualEx.argtypes = [ctypes.POINTER(SDL_VirtualJoystickDesc)]
        lib.SDL_JoystickOpen.restype = ctypes.c_void_p
        lib.SDL_JoystickOpen.argtypes = [ctypes.c_int]
        lib.SDL_JoystickSetVirtualButton.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint8]
        lib.SDL_JoystickSetVirtualAxis.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int16]
        lib.SDL_JoystickDetachVirtual.argtypes = [ctypes.c_int]
        lib.SDL_JoystickClose.argtypes = [ctypes.c_void_p]
        self.desc = SDL_VirtualJoystickDesc(version=1, type=1, naxes=6, nbuttons=21, nhats=0,
                                            name=b"DualBeat Virtual Pad")
        self.index = lib.SDL_JoystickAttachVirtualEx(ctypes.byref(self.desc))
        assert self.index >= 0, "SDL virtual joystick not supported"
        self.handle = lib.SDL_JoystickOpen(self.index)

    def button(self, b, down):
        self.lib.SDL_JoystickSetVirtualButton(self.handle, b, 1 if down else 0)

    def axis(self, a, v):
        self.lib.SDL_JoystickSetVirtualAxis(self.handle, a, int(v))

    def detach(self):
        self.lib.SDL_JoystickClose(self.handle)
        self.lib.SDL_JoystickDetachVirtual(self.index)


def pump(inp, frames=6):
    out = []
    for _ in range(frames):
        out += inp.poll()
        time.sleep(0.005)
    return out


class TestVirtualController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        pygame.joystick.init()
        cls.lib = _sdl_lib()

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def _activate_virtual(self, inp) -> int:
        """Find the virtual pad and make it active. Real controllers may also be
        plugged in (and a real DualSense is preferred by default), so select it explicitly."""
        ids = [i for i, p in inp.pads.pads.items() if p.raw_name == "DualBeat Virtual Pad"]
        self.assertEqual(len(ids), 1, "virtual pad was not picked up by hotplug")
        self.assertTrue(inp.pads.select(ids[0]))
        return ids[0]

    def test_full_lifecycle(self):
        inp = InputManager()
        real_pads = set(inp.pads.pads)  # any physical controllers that happen to be plugged in

        pad = VirtualPad(self.lib)
        pump(inp)
        vid = self._activate_virtual(inp)
        self.assertTrue(inp.pads.connected, inp.pads.status_msg)
        self.assertEqual(inp.pads.active.backend, "SDL GameController")

        # every face button -> correct logical name, on press
        expected = {pygame.CONTROLLER_BUTTON_A: cm.CROSS, pygame.CONTROLLER_BUTTON_B: cm.CIRCLE,
                    pygame.CONTROLLER_BUTTON_X: cm.SQUARE, pygame.CONTROLLER_BUTTON_Y: cm.TRIANGLE,
                    pygame.CONTROLLER_BUTTON_LEFTSHOULDER: cm.L1, pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: cm.R1,
                    pygame.CONTROLLER_BUTTON_DPAD_UP: cm.UP, pygame.CONTROLLER_BUTTON_DPAD_LEFT: cm.LEFT}
        for sdl_b, name in expected.items():
            pad.button(sdl_b, True)
            ev = pump(inp, 3)
            pad.button(sdl_b, False)
            ev += pump(inp, 3)
            downs = [e.button for e in ev if e.down]
            self.assertEqual(downs, [name], f"sdl button {sdl_b}")
            self.assertEqual(len(ev), 2, "exactly one down + one up (no double handling)")

        # 5 taps arriving between two frames (each tap = its own USB report) must not be lost
        for _ in range(5):
            pad.button(pygame.CONTROLLER_BUTTON_A, True)
            self.lib.SDL_JoystickUpdate()
            pad.button(pygame.CONTROLLER_BUTTON_A, False)
            self.lib.SDL_JoystickUpdate()
        hits = sum(1 for e in pump(inp, 3) if e.down and e.button == cm.CROSS)
        self.assertGreaterEqual(hits, 5, "fast taps between frames were dropped")

        # analog: dead zone at rest, full range at the edge, triggers 0..1
        pad.axis(pygame.CONTROLLER_AXIS_LEFTX, 2000)   # ~0.06 = drift
        pad.axis(pygame.CONTROLLER_AXIS_RIGHTY, -32768)
        pad.axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT, 32767)
        pump(inp, 3)
        ax = inp.state.axes
        self.assertEqual(ax["LX"], 0.0)
        self.assertLess(ax["RY"], -0.99)
        self.assertGreater(ax["R2"], 0.99)
        self.assertEqual(ax["L2"], 0.0)

        # disconnect while holding a button -> release event, status warning, no crash
        pad.button(pygame.CONTROLLER_BUTTON_B, True)
        pump(inp, 3)
        self.assertIn(cm.CIRCLE, inp.state.held)
        pad.detach()
        ev = pump(inp)
        self.assertNotIn(vid, inp.pads.pads)
        self.assertNotIn(cm.CIRCLE, inp.state.held)
        self.assertTrue(any(e.button == cm.CIRCLE and not e.down for e in ev))
        if real_pads:
            # falls back to the physical controller instead of going silent
            self.assertTrue(inp.pads.connected)
            self.assertIn(inp.pads.active.instance_id, real_pads)
        else:
            self.assertFalse(inp.pads.connected)
            self.assertIn("DISCONNECTED", inp.pads.status_msg)
            self.assertEqual(inp.state.axes["R2"], 0.0)

        # reconnect
        pad2 = VirtualPad(self.lib)
        pump(inp)
        self._activate_virtual(inp)
        self.assertTrue(inp.pads.connected)
        pad2.button(pygame.CONTROLLER_BUTTON_Y, True)
        self.assertIn(cm.TRIANGLE, [e.button for e in pump(inp, 3) if e.down])
        pad2.detach()
        pump(inp)
        inp.pads.shutdown()


class TestPluggedInAtStartup(unittest.TestCase):
    """Regression: a pad present at launch gets a DEVICEADDED event *after* the startup
    scan. Handling it used to close the real handle, so sticks/triggers read 0 forever."""

    @classmethod
    def setUpClass(cls):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        pygame.joystick.init()
        cls.lib = _sdl_lib()

    def test_sticks_still_work_after_startup_events(self):
        import app.controller as ctl

        closed = []
        orig_close = ctl.Pad.close
        ctl.Pad.close = lambda self: (closed.append(self.raw_name), orig_close(self))
        try:
            pad = VirtualPad(self.lib)             # plugged in BEFORE the app starts
            inp = InputManager()                   # startup scan opens it
            vid = [i for i, p in inp.pads.pads.items() if p.raw_name == "DualBeat Virtual Pad"][0]
            inp.pads.select(vid)
            pump(inp, 8)                           # SDL now delivers the DEVICEADDED event for it
        finally:
            ctl.Pad.close = orig_close
        # Root cause: a second handle was opened and closed for an already-open pad. Whether
        # that also killed the real handle depended on pygame's object reuse (it did on the
        # user's DualSense), so test the cause itself: no handle may be closed here.
        self.assertEqual(closed, [], "an already-open controller was re-opened and closed")
        p = inp.pads.pads[vid]
        self.assertTrue(p.ctrl.get_init(), "the app closed its own controller handle")
        pad.axis(pygame.CONTROLLER_AXIS_LEFTX, -32768)
        pad.axis(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 32767)
        pump(inp, 3)
        self.assertLess(inp.state.axes["LX"], -0.99)
        self.assertGreater(inp.state.axes["L2"], 0.99)
        pad.detach()
        pump(inp)
        inp.pads.shutdown()


if __name__ == "__main__":
    unittest.main()
