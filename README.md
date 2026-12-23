# Cooling Lab

I built a simulated data center cooling plant with real industrial protocols, then measured where AI and other advanced methods beat simple rules, and where they don't.

![The live screen: a fan fault is started on CRAH-1, the alarm comes up and CRAH-2 speeds up to take over](docs/screen.gif)

*Recorded from the running project, shown at four times real speed.*

## The short version

**The plant is simulated. No real equipment is involved.** The core is what a small site would have:

- **Plant and devices:** a physics model of two server zones, two air handlers (CRAHs), a chiller and a pump. Its devices talk over BACnet/IP, and its power meters over Modbus TCP.
- **Controller:** control loops, interlocks and failover from one CRAH to the other, with every point served over OPC UA.
- **Site server and screen:** alarms, history and a live screen, where eight faults can be started and cleared.

Four additions, each measured against a simpler alternative, all in simulation:

| Addition | Result | Simpler alternative | Takeaway |
|---|---|---|---|
| **Vector-based alerts** flag minutes whose readings, taken together, look unlike normal operation | Caught 192 of 320 faults, with a false alarm about every five days | Basic alarms: 187, with no false alarms | They catch different faults. Together: 245 |
| **Optimizer** picks the water, air and pump settings that should use the least electricity | Saved 6.5% of cooling power on one day | Good fixed settings: 5.9% on the same day | Worth it mainly when the load changes |
| **AI troubleshooter** names the likely cause and cites its readings | Right on 24 of 29 faults | Lookup table: 20 of 29 | Helps before any alarm has come. After one, the free table does just as well |
| **Past incident search** finds similar incidents by meaning and keywords | Right kind in the first three for 46 of 60 questions | Keywords alone: 38 of 60 | Helps when people word the same problem differently |

## How the data travels

```mermaid
flowchart LR
    SIM["Simulated plant<br/>air, water, heat"] -->|private link| DEV["Simulated devices<br/>2 CRAHs, chiller, pump,<br/>hall sensors, 6 meters"]
    DEV <-->|"BACnet/IP<br/>Modbus TCP"| CTL["Controller<br/>loops, interlocks,<br/>failover"]
    CTL -->|OPC UA| SITE["Site server<br/>alarms, history,<br/>vector-based alerts"]
    SITE --> DB[("TimescaleDB")]
    SITE -->|WebSocket| WEB["Screen"]
```

A CRAH is a computer room air handler: a fan and a chilled water coil. The official Ignition trial gateway can also connect to the controller over OPC UA and read live data ([guide](docs/IGNITION.md)).

## Run it

Requires Git and Docker with Compose.

```
git clone https://github.com/neddia/cooling-lab.git && cd cooling-lab
cp .env.example .env && docker compose up -d --build
```

Open <http://127.0.0.1:8080>. The first build takes a few minutes and downloads a 90 MB text model. The **Break something** button starts a fault. The optimizer is off until switched on. Only the AI troubleshooter (the Ask tab) needs an account: a Claude plan or an API key. `docker compose down` stops it.

[docs/USING.md](docs/USING.md) covers overrides, changing load and weather, the test scripts, and connecting a BACnet browser or OPC UA client.

## Design decisions

- **The screen never reads the simulator.** It shows only what the sensors and devices report through the controller, never the simulator's true values. The simulator and the site server are on separate Docker networks, so there is no shortcut. If a device stops answering, its values are marked stale while the rest stay live.
- **Alarms are evaluated on site, by the server next to the controller.** They don't depend on a browser or a cloud link, and they carry on if the database is down. Lost data never clears an alarm.
- **Commands use BACnet's 16 priority levels.** Safety actions write at 5, operators at 8 and normal control at 14. The loops follow an operator's override, so nothing jumps when it is released.
- **The fault buttons bypass the site server.** The basic alarms and the vector-based alerts are never told what was broken, so their results rest only on the readings a real site would have.

## Measured results

**Finding faults:** 320 simulated faults and 100 fault-free days, each with its own IT load and weather. The random seeds were used for nothing else, and the test was run once. The vector-based alerts raised 21 false alarms in the 100 days, and the basic alarms none.

Each minute, 26 sensor readings become one list of numbers (a vector), which is compared with thousands of normal minutes. An alert comes after five minutes in a row that are unlike all of them. The basic alarms were faster on failed fans, frozen sensors and lost devices. The vector-based alerts were better on clogged filters and hot air leaks. Both missed most drifting sensors. [Full results and caveats](docs/RESULTS.md).

**Saving power:** every 15 minutes, the optimizer adjusts the cooling settings to the load and weather, within safe temperature limits.

- **Ordinary days, simulated:** it saved the equivalent of 6.4% of cooling power, averaged over four days and compared with this project's normal controls. That counts the change in the servers' own power, because chips use more when they run warmer.
- **Most of that needs no optimizer.** The fixed settings that saved 5.9% had the advantage of being chosen after seeing that day.
- **Its advantage is following the load.** At full load, in simulation, the same fixed settings saved almost nothing or used up to 1.6% more, while the optimizer saved about 3%. At light load both saved about 14%, but the fixed settings let water flow drop to the point where the chiller shuts itself off.
- **On the running system:** 3.7% and 4.2% in two runs at one steady load, through the real protocols. The plant is still simulated there. The calculation without the protocols gives 3.4%.

[Details](docs/OPTIMIZER.md).

**Naming the cause:** 40 simulated plants, 29 with a fault. The AI troubleshooter and the lookup table were both right on all 11 healthy plants. Of the 9 faults with no alarm yet, the AI found 5 and the table none. The AI found only 1 of 5 hot air leaks, and with a sample this small the overall difference could be chance. [Details](docs/TROUBLESHOOTER.md).

![The Ask tab: a water valve is stuck on CRAH-1, and the AI troubleshooter names the cause and lists the readings behind it](docs/ask.png)

*Part of a real answer, with a stuck valve planted on CRAH-1. The valve's own feedback still said it was open.*

**Finding similar incidents:** starting from the alarms of 113 simulated faults, the right kind of incident was among the first three for 102, against 95 with keywords alone. It found none of the 5 hot air leaks. The 41 past incidents are made up for this project. [Details and design rationale](docs/INCIDENTS.md).

![The Seen before? tab during the same fault, showing similar past incidents with what was seen, found and fixed](docs/seen-before.png)

*The same stuck valve. The first two results are valve faults and the third is not.*

**Tests:** 198 unit tests, plus scripts that check the running stack. One of them stops each service in turn: its readings went stale on the screen's data feed within 5 seconds, and the others stayed good, so an operator never sees an old number shown as live. Both run on GitHub after every push.

## Limits

- Everything is simulated, including the "normal" data behind the vector-based alerts and the past incidents. Data from a real plant is noisier and less complete.
- The model covers one small hall (400 kW) with one chiller and one pump. There is no humidity, no cooling tower, no free cooling and no backup chiller or pump.
- The controller is a Python program with a one-second scan, not a PLC. If it stops, the devices keep their last commands.
- There is no login or encryption on BACnet, Modbus, OPC UA or the screen. The ports are open only to the PC running it. A real site would need network security, user accounts and encryption.
- The Ignition part is the gateway and its connection. The repo has no Ignition operator screens.
- AI tools were used to help build this project.
