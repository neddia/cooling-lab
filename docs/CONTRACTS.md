# Shared contracts

The names and message formats that every part of the lab shares.

## Points

`contracts/points.yaml` is the only list of points. A point's id, such as `CRAH-1.SAT`, is used unchanged as:

- the BACnet object name (Modbus has no names, so meters use a register map instead)
- the OPC UA node id (`ns=2;s=CRAH-1.SAT`)
- the key in WebSocket messages

To add a sensor: add it to `points.yaml`, and return its true value from `Plant.sensors()` (and for a command, accept it in `Plant.drive()`). The device, controller, OPC UA server and site server pick it up.

| BACnet device | Instance |
|---|---|
| Controller, and the optimizer's switch `CTRL.OPT_EN` (binary-output 1) | 1000 |
| CRAH-1 | 1001 |
| CRAH-2 | 1002 |
| CH-1, the chiller | 1010 |
| CHWP-1, the pump | 1020 |
| Hall sensors | 1100 |
| Router | 1900 |
| Override tool | 1999 |

Power meters speak Modbus TCP: host `power-meters`, port 502, inside Docker only. Each meter has its own unit id, and its kW is a 32-bit float in input registers 0 and 1, high word first. In `points.yaml` these points have `meter` and `register` instead of `object`, and `load()` gives their device `instance=None` and `protocol="modbus"`.

BACnet network 100 is the devices. Network 200 is outside tools.

## Value, quality, timestamp

Every reading is a `Sample` (`services/common/sample.py`).

| Quality | Meaning | BACnet | OPC UA status |
|---|---|---|---|
| good | Fresh and trustworthy | fault flag clear | Good |
| stale | Was good, but no update for 5 seconds | no answer | UncertainLastUsableValue |
| bad | The device reports a fault, or no reading ever arrived | fault flag set (Modbus: device failure exception) | BadDeviceFailure, no value |

- `ts` is Unix seconds, for when the controller read the value over BACnet or Modbus. It is never refreshed by passing the value on.
- Each stage ages values itself, so a break anywhere downstream still shows.
- Bad never turns into stale. Lost data must never look like normal data.

## Command priorities

| Priority | Who |
|---|---|
| 5 | Safety actions from the controller |
| 8 | Operator overrides |
| 14 | Normal control logic |

The lowest number wins. Writing null releases a level.

## OPC UA

- Endpoint: `opc.tcp://<host>:4840/cooling-lab`, namespace `urn:cooling-lab:controller` (index 2)
- Layout: Objects / CoolingLab / equipment / point
- Each variable has a description and, where it has units, an `EngineeringUnits` property
- Before the first scan, every node reads bad. A client never sees a made-up starting value.
- Read-only. No security or login.

## WebSocket and REST

`GET /api/points`: what each point is and where it comes from. `source` says it in words; `protocol` is `bacnet`, `modbus` or null (made by the controller). `GET /api/snapshot`: the same message as the WebSocket.

`/ws` sends this once a second:

```json
{
  "type": "snapshot",
  "ts": 1798000000.1,
  "controller_link": true,
  "points": {
    "CRAH-1.SAT": {"value": 65.1, "quality": "good", "ts": 1797999999.4}
  }
}
```

New kinds of message get a new `type`, so a client must ignore types it doesn't know. If nothing arrives for 5 seconds, the screen marks every good value stale itself.

### Alarms

`contracts/alarms.yaml` is the only list of alarm rules. `/ws` sends this when a client connects and after every change. `GET /api/alarms` gives the same message. It always holds the full current list, most urgent first, so each message replaces the last.

```json
{
  "type": "alarms",
  "ts": 1798000000.1,
  "alarms": [{
    "id": "0b9c...", "rule": "HALL.A_CAT_HI", "equipment": "HALL",
    "check": "high", "point": "HALL.A_CAT",
    "severity": "warning", "description": "Zone A cold aisle too warm", "state": "unacked",
    "raised_at": 1797999990.2, "acked_at": null, "cleared_at": null,
    "value": 80.9, "limit": 80.6, "no_data": false
  }]
}
```

| State | Meaning |
|---|---|
| unacked | The problem is there and nobody has acknowledged it |
| acked | The problem is there and someone has |
| cleared | It went away before anyone acknowledged it. It stays listed until someone does. |
| normal | Over. Only seen in the history. |

