# Search over past incidents

A search over past incidents. When alarms come, the "Seen before?" tab shows the three past incidents most like them: what was seen, what the technician found and what fixed it. It also accepts a typed description in plain words. The AI troubleshooter can use the same search and cite what it finds.

**All 41 past incidents are made up for this project.** So is every date, reading, note and repair in [incidents.yaml](../services/incidents/incidents.yaml). The screen and the troubleshooter label them as made up.

## The decision: search incidents by meaning, beside the vector-based alerts

The [vector-based alerts](DETECTOR.md) already use pgvector, to compare each minute of readings with normal minutes. That is a weak case for vector search:

- **A known fault can often be a plain rule.** Once the effect of a clogged filter on the readings is known, a rule is simpler, and easier to check and trust.
- **Naming a fault depends on planted examples.** The "looks most like" in an alert can only name faults that someone simulated first.
- **7,200 small vectors don't need a vector database.** A few lines of numpy give the same answer.

Technician notes are a better case. One person writes "actuator turning but the plug sat a third open", and the next one asks why "the valve shows 100% open but the air isn't getting colder". No limit or rule covers that, and the two share few words.

**The vector-based alerts stay**, because they do something else: they notice that readings are strange, with no example of the fault. They and the basic alarms together caught 245 of 320 faults, against 187 for the basic alarms alone ([RESULTS.md](RESULTS.md)). The incident search notices nothing by itself. It helps once something has been noticed.

**It is a new table in the same PostgreSQL**, not a separate vector database. With 41 incidents, or 41,000, one database is enough, and there is one thing to run and back up.

## How it works

1. **Alarms first.** Incidents that had the same alarms go to the top. This is a plain comparison, with no search. An incident is also tried as if it had happened to the twin unit, because a jammed valve on CRAH-2 is a lesson for CRAH-1. When two incidents share as much, the alarms that are still on decide. Alarms that were over before the present trouble began are left out.
2. **Meaning.** A small text model (all-MiniLM-L6-v2) turns each text into 384 numbers. Texts with a like meaning get like numbers, and pgvector compares them. The model runs on the CPU inside the site server. No text leaves the machine for it.
3. **Keywords.** pg_textsearch, also inside PostgreSQL, ranks the same incidents by the words they share (BM25).
4. **Together.** The two rankings are added by place. That order decides typed questions, and orders incidents whose alarms match equally well.
5. **"Nothing much like this."** If no alarm matches and even the best likeness is below 0.40, the screen reports that nothing similar was found and lists the nearest ones for reference only.

There is no vector index, so every incident is compared and the answer is exact.

