"""Scenarios: what a reefer's sensors report over time, as a sequence of phases.

A scenario file is YAML:

    name: sustained-breach
    description: The reefer fails for 90 s, so the detector confirms a breach and later resolves it.
    interval_seconds: 5          # one reading per device per interval
    humidity_percent: 62         # omit or null for devices without a humidity sensor
    jitter_celsius: 0.1          # standard deviation of the noise added to each temperature
    door_sensor: true            # devices report the state of the door; omit for devices without a door sensor
    route:                       # positions move along the route at a constant speed over the scenario
      from: {lat: 10.7627, lng: 106.7429}
      via:                       # optional points on the way
        - {lat: 10.7535, lng: 106.7409}
      to: {lat: 10.7296, lng: 106.7188}
    phases:
      - name: pre-cooled
        duration_seconds: 60
        temperature: 4.5         # constant, or {start: 9.5, end: 11.0} for a linear change
      - name: unloading
        duration_seconds: 120
        temperature: {start: 4.5, end: 6.0}
        door_open: true          # needs a door sensor
      - name: sensor offline
        duration_seconds: 20
        silent: true             # no readings during the phase
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from itertools import pairwise
from pathlib import Path
from typing import Any

import yaml

# Default route: by road from a cold store to a store hub in Ho Chi Minh City (geometry © OpenStreetMap contributors).
DEFAULT_ROUTE = (
    (10.7627, 106.7429),
    (10.7615, 106.7433),
    (10.7596, 106.7458),
    (10.7535, 106.7409),
    (10.7532, 106.7400),
    (10.7527, 106.7265),
    (10.7517, 106.7242),
    (10.7504, 106.7230),
    (10.7491, 106.7222),
    (10.7474, 106.7218),
    (10.7375, 106.7216),
    (10.7345, 106.7213),
    (10.7320, 106.7201),
    (10.7303, 106.7181),
    (10.7296, 106.7188),
)


class ScenarioError(ValueError):
    """A scenario file that cannot be replayed."""


@dataclass(frozen=True)
class Point:
    lat: float
    lng: float


@dataclass(frozen=True)
class Phase:
    name: str
    duration_seconds: float
    temperature_start: float
    temperature_end: float
    silent: bool = False
    door_open: bool = False

    def temperature_at(self, elapsed: float) -> float:
        """Return the temperature elapsed seconds into the phase, before noise."""
        fraction = min(max(elapsed / self.duration_seconds, 0.0), 1.0)
        return self.temperature_start + (self.temperature_end - self.temperature_start) * fraction


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    interval_seconds: float
    humidity_percent: float | None
    jitter_celsius: float
    route: tuple[Point, ...]
    phases: tuple[Phase, ...]
    door_sensor: bool = False

    @property
    def duration_seconds(self) -> float:
        return sum(p.duration_seconds for p in self.phases)

    def position_at(self, progress: float) -> Point:
        """Return the position after a fraction of the route's length, from 0 to 1."""
        legs = list(pairwise(self.route))
        lengths = [_length(a, b) for a, b in legs]
        remaining = min(max(progress, 0.0), 1.0) * sum(lengths)
        for (a, b), length in zip(legs, lengths, strict=True):
            if length > 0 and remaining <= length:
                fraction = remaining / length
                return Point(a.lat + (b.lat - a.lat) * fraction, a.lng + (b.lng - a.lng) * fraction)
            remaining -= length
        return self.route[-1]


def _length(a: Point, b: Point) -> float:
    """Return the length of a leg in degrees of latitude; a flat-earth estimate is enough within a city."""
    return math.hypot(b.lat - a.lat, (b.lng - a.lng) * math.cos(math.radians((a.lat + b.lat) / 2)))


def _bundled_dir() -> Traversable:
    return resources.files("veritrace_simulator") / "scenarios"


def bundled() -> list[str]:
    """Return the names of the scenarios that ship with the simulator."""
    return sorted(Path(entry.name).stem for entry in _bundled_dir().iterdir() if entry.name.endswith(".yaml"))


def load(name_or_path: str) -> Scenario:
    """Load a bundled scenario by name, or a scenario file by path."""
    if name_or_path in bundled():
        text = _bundled_dir().joinpath(f"{name_or_path}.yaml").read_text(encoding="utf-8")
    else:
        path = Path(name_or_path)
        if not path.is_file():
            raise ScenarioError(f"{name_or_path!r} is neither a bundled scenario ({', '.join(bundled())}) nor a file")
        text = path.read_text(encoding="utf-8")
    return parse(text)