- `severity` is `critical` or `warning`. `check` is `high`, `low`, `mismatch`, `is`, `frozen` or `lost`; `contracts/alarms.yaml` explains each. `value` is the reading when the alarm was raised; on/off is 1/0. If `check` is `mismatch`, `limit` is the allowed difference, not a limit on the value. `point` is null for lost-data alarms.
- `no_data: true` means a reading the rule needs is stale or bad, so the alarm is held. Lost data never clears an alarm.
- `POST /api/alarms/<id>/ack` acknowledges one, using its `id` (not `rule`). It returns the new message, or 404 if there is nothing to acknowledge.
- `GET /api/alarms/history?start=&end=&limit=` lists every alarm that was active in the period, newest first. The default is the last day.
- `GET /api/alarms/rules` lists every rule with its limit, deadband and delay.

### Trends

`GET /api/history?point=CRAH-1.SAT&point=CRAH-1.RAT&start=&end=&max_points=600`. Times are Unix seconds. The default is the last 30 minutes, with up to 12 points per request.

```json
{"start": 0, "end": 1800, "bucket_s": 5,
 "points": {"CRAH-1.SAT": [[0, 65.1, 64.9, 65.3], [5, null, null, null]]}}
```

Each row is `[ts, average, lowest, highest]` for one bucket of `bucket_s` seconds. A row of nulls is a gap in the data: the screen breaks the trend line there instead of drawing across it. On/off points are 1/0. If the database is away, the history routes answer 503, and live values and alarms carry on.

## Database

PostgreSQL with TimescaleDB, reachable only by the site server. Tables are in `services/site/schema.sql`.

- `readings`: one row per new good reading. When data is lost, one row with a null value and quality `stale` or `bad` marks the start of the gap.
- `alarms`: one row each time an alarm was raised, with when it was raised, acknowledged and cleared.

Times and alarm delays are real seconds. If the simulation runs at 60x, a 5 minute delay covers 5 simulated hours. For fault tests, `AlarmEngine.scan(samples, now)` takes any clock, so a script can run it on simulated time.

### Priority arrays

`/ws` sends this once a second. `GET /api/priority-arrays` gives the same message. There is one entry for every command point.

```json
{
  "type": "priority_arrays",
  "ts": 1798000000.1,
  "arrays": {
    "CRAH-1.SF_CMD": {"levels": [null, null, null, null, null, null, null, 80.0, null, null, null, null, null, 52.3, null, null],
                      "quality": "good", "ts": 1797999999.4}
  }
}
```

- `levels` always has 16 entries, priority 1 first. `null` is an empty level. On/off is 1/0. The first entry that isn't null is in control.
- If all 16 are null, the device uses `default` from `/api/points`.
- `levels` is null if the array has never been read. When `quality` is not good, the levels are the last known ones.
- In OPC UA it is a child of the point: `ns=2;s=CRAH-1.SF_CMD.PriorityArray`, 16 doubles, with NaN for an empty level.
- `web/src/PriorityArray.jsx` shows one. It needs `info`, `arrays` and `siteLink` from `useLive()`, and an optional `id`.

### Logic

Why every output the controller drives is what it is. `/ws` sends this once a second. `GET /api/logic` gives the same message. In OPC UA it is JSON text in `ns=2;s=CTRL.LOGIC`.

```json
{
  "type": "logic", "ts": 1798000000.1, "quality": "good",
  "outputs": {
    "CRAH-1.SF_CMD": {
      "value": 52.3, "mode": "loop", "why": "",
      "loop": {"inputs": ["HALL.A_CAT"], "measurement": 72.2, "setpoint": 72.0, "p": 0.8, "i": 51.5, "low": 30, "high": 100},
      "conditions": [{"name": "Fan is proven running", "ok": true, "wait_s": 0}]
    }
  }
}
```

