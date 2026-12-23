# Score: basic alarms against vector-based alerts

The basic alarms check single readings against limits. The [vector-based alerts](DETECTOR.md) compare all the readings of a minute with thousands of normal minutes.

**Neither replaces the other.** The two caught about the same number of faults, but different ones. Together they caught clearly more than either did alone.

- **Basic alarms win** on fan failure, frozen sensors and lost devices: seconds or a minute or two, and no false alarms at all.
- **The vector-based alerts win** on clogging filters, hot air leaks and drifting sensors. The basic alarms never noticed a leak or a drift.
- **The price is false alarms:** about one every five days, where the basic alarms had none.
- **Both miss a lot.** Most mild drifts and leaks went unnoticed by either.

The tables are written by the script and are not edited by hand.

<!-- score: made by services.detector.score, don't edit -->

| Fault | Basic alarms caught | Usual time | Vector-based alerts caught | Usual time | First to catch it (basic / vector-based) | Caught by either |
|---|---|---|---|---|---|---|
| CRAH fan failure | 36 of 40 | 1 min | 32 of 40 | 5 min | 36 / 0 | 36 of 40 |
| Water valve stuck | 40 of 40 | 6 min | 40 of 40 | 5 min | 5 / 35 | 40 of 40 |
| Filter clogging | 16 of 40 | 80 min | 32 of 40 | 40 min | 0 / 32 | 32 of 40 |
| Supply air sensor drifting | 0 of 40 | - | 12 of 40 | 75 min | 0 / 12 | 12 of 40 |
| Sensor frozen | 40 of 40 | 2 min | 34 of 40 | 5 min | 40 / 0 | 40 of 40 |
| Hot air leaking into the cold aisle | 0 of 40 | - | 18 of 40 | 8 min | 0 / 18 | 18 of 40 |
| Pump losing flow | 15 of 40 | 115 min | 24 of 40 | 108 min | 10 / 17 | 27 of 40 |
| Device off the network | 40 of 40 | 10 s | 0 of 40 | - | 40 / 0 | 40 of 40 |
| **All** | 187 of 320 | | 192 of 320 | | | 245 of 320 |

### False alarms

100 simulated days with no fault, each at its own load and weather.

| Method | False alarms | Per day |
|---|---|---|
| Basic alarms | 0 | 0.00 |
| Vector-based alerts | 21 | 0.21 |

### By severity: caught by the basic alarms / by the vector-based alerts, out of 10

| Fault | 25% | 50% | 75% | 100% |
|---|---|---|---|---|
| CRAH fan failure | 6 / 3 | 10 / 9 | 10 / 10 | 10 / 10 |
| Water valve stuck | 10 / 10 | 10 / 10 | 10 / 10 | 10 / 10 |
| Filter clogging | 1 / 7 | 3 / 7 | 8 / 9 | 4 / 9 |
| Supply air sensor drifting | 0 / 0 | 0 / 1 | 0 / 4 | 0 / 7 |
| Sensor frozen | 10 / 8 | 10 / 8 | 10 / 9 | 10 / 9 |
| Hot air leaking into the cold aisle | 0 / 1 | 0 / 3 | 0 / 6 | 0 / 8 |
| Pump losing flow | 3 / 2 | 2 / 4 | 3 / 8 | 7 / 10 |
| Device off the network | 10 / 0 | 10 / 0 | 10 / 0 | 10 / 0 |

### Did "looks most like" name the right fault?

The guess in the first vector-based alert, at the moment it was raised.

| Fault | Right | Most common wrong guess |
|---|---|---|
| CRAH fan failure | 29 of 32 | Hot air leaking into the cold aisle (2) |
| Water valve stuck | 39 of 40 | Pump losing flow (1) |
| Filter clogging | 32 of 32 | - |
| Supply air sensor drifting | 12 of 12 | - |
| Sensor frozen | 30 of 34 | CRAH fan failure (3) |
| Hot air leaking into the cold aisle | 17 of 18 | CRAH fan failure (1) |
| Pump losing flow | 22 of 24 | Hot air leaking into the cold aisle (1) |
| Device off the network | 0 of 0 | - |

