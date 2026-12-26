# IoT fleet simulator

Replays cold-chain scenarios as device readings over MQTT, so that the telemetry service can be exercised
without hardware. Each simulated device publishes one reading per interval to
`veritrace/v1/devices/{device_id}/telemetry`, in the payload format of
[messaging.md §1](https://github.com/veritrace-platform/veritrace/blob/main/docs/contracts/messaging.md#1-mqtt-device-telemetry).
It connects as the development user `fleet-simulator`, which may publish for any device.

## Scenarios

The scenarios are written for goods kept at 2–8 °C, the bounds of chilled products such as fresh milk. The
breach rules they exercise are in
[cold-chain-monitoring.md](https://github.com/veritrace-platform/veritrace/blob/main/docs/domain/cold-chain-monitoring.md).

| Scenario | What happens | Expected outcome |
| --- | --- | --- |
| `normal` | 4–5 °C for five minutes | No excursion |
| `short-excursion` | A door opens for 25 s | Excursion shorter than 30 s; no breach |
| `sustained-breach` | The compressor fails for 90 s | Breach confirmed 30 s into the excursion, resolved when the temperature recovers |
| `sensor-gap` | Two 20 s excursions with 20 s of silence between them | The gap ends the episode; no breach |
| `gradual-warming` | Cooling fades and the load warms 0.75 °C per minute | An excursion warning minutes ahead, then a breach; the warning closes as `BREACHED` with its lead time |
| `door-opening` | A door stays open for three minutes, up to 7.2 °C | A warning, cleared when the load cools back; no breach |
| `door-opening-sensor` | A door that its sensor reports open for 160 s, up to 6.9 °C | No warning: the open door explains the rise, and it is closed in time |
| `door-left-open` | The door sensor reports a door left open; the load warms 0.9 °C per minute | A warning about a minute ahead that names the open door, then a breach |
| `reefer-failure` | The unit fails for three hours at 22 °C (4 h 20 min in all) | A warning, a breach of hours, and the shelf life drops to `REDUCED` (about 12 h of extra aging at Q10 3); replay it with `--backdate 4h30m` |

The warnings and shelf-life rules are in
[cold-chain-monitoring.md §7–§8](https://github.com/veritrace-platform/veritrace/blob/main/docs/domain/cold-chain-monitoring.md#7-excursion-warnings).

Devices have a door sensor only in the scenarios that say so (`door_sensor: true`); their readings then carry
`door_open`.

A scenario is a YAML file of phases; see `src/veritrace_simulator/scenario.py` for the format. Pass a path
instead of a name to replay your own.

## Running

Readings are evaluated only for shipments that exist, so pass the SSCC of a shipment created through the core
API. Any valid SSCC is stored.

```bash
# In the compose network (from platform-infrastructure):
make simulate SCENARIO=sustained-breach SSCC=089300010000000018
make simulate SCENARIO=normal SSCC="089300010000000018 089345670000000017" ARGS="--devices-per-shipment 2 --loop"

# On the host:
cd simulator
MQTT_PASSWORD=simulator-dev uv run veritrace-simulator run sustained-breach --sscc 089300010000000018
uv run veritrace-simulator run sensor-gap --sscc 089300010000000018 --dry-run   # print instead of publishing
make simulate SCENARIO=reefer-failure SSCC=089300010000000018 ARGS="--backdate 4h30m"   # hours of journey in seconds
```

| Option | Effect |
| --- | --- |
| `--sscc` | Shipment to report on; repeatable |
| `--devices-per-shipment` | Devices on each shipment (default 1); their readings are staggered within the interval |
| `--loop` | Repeat the scenario until stopped |
| `--ticks` | Stop after this many intervals |
| `--seed` | Make the temperature noise reproducible |
| `--backdate` | Start this long ago, such as `20m` or `4h30m` (at most `23h`): readings already due are published at once with their past times, and the rest follow in real time |
| `--dry-run` | Print the readings at once instead of publishing them |

## Steering a fault live

`live` publishes for one vehicle until it is stopped, and keys switch faults on and off while it runs. Use it to try
the warnings and breaches on a shipment that is open in the dashboard:

```bash
make simulate-live SSCC=089300010000000018
```

| Key | Effect |
| --- | --- |
| `f` | The cooling fades: +0.75 °C per minute, so a warning comes minutes ahead |
| `b` | The cooling fails at once: a breach within a minute |
| `n` | The cooling works again and pulls the load back to 4.5 °C |
| `d` | Open or close the door: +0.9 °C per minute while it is open |
| `s` | Switch the sensor off or on |
| `h`, `q` | Show the keys; quit |

A warning needs 12 readings first, a minute at the default interval of 5 seconds (`--interval`, 1 to 10).

## Connection

The broker connection comes from `MQTT_URL` (default `mqtt://localhost:1883`), `MQTT_USERNAME` (default
`fleet-simulator`), and `MQTT_PASSWORD`. A reading counts as published once the broker acknowledges it: readings that
were sent while the broker restarted are sent again after the reconnect.

## Development

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest
```
