# The optimizer, and what it saved

The optimizer adjusts the cooling settings as load and weather change, to use the least electricity while keeping the servers within temperature limits. The normal controls hold fixed targets, such as 55 °F water, whatever the conditions. The optimizer moves those targets.

**What the results mean:** on an ordinary simulated day it saved 6.4% of cooling power, and good fixed settings would have saved nearly as much. Its advantage is at the extremes. At full load those fixed settings stopped saving, and at light load they let water flow fall to the chiller's shut-off point.

The code is `services/controller/optimizer.py`. It is off until an operator switches it on:

```
tools/override.sh CTRL.OPT_EN active       # and `release` to switch it off
```

It then waits for 10 minutes of healthy data. `CTRL.OPT_ACTIVE` shows when it is choosing the setpoints. `/api/logic` lists its conditions under `CH-1.CHWS_SP`, including any that is holding it back.

## What it moves

It never drives equipment. It moves setpoints, and the normal loops follow them.

| Setpoint | Normal | Range | What it trades |
|---|---|---|---|
| Chilled water temperature | 55 °F | 50 to 63 °F | Warmer: the chiller works less, the pump more |
| Cold aisle temperature, which sets fan speed | 72 °F | 68 to 77 °F | Warmer: slower fans and less water needed, but hotter chips |
| Valve target, which sets pump speed | 80% open | up to 85% | More open: a slower pump, with less in reserve |

The pump's minimum speed also drops from 75% toward 45%, but only while 65 GPM or more still flows. Supply air stays at 65 °F.

Every 15 minutes it works out the cost of every combination from the meters and a rough model, and picks the cheapest. It only changes its mind for 0.3 kW or more.

## Limits

- **Speed:** at most 0.1 °F a minute for both temperatures, 1% a minute for the valve target and 2% a minute for the pump's minimum.
- **Reserve:** it refuses any choice that needs more than 90% fan or pump speed.
- **Back to normal at once** if any reading it uses is lost, a CRAH or the chiller stops, an operator overrides any command, or a limit is near: a cold aisle above 78.5 °F or below 66 °F, supply air 3 °F off, water flow under 48 GPM, or chiller load over 90%. The "too warm" alarm is at 80.6 °F. It stays out until all has been well for 10 minutes.

## Hotter chips