### Which basic alarm came first

| Fault | Alarms |
|---|---|
| CRAH fan failure | FAN_MISMATCH 26, FAN_FAIL 10 |
| Water valve stuck | SAT_OFF_SETPOINT 33, CAT_HI 7 |
| Filter clogging | FILTER_DIRTY 16 |
| Sensor frozen | SAT_FROZEN 26, CAT_FROZEN 14 |
| Pump losing flow | FLOW_LO 12, SAT_OFF_SETPOINT 3 |
| Device off the network | LOST 40 |

### Would simpler math have done it?

A fitted formula instead of a search, built from the same normal minutes. Its limit was set the same way.

| Fault | Nearest neighbors caught | Usual time | Formula caught | Usual time |
|---|---|---|---|---|
| CRAH fan failure | 32 of 40 | 5 min | 23 of 40 | 5 min |
| Water valve stuck | 40 of 40 | 5 min | 40 of 40 | 6 min |
| Filter clogging | 32 of 40 | 40 min | 28 of 40 | 48 min |
| Supply air sensor drifting | 12 of 40 | 75 min | 7 of 40 | 106 min |
| Sensor frozen | 34 of 40 | 5 min | 32 of 40 | 9 min |
| Hot air leaking into the cold aisle | 18 of 40 | 8 min | 13 of 40 | 11 min |
| Pump losing flow | 24 of 40 | 108 min | 14 of 40 | 106 min |
| Device off the network | 0 of 40 | - | 0 of 40 | - |

False alarms in the 100 normal days: nearest neighbors 21, formula 11.

<!-- /score -->

## How it was measured

- 320 fault runs: 40 of each kind, at four severities, each with its own IT load, weather and target. Slow faults grow over 2 hours. Each run watches for 6 hours after the fault begins.
- 100 separate days with no fault.
- Every run starts with a fresh plant and 2 hours to settle, so nothing carries over from an earlier fault.
- The seeds were used for nothing else. The library, the limit, the fault patterns and the tuning each had their own. The method was committed before this run, and the run was done once.
- The optimizer was off.
- Both methods watch the same runs. The first alarm of any kind after the fault began counts as a catch, whether or not it names the cause. "Usual time" is the median of the runs that were caught.

## Caveats

- **It ran in one process, not over the networks.** The physics, faults, control logic, alarm rules and vector-based alerts are the same code as in the live stack. The BACnet, Modbus and OPC UA steps between them are left out, and so are their small delays. As a check, the same start-up and the same leak were run both ways. The distance from normal rose and fell alike: it peaked at 59 in both after the start. After the leak was cleared it peaked at 48 live and 52 in one process.
- **Some of the vector-based catches are chance.** At their false alarm rate, about 1 run in 20 would get an alert within 6 hours with no fault at all.
- **Start-ups are not scored.** On the live stack a vector-based alert comes in the first minutes after a start, because a plant that is still settling is not in the library. In the two starts that ran long enough to measure, the plant took 12 to 15 minutes to look normal, and the alert took five more to clear.
- **One alert at a time, and it clears slowly.** After a big leak was removed, the control loops overshot, and the plant stayed unusual for about 25 minutes. The alert stayed with it. A second fault in that time would not raise its own alert. Every scored run has only one fault, so the score doesn't show this.
- **Loads and weather come from the same ranges as the library.** Outside them, expect more false alarms.
- **The frozen sensor alarm is easier here than on a real site.** The simulated sensors always jitter. A real sensor with coarse steps can rightly sit still for minutes, so that rule would need a longer delay.
- **The filter alarm could be better.** It checks the pressure drop alone, which is naturally low at low fan speed. A rule that allows for fan speed should close much of that gap. That hasn't been measured.
- **Real plants are less tidy** than the simulator that made both the library and the test.

To run it again, see [DETECTOR.md](DETECTOR.md).
