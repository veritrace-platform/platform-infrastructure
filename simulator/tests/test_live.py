import threading

import pytest

from veritrace_simulator import cli, live, scenario
from veritrace_simulator.fleet import devices_for

SSCC = "089300010000000018"


class Recorder:
    def __init__(self):
        self.payloads = []

    def publish(self, topic, payload):
        self.payloads.append(payload)

    def close(self):
        pass


def play(keys, seconds=600, interval=5.0):
    """Run live mode with keys pressed at given seconds, on a clock that only waiting moves, and return the readings."""
    now = [1_000.0]
    pending = sorted(keys.items())
    stop = threading.Event()

    def read_key(timeout):
        if pending and pending[0][0] <= now[0] - 1_000.0 + timeout:
            at, key = pending.pop(0)
            now[0] = max(now[0], 1_000.0 + at)
            return key
        now[0] += timeout
        if now[0] >= 1_000.0 + seconds:
            stop.set()
        return None

    recorder = Recorder()
    devices = devices_for([SSCC], 1, interval, seed=5)
    route = scenario.load("normal")
    assert (
        live.run(devices, recorder, stop, read_key, interval_seconds=interval, route=route, clock=lambda: now[0]) == 0
    )
    return [((p["ts"] - 1_000_000) / 1000, p) for p in recorder.payloads]


def test_a_steady_reefer_reports_its_set_point():
    readings = play({}, seconds=60)
    assert [t for t, _ in readings] == [5.0 * n for n in range(13)]
    assert all(abs(p["temperature_c"] - live.SET_POINT_CELSIUS) < 0.5 and not p["door_open"] for _, p in readings)


def test_a_failure_breaches_within_a_minute_and_recovers():
    readings = play({12: "b", 60: "n"}, seconds=600)
    first_above = next(t for t, p in readings if p["temperature_c"] > 8)
    assert 12 < first_above <= 60
    assert readings[-1][1]["temperature_c"] < 5


def test_fading_cooling_warms_minutes_before_the_bound():
    readings = play({30: "f"}, seconds=420)
    first_above = next(t for t, p in readings if p["temperature_c"] > 8)
    assert 240 < first_above - 30 < 320


def test_the_door_toggles():
    readings = play({30: "d", 90: "d"}, seconds=180)
    opened = [t for t, p in readings if p["door_open"]]
    assert opened == [30.0 + 5 * n for n in range(12)]
    assert max(p["temperature_c"] for _, p in readings) > 5


def test_a_silent_sensor_reports_nothing():
    times = [t for t, _ in play({30: "s", 60: "s"}, seconds=90)]
    assert not [t for t in times if 30 <= t < 60]
    assert [t for t in times if t >= 60]


def test_q_quits_and_other_keys_do_nothing():
    readings = play({7: "x", 8: "h", 21: "q"}, seconds=600)
    assert len(readings) == 5


def test_live_mode_needs_a_terminal(monkeypatch):
    monkeypatch.setenv("MQTT_PASSWORD", "unused")
    assert cli.main(["live", "--sscc", SSCC]) == 2


@pytest.mark.parametrize("value", ["0", "11", "soon"])
def test_interval_is_bounded(value):
    with pytest.raises(SystemExit):
        cli.main(["live", "--sscc", SSCC, "--interval", value])