The simulator adds 0.25% to the IT load for each °F of cold aisle above 72 °F, and takes the same off below. A study of two data centers measured 0.35 to 0.5% per °C between 23 and 30 °C ([arXiv 2509.26163](https://www.arxiv.org/abs/2509.26163)), which is 0.19 to 0.28% per °F. Using it below 73 °F is an assumption. Both sides of the comparison use it.

## Measured in simulation

Same physics, weather, IT load and sensor noise. `python tools/compare_optimizer.py` repeats it in under a minute. Average kW:

| Conditions | Cooling, normal | Cooling, optimizer | Change in IT power | Net saved | Net, share of cooling | Water | Hottest aisle |
|---|---|---|---|---|---|---|---|
| day, seed 1 | 77.2 | 73.0 | -0.76 | 5.03 | 6.5% | 58.4 °F | 73.9 °F |
| day, seed 2 | 77.3 | 73.3 | -0.88 | 4.90 | 6.3% | 58.4 °F | 73.5 °F |
| day, seed 3 | 77.2 | 73.1 | -0.88 | 4.96 | 6.4% | 58.4 °F | 74.0 °F |
| day, seed 4 | 77.2 | 73.2 | -0.88 | 4.94 | 6.4% | 58.4 °F | 74.7 °F |
| held 160 kW IT, 55 F outside | 39.8 | 34.5 | -0.60 | 5.96 | 15.0% | 62.5 °F | 68.0 °F |
| held 160 kW IT, 80 F outside | 49.8 | 43.1 | -0.60 | 7.32 | 14.7% | 63.0 °F | 68.0 °F |
| held 160 kW IT, 100 F outside | 63.7 | 55.3 | -0.60 | 8.96 | 14.1% | 63.0 °F | 68.0 °F |
| held 260 kW IT, 55 F outside | 62.4 | 58.1 | -1.63 | 5.87 | 9.4% | 59.5 °F | 69.6 °F |
| held 260 kW IT, 80 F outside | 78.7 | 73.3 | -1.63 | 7.03 | 8.9% | 59.5 °F | 69.6 °F |
| held 260 kW IT, 100 F outside | 101.3 | 93.6 | -0.98 | 8.70 | 8.6% | 60.0 °F | 70.5 °F |
| held 340 kW IT, 55 F outside | 82.4 | 78.8 | +0.85 | 2.78 | 3.4% | 57.0 °F | 73.1 °F |
| held 340 kW IT, 80 F outside | 103.9 | 99.5 | +0.85 | 3.55 | 3.4% | 57.5 °F | 73.1 °F |
| held 340 kW IT, 100 F outside | 133.6 | 126.4 | +2.55 | 4.68 | 3.5% | 58.0 °F | 75.0 °F |
| held 400 kW IT, 55 F outside | 102.4 | 96.0 | +3.00 | 3.37 | 3.3% | 55.0 °F | 75.1 °F |
| held 400 kW IT, 80 F outside | 128.0 | 120.2 | +4.00 | 3.77 | 2.9% | 56.0 °F | 76.1 °F |
| held 400 kW IT, 100 F outside | 163.4 | 154.9 | +4.00 | 4.46 | 2.7% | 56.0 °F | 76.1 °F |

Over day 1, by part:

| | Chiller | Fans | Pump | IT | Total |
|---|---|---|---|---|---|
| Normal | 72.1 | 2.8 | 2.3 | 254.8 | 332.0 |
| Optimizer | 68.6 | 3.1 | 1.2 | 254.0 | 327.0 |

- **It chose a cooler aisle than normal on an ordinary day.** The fans here are cheap at part speed, so 0.8 kW less for the chips was worth 0.3 kW more for the fans. At full load it goes the other way.
- **On an ordinary day, good fixed settings do nearly as well.** The best ones found (water 58 °F, aisle 71 °F, valve target 90%, pump minimum 45%) save 5.9% on day 1, against 6.5% for the optimizer. They were chosen after seeing that day, which a real site can't do. Changing only the water, to 60 °F, saves 3.2%. A site with a steady load could get most of the benefit by tuning its settings once.
- **The optimizer's advantage is following the load.** This is how the same fixed settings compare at loads they were not chosen for, across the three outdoor temperatures above:

  | Held load | Fixed settings | Optimizer | Lowest water flow, fixed settings | Lowest water flow, optimizer |
  |---|---|---|---|---|
  | 160 kW (light) | 13.0 to 14.8% saved | 14.1 to 15.0% saved | 40 GPM | 73 GPM |
  | 400 kW (full) | 1.6% more used to 0.3% saved | 2.7 to 3.3% saved | 330 GPM | 154 GPM |

  40 GPM is where the chiller's own flow switch stops it, so the fixed settings leave no margin at light load.
- **Bad catalog numbers cost some of the saving, not all.** With its guesses for the chiller, chips or pump between nothing and twice the true value, it still saved 4.7 to 6.3%.
- **Failover is no worse.** Losing a CRAH at half load peaks at 77.6 °F with it and 77.7 °F without.

**On the running stack**, with the simulated plant controlled through BACnet, Modbus and OPC UA, and with 340 kW of IT load and 80 °F outside held still at 10x speed, the power meters showed:

| | Chiller | Fans | Pump | IT | Total |
|---|---|---|---|---|---|
| Normal | 95.7 | 5.9 | 2.3 | 340.0 | 443.9 |
| Optimizer | 92.4 | 5.1 | 1.4 | 341.2 | 440.0 |

That is 3.9 kW, or 3.7% of cooling power. A second run, from a fresh clone, showed 4.4 kW, or 4.2%. The simulation alone gives 3.4% for the same conditions. Each row is a short average, so expect the figure to move by about half a point between runs. No equipment alarm was raised. With the power meters taken away, normal controls were back within 7 seconds.

## Compared with a real site

- The simulated chiller gains exactly 1.5% per °F of warmer water, and the optimizer's catalog says the same. A real chiller's curve bends with load, and its catalog would be less right. The wrong-guess runs above are the check on that.
- There is no humidity, no free cooling, and no electricity price. The chiller has no lower efficiency at part load.
- Real server fans also speed up when it gets warmer, in steps. Here the extra power is a straight line.
- The simulated days are mild (about 65 to 91 °F) and alike, so this is not a yearly figure.
- At 60x simulation speed the optimizer, like the controller, still scans once a real second. It falls back to normal more often there, and saves less.