| Mode | Meaning |
|---|---|
| loop | The PI loop: `value` = `p` + `i`, kept between `low` and `high`. With several `inputs`, the highest reading is used. |
| override | Someone stronger than the controller's normal level is driving the command. The loop follows along, so nothing jumps on release. |
| hold | The CRAH has stopped. Its last fan command is held, and the loop is frozen. |
| safety | A safety action at priority 5. `why` says it in words. |
| interlocks | On/off, decided by the `conditions` |
| fixed | A constant setpoint |
| optimizer | The optimizer is choosing this setpoint. The `conditions` of `CH-1.CHWS_SP` always list what it needs before it may. |

- `loop` is null for an output with no loop. In `hold` and `safety`, its numbers are the last ones used, not live ones.
- `value` is what the controller asks for. What the device really does is in the point itself and in its priority array.
- `wait_s` counts down in seconds on a timer condition.

### Faults

The fault buttons have their own small service, `fault-panel`. **The browser calls it directly.** The site server can't reach it, so the basic alarms and the vector-based alerts never learn what was broken. The screen gets its port from `GET /api/config` on the site server, `{"fault_panel_port": 8090}`, and uses the page's own host name (`127.0.0.1` or `localhost`). It has no WebSocket: the screen asks `GET /faults` once a second while the panel is open.

| Request | What it does |
|---|---|
| `GET /faults` | The message below |
| `POST /faults` with `{"kind": "valve_stuck", "target": "CRAH-1", "severity": 0.6}` | Breaks it, and returns the new message. The same kind on the same target replaces the old one. |
| `DELETE /faults?id=<id>` | Clears one. 404 if it isn't active. |
| `DELETE /faults` | Clears all |

```json
{
  "speed": 1.0,
  "kinds": [{"kind": "filter_clog", "name": "Filter clogging", "description": "...",
             "severity_means": "100% is ...", "targets": ["CRAH-1", "CRAH-2"], "slow": true}],
  "active": [{"id": "5f1c...", "kind": "filter_clog", "name": "Filter clogging", "target": "CRAH-1",
              "severity": 0.6, "over_min": 30, "amount": 0.12,
              "started_at": 1798000000.1, "cleared_at": null}],
  "past": []
}
```

- The screen builds its buttons from `kinds`. `severity` is above 0, up to 1. A target is an equipment name (`CRAH-1`), a zone (`HALL.A`) or a point (`HALL.A_CAT`).
- Slow faults grow evenly to `severity` over `over_min` simulated minutes (0 to 1440, default 30). At 10x speed, 30 minutes takes 3 real ones. The rest ignore it. `amount` is how bad it is by now.
- `past` holds the last 50 cleared faults, newest first, without `amount`. Faults live in the simulator's memory, so restarting it clears them.
- Times are Unix seconds. The timeline lines up `started_at` with `raised_at` from the basic alarms and the vector-based alerts.

| Kind | What the plant or device does | Slow |
|---|---|---|
| fan_fail | The fan loses this share of its speed | |
| valve_stuck | The valve jams further shut. Its feedback still follows the command. | |
| filter_clog | The same fan speed moves less air | yes |
| sensor_drift | Supply air sensor reads too cold | yes |
| sensor_frozen | A sensor repeats one number exactly, noise included | |
| hot_air_leak | Hot air gets into the cold aisle | |
| pump_wear | The same pump speed moves less water | yes |
| device_offline | The device stops answering BACnet or Modbus, but carries on with its last commands | |

### Vector-based alerts

They compare each minute of readings with thousands of normal minutes ([DETECTOR.md](DETECTOR.md)). In code and messages they are called `detector`.

`/ws` sends this once a second. `GET /api/detector` gives the same message.

```json
{
  "type": "detector", "ts": 1798000000.1,
  "state": "normal", "why": "",
  "distance": 0.8, "limit": 2.1,
  "alerts": [{
    "id": "9a2e...", "raised_at": 1797999990.2, "cleared_at": null, "distance": 3.4, "limit": 2.1,
    "summary": "CRAH-1 supply air temperature is 69.8 °F. In the most similar normal cases it is 65.0 °F.",
    "readings": [{"point": "CRAH-1.SAT", "value": 69.8, "normal": 65.0, "difference": 4.8, "share": 0.61}],
    "looks_like": [{"kind": "valve_stuck", "name": "Water valve stuck", "similarity": 0.93}]
  }]
}
```