def parse(text: str) -> Scenario:
    """Parse and validate a scenario document."""
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise ScenarioError(f"invalid YAML: {err}") from err
    if not isinstance(doc, dict):
        raise ScenarioError("a scenario is a mapping")
    _only(
        doc,
        "scenario",
        {
            "name",
            "description",
            "interval_seconds",
            "humidity_percent",
            "jitter_celsius",
            "door_sensor",
            "route",
            "phases",
        },
    )

    name = _require(doc, "name", str, "scenario")
    interval = _positive(_require(doc, "interval_seconds", (int, float), "scenario"), "interval_seconds")
    humidity = doc.get("humidity_percent")
    if humidity is not None and (not _number(humidity) or not 0 <= humidity <= 100):
        raise ScenarioError("humidity_percent must be a number from 0 to 100, or null")
    jitter = doc.get("jitter_celsius", 0.1)
    if not _number(jitter) or jitter < 0:
        raise ScenarioError("jitter_celsius must be a number of at least 0")
    door_sensor = _flag(doc, "door_sensor", "scenario")

    points = tuple(Point(*p) for p in DEFAULT_ROUTE)
    if "route" in doc:
        route = doc["route"]
        if not isinstance(route, dict):
            raise ScenarioError("route must be a mapping with from and to")
        _only(route, "route", {"from", "via", "to"})
        via = route.get("via", [])
        if not isinstance(via, list):
            raise ScenarioError("route.via must be a list of points")
        points = (
            _point(_require(route, "from", dict, "route"), "route.from"),
            *(_point(p, f"route.via[{i}]") for i, p in enumerate(via)),
            _point(_require(route, "to", dict, "route"), "route.to"),
        )

    raw_phases = _require(doc, "phases", list, "scenario")
    if not raw_phases:
        raise ScenarioError("phases must not be empty")
    phases = tuple(_phase(p, i) for i, p in enumerate(raw_phases))
    if not door_sensor and any(p.door_open for p in phases):
        raise ScenarioError("a phase with door_open needs a scenario with door_sensor: true")
    return Scenario(
        name=name,
        description=doc.get("description", ""),
        interval_seconds=float(interval),
        humidity_percent=None if humidity is None else float(humidity),
        jitter_celsius=float(jitter),
        route=points,
        phases=phases,
        door_sensor=door_sensor,
    )


def _phase(raw: Any, index: int) -> Phase:
    where = f"phases[{index}]"
    if not isinstance(raw, dict):
        raise ScenarioError(f"{where} must be a mapping")
    _only(raw, where, {"name", "duration_seconds", "temperature", "silent", "door_open"})
    name = raw.get("name", f"phase {index + 1}")
    duration = _positive(_require(raw, "duration_seconds", (int, float), where), f"{where}.duration_seconds")
    silent = _flag(raw, "silent", where)
    door_open = _flag(raw, "door_open", where)
    temperature = raw.get("temperature")
    if temperature is None and silent:
        start = end = 0.0
    elif _number(temperature):
        start = end = float(temperature)
    elif isinstance(temperature, dict):
        _only(temperature, f"{where}.temperature", {"start", "end"})
        start = _require(temperature, "start", (int, float), f"{where}.temperature")
        end = _require(temperature, "end", (int, float), f"{where}.temperature")
    else:
        raise ScenarioError(f"{where}.temperature must be a number or a mapping with start and end")
    for value in (start, end):
        if not -50 <= value <= 80:
            raise ScenarioError(f"{where}.temperature must stay within -50…80 °C, the range devices may report")
    return Phase(str(name), float(duration), float(start), float(end), silent, door_open)


def _point(raw: Any, where: str) -> Point:
    if not isinstance(raw, dict):
        raise ScenarioError(f"{where} must be a mapping with lat and lng")
    _only(raw, where, {"lat", "lng"})
    lat = _require(raw, "lat", (int, float), where)
    lng = _require(raw, "lng", (int, float), where)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ScenarioError(f"{where} is not a WGS-84 coordinate")
    return Point(float(lat), float(lng))


def _flag(doc: dict, key: str, where: str) -> bool:
    value = doc.get(key, False)
    if not isinstance(value, bool):
        raise ScenarioError(f"{where}.{key} must be true or false")
    return value


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _require(doc: dict, key: str, kind: type | tuple[type, ...], where: str) -> Any:
    if key not in doc:
        raise ScenarioError(f"{where} lacks {key}")
    value = doc[key]
    if not isinstance(value, kind) or isinstance(value, bool):
        raise ScenarioError(f"{where}.{key} has the wrong type")
    return value


def _positive(value: float, where: str) -> float:
    if value <= 0:
        raise ScenarioError(f"{where} must be positive")
    return value


def _only(doc: dict, where: str, allowed: set[str]) -> None:
    unknown = set(doc) - allowed
    if unknown:
        raise ScenarioError(f"{where} has unknown keys: {', '.join(sorted(map(str, unknown)))}")
