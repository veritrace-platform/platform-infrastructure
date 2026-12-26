"""Live mode: one reefer that the operator steers with keys, for trying faults on a running shipment.

The load temperature follows what the operator switches on: a failed or fading cooling unit, or an open door, warms it;
otherwise the unit pulls it back to the set point.
"""

from __future__ import annotations

import logging
import select
import sys
import termios
import threading
import time
import tty
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from veritrace_simulator.fleet import Device, reading
from veritrace_simulator.publisher import Publisher
from veritrace_simulator.scenario import Point, Scenario

log = logging.getLogger("veritrace_simulator")

SET_POINT_CELSIUS = 4.5
# Rates in °C per minute, and how warm a load gets that nothing cools.
FADING_RATE = 0.75
FAILED_RATE = 12.0
DOOR_RATE = 0.9
COOLING_RATE = 3.0
AMBIENT_CELSIUS = 30.0
HUMIDITY_PERCENT = 65.0
JITTER_CELSIUS = 0.1
# One trip along the route; the vehicle then stays at the destination.
TRIP_SECONDS = 1200.0

HELP = """Keys:
  f  the cooling fades: +0.75 °C per minute, so a warning comes minutes ahead
  b  the cooling fails at once: a breach within a minute
  n  the cooling works again: back to 4.5 °C
  d  open or close the door: +0.9 °C per minute while it is open
  s  switch the sensor off or on
  h  show the keys
  q  quit"""


@dataclass
class Reefer:
    """The state that the keys change, and the load temperature that follows from it."""

    temperature: float = SET_POINT_CELSIUS
    unit: str = "working"
    door_open: bool = False
    silent: bool = False

    def press(self, key: str) -> str | None:
        """Apply a key and describe what it did, or return None for a key without a meaning."""
        match key:
            case "f":
                self.unit = "fading"
                return "cooling fades"
            case "b":
                self.unit = "failed"
                return "cooling failed"
            case "n":
                self.unit = "working"
                return "cooling works"
            case "d":
                self.door_open = not self.door_open
                return "door opened" if self.door_open else "door closed"
            case "s":
                self.silent = not self.silent
                return "sensor off" if self.silent else "sensor on"
        return None

    def advance(self, seconds: float) -> None:
        """Move the temperature on by seconds."""
        rate = {"working": 0.0, "fading": FADING_RATE, "failed": FAILED_RATE}[self.unit]
        if self.door_open:
            rate += DOOR_RATE
        minutes = seconds / 60
        if rate > 0:
            self.temperature = min(self.temperature + rate * minutes, AMBIENT_CELSIUS)
        else:
            self.temperature = max(self.temperature - COOLING_RATE * minutes, SET_POINT_CELSIUS)

    @property
    def state(self) -> str:
        parts = [f"cooling {self.unit}"]
        if self.door_open:
            parts.append("door open")
        return ", ".join(parts)


def run(
    devices: list[Device],
    publisher: Publisher,
    stop: threading.Event,
    read_key: Callable[[float], str | None],
    *,
    interval_seconds: float,
    route: Scenario,
    clock: Callable[[], float] = time.time,
) -> int:
    """Publish a reading per device and interval while keys steer the reefer, until q is pressed or stop is set.

    read_key waits up to the given seconds for a key and returns it, or None. The vehicle follows the route of the
    scenario route.
    """
    log.info("%s", HELP)
    reefer = Reefer()
    start = clock()
    tick = 0
    while not stop.is_set():
        due = start + tick * interval_seconds
        while (wait := due - clock()) > 0 and not stop.is_set():
            key = read_key(wait)
            if key == "q":
                return 0
            if key == "h":
                log.info("%s", HELP)
            elif key and (change := reefer.press(key)):
                log.info(">> %s", change)
        if tick:
            reefer.advance(interval_seconds)
        position: Point = route.position_at((due - start) / TRIP_SECONDS)
        if reefer.silent:
            log.info("%-28s silent", reefer.state)
        else:
            messages = [
                reading(
                    device,
                    int(due * 1000),
                    reefer.temperature,
                    position,
                    jitter_celsius=JITTER_CELSIUS,
                    humidity_percent=HUMIDITY_PERCENT,
                    door_open=reefer.door_open,
                )
                for device in devices
            ]
            for message in messages:
                publisher.publish(message.device.topic, message.payload)
            log.info("%-28s %s", reefer.state, ", ".join(f"{m.payload['temperature_c']:.2f}" for m in messages))
        tick += 1
    return 0


@contextmanager
def keyboard() -> Iterator[Callable[[float], str | None]]:
    """Read single keys from the terminal, without waiting for Enter."""
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)

        def read_key(timeout: float) -> str | None:
            ready, _, _ = select.select([fd], [], [], timeout)
            return sys.stdin.read(1).lower() if ready else None

        yield read_key
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