| State | Meaning |
|---|---|
| starting | Not enough readings yet for the first window, or no library |
| normal | The window is like the normal cases in the library |
| unusual | Farther away than `limit`, but not yet for long enough to alert |
| alert | It has lasted. The alert is in `alerts`. |
| blind | A reading it needs is stale or bad, or the database is away. `why` says which. It can't raise and can't clear. |

- `distance` is null when it can't be worked out. It has no units: it says how strange the window is, and only means something next to `limit`.
- `alerts` holds the active alert, if any (never more than one). An alert has no acknowledge. `GET /api/detector/history?start=&end=&limit=` lists all of them, newest first, in the same format. The default is the last day.
- `readings` holds the ones that differ most, biggest first. `share` is its part of the strangeness, 0 to 1.
- `looks_like` is **a guess at the fault** from stored patterns, best first, and can be empty. It is not information from the fault buttons, and the screen presents it as a guess.

### Troubleshooter

Its own small service, `troubleshooter`. **The browser calls it directly**, on `ask_port` from `GET /api/config`, like the fault panel. It reads the site server with GET only. It has no WebSocket: the screen asks once a second while a question is `working`.

| Request | What it does |
|---|---|
| `GET /status` | `{"ready": true, "why": "", "model": "...", "with": "claude-code", "paid": null}`. `why` says what is missing when it isn't ready. `with` is `claude-code` (a Claude plan) or `api` (a paid key), and only then is `paid` filled: `{"spent_today_usd": 0.12, "daily_limit_usd": 1.0}`. |
| `POST /questions` with `{"question": "..."}` | Starts one, 3 to 500 characters. 409 if it is still busy, 429 if the day's money is spent, 503 if it isn't ready. |
| `GET /questions/<id>` | The message below. The last 20 are kept, in memory. |

```json
{
  "id": "7c1e...", "question": "What is wrong?", "asked_at": 1798000000.1,
  "state": "done", "problem": null,
  "steps": [{"tool": "alarms", "input": {"hours": 4}}],
  "reply": {
    "verdict": "problem", "answer": "The CRAH-1 filter is clogged [R5].",
    "causes": [{"cause": "filter_clog", "where": "CRAH-1", "confidence": "high", "why": "... [R5]"}],
    "evidence": [{"reading": "R5", "value": 0.92, "says": "Far above a clean filter"}],
    "not_sure": "", "next_check": "...",
    "facts": {"R5": "CRAH-1.FLT_DP: 0.92 inH2O, usual 0.31, ..."}, "problems": [], "models": ["..."]
  }
}
```

- `state` is `working`, `done` or `failed`; `problem` says why it failed. `verdict` is `problem`, `normal` or `unsure`.
- `facts` holds the words of each cited look-up, written by the program. `problems` lists citations that don't match them: if it isn't empty, the answer is unreliable, and the screen must show a warning.

With `claude-code`, `tools/claude_worker.py` on the PC runs the model, over the same port. `POST /work` fetches the next question, `POST /mcp/<id>` offers the read-only look-ups for that question over MCP, and `POST /work/<id>/done` ends it. The screen doesn't use these.

## Past incidents

`GET /api/incidents/now` finds the past incidents most like the present alarms and alert. `GET /api/incidents/search?text=` does the same for a description of 3 to 500 characters. Both take `limit` (1 to 10, default 3).

```json
{"text": "CRAH-1 fan is told to run but is stopped", "made_up": true, "seen_before": true, "incidents": [
  {"id": "INC-001", "when": "2025-02-11", "where": "CRAH-1", "cause": "fan_fail", "title": "...", "alarms": ["CRAH-1.FAN_FAIL"],
   "saw": "...", "notes": "...", "fix": "...", "alike": 0.62, "same_alarms": ["CRAH-1.FAN_FAIL"]}]}
```

- `made_up` is always true: the whole record is invented for this lab.
- `seen_before` false means that these are the nearest, but not near.
- `alike` is the likeness in meaning, up to 1. The order also counts alarms and keywords.
- With no alarm and no alert, `text` is empty and so is the list. Without the database, or before the record is loaded, the answer is 503.

## Running several copies

Each copy needs its own `.env` with a different project name, ports (including `FAULT_PORT` and `ASK_PORT`), network numbers and database password. `.env.example` lists them.