**In the troubleshooter**, a past incident is a lead and not evidence. The program that checks citations refuses a cause that rests on past incidents alone. The [troubleshooter's score](TROUBLESHOOTER.md#the-score) was measured without this search. What the search does to that score has not been measured.

## What was measured

- **For typed questions, meaning helps.** The right kind of incident was in the first three for 46 of 60 questions, against 38 with keywords alone. Meaning alone got 44, so most of the gain comes from there.
- **It is often not the first one.** Only 27 of 60 had the right one on top. That is why the screen shows three.
- **For live alarms, the full method did somewhat better than keywords, mostly in what it puts first.** The right one was first for 82 of 113 plants, against 66 for keywords alone, and in the first three for 102 against 95. The method changed three times after its first scoring, and each version got its own fresh set of 160 plants:

  | Set | Version | Full method, first three | Keywords alone, first three |
  |---|---|---|---|
  | 1 | As first built | 95 of 106 | 95 of 106 |
  | 2 | Alarms still on break a tie | 99 of 106 | 87 of 106 |
  | 3 | Alarms from an earlier trouble left out | 97 of 108 | 91 of 108 |
  | 4 | An incident is mirrored to the twin unit only as a whole (now) | 102 of 113 | 95 of 113 |

- **Matching alarms needs no search at all** and does most of the work: the right one first for 76 of 113. The search adds the rest: 82 first, and 102 instead of 85 in the first three.
- **It is usually in the first three, not always first.** All three are worth reading before acting on one.
- **Weak spots** when starting from alarms: hot air leaks (0 of 5) and a pump losing flow (9 of 13, where keywords alone found all 13).
- **A typed symptom that many problems share can hide the telling part.** "Fan stopped and the cold aisle is getting hot" brings up a frozen sensor, a chiller trip and a jammed valve. The nearest fan incident comes ninth. A hot cold aisle fits many incidents, those words outweigh "fan stopped", and the fan incident describes the heat in other words. Naming the unit helps, as the example in the search box does: "CRAH-1 fan stopped and zone A is getting hot" puts it first. So does starting from the alarms: all 18 fan failures had a fan incident in the first three. Comparing sentence by sentence, or splitting the question into parts, did no better on the practice questions, so the search was left as it is.

<!-- score: made by services.incidents.score, don't edit -->

### 60 typed questions

| Searched by | Right one first | Right one in the first three |
|---|---|---|
| Meaning and keywords | 27 of 60 | 46 of 60 |
| Meaning alone | 29 of 60 | 44 of 60 |
| Keywords alone | 23 of 60 | 38 of 60 |

- Right one first, both together against keywords alone: 7 questions only the first got, 3 only the second. Chance of a split this uneven by luck: 34%.
- Right one first, both together against meaning alone: 4 questions only the first got, 6 only the second. Chance of a split this uneven by luck: 75%.
- Right one in the first three, both together against keywords alone: 9 questions only the first got, 1 only the second. Chance of a split this uneven by luck: 2%.
- Right one in the first three, both together against meaning alone: 3 questions only the first got, 1 only the second. Chance of a split this uneven by luck: 62%.

**Saying "nothing like this"** (likeness below 0.40): right for 11 of 12 questions about things the record doesn't hold, and wrongly for 1 of 60 about things it does.

| Problem | Questions | Meaning and keywords | Meaning alone | Keywords alone |
|---|---|---|---|---|
| fan_fail/CRAH | 3 | 1 | 1 | 1 |
| valve_stuck/CRAH | 3 | 2 | 2 | 2 |
| filter_clog/CRAH | 3 | 2 | 2 | 1 |
| coil_fouled/CRAH | 3 | 2 | 2 | 2 |
| sensor_drift/CRAH | 3 | 2 | 2 | 3 |
| sensor_frozen/CRAH | 3 | 3 | 2 | 3 |
| sensor_frozen/HALL | 3 | 3 | 3 | 2 |
| hot_air_leak/HALL | 3 | 3 | 3 | 3 |
| pump_wear/CHWP | 3 | 3 | 3 | 3 |
| chiller_fault/CH | 3 | 3 | 3 | 3 |
| power_meter_wrong/METERS | 3 | 2 | 3 | 1 |
| device_offline/CRAH | 3 | 2 | 2 | 2 |
| device_offline/HALL | 3 | 1 | 1 | 1 |
| device_offline/METERS | 3 | 3 | 3 | 2 |
| device_offline/CH | 3 | 3 | 3 | 3 |
| controls_unstable/CRAH | 3 | 2 | 2 | 2 |
| operator_override/CRAH | 3 | 2 | 2 | 1 |
| operator_override/CHWP | 3 | 2 | 2 | 0 |
| high_load_or_weather/CH | 3 | 3 | 2 | 1 |
| high_load_or_weather/HALL | 3 | 2 | 1 | 2 |

The right one in the first three, by problem.

### 160 plants with a planted fault

44 had no alarm or alert at that moment, so there was nothing to search with. 3 had a fault that is not in the record. The other 113:

| Searched by | Right one first | Right one in the first three |
|---|---|---|
| Meaning and keywords | 68 of 113 | 101 of 113 |
| Meaning alone | 59 of 113 | 84 of 113 |
| Keywords alone | 66 of 113 | 95 of 113 |
| Same alarms, no search | 76 of 113 | 85 of 113 |
| Same alarms, then the search | 82 of 113 | 102 of 113 |

| Fault | Plants | Meaning and keywords | Meaning alone | Keywords alone | Same alarms, no search | Same alarms, then the search |
|---|---|---|---|---|---|---|
| CRAH fan failure (CRAH) | 18 | 16 | 17 | 11 | 18 | 18 |
| Water valve stuck (CRAH) | 20 | 20 | 13 | 18 | 18 | 20 |
| Filter clogging (CRAH) | 15 | 13 | 11 | 9 | 6 | 13 |
| Supply air sensor drifting (CRAH) | 5 | 5 | 4 | 5 | 0 | 5 |
| Sensor frozen (HALL) | 11 | 11 | 11 | 11 | 11 | 11 |
| Sensor frozen (CRAH) | 9 | 9 | 9 | 9 | 9 | 9 |
| Hot air leaking into the cold aisle (HALL) | 5 | 0 | 0 | 2 | 0 | 0 |
| Pump losing flow (CHWP) | 13 | 10 | 5 | 13 | 6 | 9 |
| Device off the network (CH) | 3 | 3 | 0 | 3 | 3 | 3 |
| Device off the network (HALL) | 3 | 3 | 3 | 3 | 3 | 3 |
| Device off the network (CRAH) | 9 | 9 | 9 | 9 | 9 | 9 |
| Device off the network (METERS) | 2 | 2 | 2 | 2 | 2 | 2 |

The right one in the first three, by fault.

<!-- /score -->

## How it was measured

- "Right" is an incident with the same cause on the same kind of equipment.
- **The typed questions** were written by a language model that was told only which problems to ask about, never what the incidents say. It was told to write as an operator who doesn't know the cause.
- **The simulated plants** each have one planted fault and are stopped 1 to 4 hours after it began. The search gets the basic alarms and the vector-based alert of that moment. Their seeds are used for nothing else, and none is a case from the score of the troubleshooter or the vector-based alerts.
- The text model, the searched text, the way of combining and the 0.40 limit were chosen on 124 other questions and other seeds. The method was committed before it was scored. Three changes to how alarms are matched came later, from cases seen on running plants. After each, the simulated plants were scored again on fresh seeds.
- "Same alarms, no search" leaves equal matches in the order of the file.

## Caveats

- **The incidents are invented**, by an AI model that knew this plant. They are tidier than real work orders, which are short, misspelled and often leave out the cause.
- **60 questions is a small sample**, with three for each kind of problem. The tables by problem are hints, not findings.
- **The question writer and the incident writer are both AI models**, so they may word things more alike than two technicians would.
- **The record covers almost every fault the lab can plant.** On a real site, many problems would be new.
- **41 incidents don't need an index or a vector database.** The gain is in what is compared, meaning instead of words, not in speed.

## Run the score again

With the stack running:

```
docker compose run --rm -u "$(id -u)" -v "$PWD:/app" site python -m services.incidents.score docs/INCIDENTS.md
```

It takes about a minute and does not use Claude. `--practice` uses the practice questions and seeds, for tuning.

To add an incident, add it to `services/incidents/incidents.yaml` and rebuild the site server. It loads the new record when it starts.

The text model is fetched once, while the image is built, and checked against a fixed checksum. ONNX Runtime, which runs it, reports its use to Microsoft by default. That is switched off in the Dockerfile and in `embed.py`.
