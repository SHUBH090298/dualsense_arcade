"""Merges controller + keyboard into one stream of logical button events and one analog state."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import pygame

from . import controller_mapping as cm
from .controller import ControllerManager


@dataclass
class InputEvent:
    button: str
    down: bool
    source: str  # "pad" | "key"
    t: float     # perf_counter when the event was processed


@dataclass
class InputState:
    held: set = field(default_factory=set)
    axes: dict = field(default_factory=lambda: {k: 0.0 for k in cm.AXES})


class InputManager:
    def __init__(self):
        self.pads = ControllerManager()
        self.state = InputState()
        self.quit_requested = False
        self.other_events: list = []

    def poll(self) -> list[InputEvent]:
        """Call once per frame. Drains the SDL queue; returns button events in arrival order."""
        events: list[InputEvent] = []
        self.other_events = []
        for ev in pygame.event.get():
            now = time.perf_counter()
            if ev.type == pygame.QUIT:
                self.quit_requested = True
            elif ev.type in (pygame.KEYDOWN, pygame.KEYUP):
                name = cm.KEYBOARD.get(ev.key)
                if name:
                    events.append(InputEvent(name, ev.type == pygame.KEYDOWN, "key", now))
            else:
                pe_list = self.pads.handle_event(ev)
                for pe in pe_list:
                    events.append(InputEvent(pe.button, pe.down, "pad", now))
                if not pe_list and ev.type in (pygame.VIDEORESIZE, pygame.WINDOWRESIZED, pygame.WINDOWSIZECHANGED):
                    self.other_events.append(ev)

        # Disconnect: release everything the pad was holding so nothing gets "stuck".
        if self.pads.just_disconnected:
            self.pads.just_disconnected = False
            for b in list(self.state.held):
                events.append(InputEvent(b, False, "pad", time.perf_counter()))

        for e in events:
            if e.down:
                self.state.held.add(e.button)
            else:
                self.state.held.discard(e.button)

        self.state.axes = self.pads.read_axes()
        return events
