# Using the lab

The [README](../README.md) covers starting it. This page covers operating it once it runs.

## Try things

| Command | What it does |
|---|---|
| `docker compose stop crah-1` | Takes the air handler off the network. Bring it back with `start`. |
| `tools/world.sh load_a=200 load_b=200` | Holds the IT load of each zone, 0 to 200 kW. `auto` goes back to the daily pattern. |
| `tools/world.sh outdoor=95` | Holds the outdoor temperature |
| `tools/world.sh speed=60` | Runs time up to 60 times faster. The controller still scans once a real second, so at 60x it reacts more slowly than it would in real life. |
| `tools/override.sh CRAH-2.EN inactive` | Switches off an air handler, as an operator |
| `tools/override.sh CRAH-1.CHWV_CMD 10` | Overrides the water valve over BACnet, as an operator |
| `tools/override.sh CRAH-1.CHWV_CMD release` | Hands the valve back to the controller |
| `tools/capture.sh 20` | Records 20 seconds of traffic to `captures/controller.pcap` for Wireshark |

## Alarms and history

- The rules are in [contracts/alarms.yaml](../contracts/alarms.yaml), with the limit, deadband and delay of each. The site server checks them once a second.
- Lost data never clears an alarm. The alarm is held and marked as having no data, and a separate alarm reports the loss.
- Every new reading is saved about once a second and kept for 30 days. Days that are over are compressed.
- If the database is away, live values and alarms carry on. About an hour of readings waits in memory and is saved when it returns. If the site server itself stops during that time, those readings are lost.
- For a SQL prompt: `docker compose exec db psql -U postgres`

## Faults and vector-based alerts

- **Break something:** the button beside the picture, or `curl -X POST -H 'content-type: application/json' -d '{"kind":"valve_stuck","target":"CRAH-1","severity":0.6}' http://127.0.0.1:8090/faults`. There are eight faults, each with a severity and a clear.
- The fault buttons go to their own small service, which only the browser and the simulator can reach. The basic alarms and the vector-based alerts are never told what was broken.
- **Vector-based alerts** compare each minute of readings with thousands of normal minutes, using pgvector. An alert comes after five minutes in a row that are unlike all of them, and lists in words the readings that don't fit.
- For up to 20 minutes after a start an alert may come, because the plant is still settling. After a big fault is cleared, the alert can stay for about 30 minutes while the control loops recover.

The measured score is in [RESULTS.md](RESULTS.md). [DETECTOR.md](DETECTOR.md) explains how the vector-based alerts work, and why a vector database is a convenience here rather than a need.

## Past incidents

The "Seen before?" tab shows the past incidents most like the present alarms, with what was found and what fixed it. It also accepts a typed description. The 41 incidents are made up for this project. [INCIDENTS.md](INCIDENTS.md) explains the search and what was measured.

## AI troubleshooter

The Ask tab puts a question to an AI model (Claude). It looks up live values, history, alarms and how the equipment is connected, then answers with the readings behind it and how sure it is. A program checks every reading it cites. It requires a Claude plan through Claude Code, or a paid API key. Setup is in [TROUBLESHOOTER.md](TROUBLESHOOTER.md).

## Connect from outside

- **OPC UA client** (such as UaExpert): `opc.tcp://127.0.0.1:4840/cooling-lab`, no security, anonymous. Look under Objects / CoolingLab.
- **BACnet browser** (such as YABE): register as a foreign device with BBMD `127.0.0.1`, port `47809`. Devices 1000, 1001, 1002, 1010, 1020, 1100 and 1900 should answer.
- **Quick BACnet check from Windows, with nothing to install:** `tools/outside_bacnet.ps1`

These ports are open only to the PC running the lab. There is no login, so they are not safe to expose to a network.

## What the controller does

It scans once a second. The logic is in `services/controller/logic.py`.

| Output | Rule |
|---|---|
| CRAH fans | Hold each zone's cold aisle at 72 °F. If one CRAH stops, the other takes over its airflow and controls on the warmer zone. |
| Water valves | Hold supply air at 65 °F. **Interlock:** fan not running, valve shut. |
| Pump | Runs just fast enough to keep the hungriest valve about 80% open |
| Chiller | On while a CRAH wants water, with a minimum time on and off. Its water setpoint is 55 °F. **Interlock:** no water flow, chiller off. |

If a reading is lost, what depends on it goes to a safe setting, usually full cooling. There is one exception: losing the flow reading does not stop the chiller, because a silent sensor would then heat the whole hall. The chiller's own flow switch still protects it.

If the controller itself stops, the devices keep their last commands.

An optional optimizer moves the setpoints to use less electricity. It is off until switched on with `tools/override.sh CTRL.OPT_EN active`. On ordinary simulated days it saved 6.4% of cooling power against these normal controls. Good fixed settings came close on such a day, but not at full load. See [OPTIMIZER.md](OPTIMIZER.md).

## Test it

```
docker compose run --rm --no-deps simulator pytest -q -p no:cacheprovider     # physics, control and data format tests
python3 tools/alarm_test.py                             # overheats the hall, then breaks sensors, site server and database
python3 tools/stale_test.py                             # stops each service, checks its values go stale
python3 tools/optimizer_test.py                         # normal controls against the optimizer, live (about 45 minutes)
python3 tools/fault_test.py                              # breaks things through the fault panel, checks basic and vector-based alerts (about 45 minutes)
python3 tools/control_test.py                           # failover, interlocks and overrides, live (about 4 minutes)
```
