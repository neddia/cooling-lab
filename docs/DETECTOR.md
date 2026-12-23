# Vector-based alerts, and when a vector database is needed

The basic alarms check one reading against one limit. The vector-based alerts look at all the readings of one minute together, as one list of numbers (a vector), and compare it with thousands of normal minutes. In the code this part is called `detector`. It asks a different question: **have these readings ever looked like this together, when nothing was wrong?**

## How it works

1. **One minute becomes one vector.** The averages of 26 sensors: temperatures, speeds, valve positions, flow, filter pressure drop, power, IT load and outdoor air. See `services/detector/window.py`.
2. **Scaling.** 2 °F and 2 kW can't be compared as they are. Each number is divided by how much that reading usually differs between two similar normal minutes. A reading that similar minutes agree on closely counts for a lot when it is off.
3. **The library.** 7,200 normal minutes from 400 simulated runs, each at its own IT load (60 to 185 kW per zone in the middle of the day) and outdoor temperature (40 to 98 °F).
4. **The search.** pgvector finds the five nearest normal minutes. The average distance to them is the strangeness.
5. **The limit.** Set so that 99.9% of normal minutes fall within it, using runs that are not in the library. Five minutes in a row beyond it raises an alert. Five in a row within it clears the alert.
6. **The words.** The readings that differ most from those five nearest minutes, and by how much.
7. **"Looks most like."** The direction in which the readings moved is compared with stored directions from practice faults. Direction, not size, so a mild stuck valve still matches a bad one.

If any reading is lost, there is no complete vector, so the state is reported as blind. Without data, no alert is raised or cleared.

## Is a vector database needed?

**Not at this size.** PostgreSQL was already in the project, so pgvector was convenient. Plain numpy gives the same answer.

| In this project | What it means |
|---|---|
| 7,200 vectors of 26 numbers | About 750 KB. It fits in memory many times over. |
| One search a minute | Nothing to speed up |
| Plain math gives the same answer | `docker compose exec site python -m services.site.check_search` compares both and times them |

Plain math is `sqrt(sum((library - window)²))` for every row, then take the smallest five: three lines of numpy in `services/detector/judge.py`. pgvector does the same thing here. The table has no vector index, so pgvector also checks every row and the answer is exact.

A vector database, or at least a vector index, becomes necessary when several of these are true:

- **Millions of vectors**, so checking each one takes too long. An index such as HNSW looks at a small part of them. The price is that it sometimes misses a true nearest one, so the answer is approximate.
- **Many searches at once**, from many users or many sites.
- **The library keeps changing** while it is being searched, and must survive restarts.
- **Searches are combined with filters**, such as "the nearest windows from this site, last summer, with the chiller on".

What pgvector does give this project is convenience: the vectors sit beside the history and the alerts in one database, with one backup and one language to ask in. It also grows into the cases above without a rewrite.

**A better use of vectors in this project** is the search over past incidents, where the wording differs from one note to the next: [INCIDENTS.md](INCIDENTS.md).

**Even simpler math can compete.** With only three things driving a normal plant (load A, load B, outdoor temperature), a fitted formula can predict every other reading from those three, and alert when the predictions are off. It needs no library and no search. [RESULTS.md](RESULTS.md) shows how that did against the nearest neighbor search, on the same fresh runs. The search has one advantage: nobody has to know which readings drive which.

## What is simplified

- **Normal comes from the simulator.** On a real site the library would come from months of history, which is never sure to be free of faults, and seasons would be missing at first.
- **One plant, one set of settings.** Change a setpoint, the control logic or a sensor, and normal changes. Then the library must be rebuilt.
- **The library holds only normal control.** With the optimizer on, with operator overrides or with a CRAH switched off on purpose, the plant is unlike the library and an alert may come. That isn't a fault, and a real site would need those cases in its library too.
- **The comparison uses real minutes.** The library was made at 1x. Above 1x the controller reacts more slowly per simulated minute, so healthy running may look strange. The alerts are only meaningful at 1x.

## Rebuild it

After any change to the physics, the control logic, a setpoint or the sensors:

```
docker compose build simulator
docker compose run --rm --no-deps -u "$(id -u)" -v "$PWD:/app" simulator python -m services.detector.build
docker compose run --rm --no-deps -u "$(id -u)" -v "$PWD:/app" simulator python -m services.detector.score docs/RESULTS.md
docker compose up -d --build
```

Both use every CPU core for several minutes. The site server loads the new library into pgvector when it starts.
