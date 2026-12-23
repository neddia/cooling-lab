# The AI troubleshooter

Ask it "what is wrong?" and it looks things up, answers, cites the readings behind the answer and says how sure it is. It is the only part of the lab that uses a language model.

## How it works

```
question -> the model picks look-ups -> each fact read gets a number: [R12]
         -> the model answers, citing the numbers
         -> a program checks every citation. A wrong one goes back once to be put right.
```

| It can look up | From |
|---|---|
| Live values, with their quality | the site server |
| Trends, up to 24 hours | TimescaleDB, through the site server |
| Alarms, now and past | the site server |
| The [vector-based alerts](DETECTOR.md), which compare each minute with normal minutes | the site server |
| Why each command is what it is | the controller's logic |
| How the equipment is connected, and its design figures | [contracts/equipment.yaml](../contracts/equipment.yaml) |
| What each reading usually is at this load and weather | the library of healthy minutes behind the vector-based alerts |
| Past incidents like this one, all made up for this lab | [the incident search](INCIDENTS.md), through the site server |

**It can only read.** `services/troubleshooter/source.py` has one way out: GET, from a list of eight addresses. It is not on the network of the devices, the controller, the simulator or the fault panel. It does share a network with the site server, which also accepts alarm acknowledgements, so there it is the code, not the network, that keeps it to reading.

**The citations are checked by a program, not by the model.** Each cited number must have been looked up, and a quoted figure must match it. The words shown beside a citation on the screen come from the look-up itself. If a citation is still wrong after a second try, the screen says not to rely on the answer. What this can't check is the reasoning: a real reading can still be given the wrong meaning.

## Design choices

- **It doesn't see the guess in a vector-based alert.** An alert comes with a "looks most like" fault. The troubleshooter gets the alert and the readings that didn't fit, but not that guess. Otherwise the score would partly measure the vector-based alerts again.
- **It isn't told which faults this lab can plant.** It chooses from 15 causes a technician would consider. Eight of them can happen here.
- **It gets a comparison with healthy running.** Without it, a mild fault that trips nothing leaves no trace that a person could see either.

- **A past incident is a lead, not evidence.** The citation check refuses a cause that rests on past incidents alone.

## Use it

**With a Claude plan (the default).** Install [Claude Code](https://code.claude.com/docs/en/setup) and sign in with the plan. Then, with the stack running:

```
ASK_PORT=8070 python3 tools/claude_worker.py
```

Use the `ASK_PORT` from your `.env`. Leave it running and open the Ask tab. Questions count toward the plan's normal usage limits. This way is for personal use by the plan's owner only.

**With an API key (paid).** Serving this to other people requires this way. Get a key from the [Claude Console](https://platform.claude.com/), put `ANTHROPIC_API_KEY` and `ASK_WITH=api` in `.env`, and run `docker compose up -d`. `ASK_DAILY_USD` (default 1.00) is the most it spends in a day before it stops taking questions. A restart sets that count back to zero. A key alone changes nothing: without `ASK_WITH=api` it is never used.

With neither, the tab shows that it is not set up, and everything else works.

The question and the readings it looks up are sent to Anthropic. In this lab they are simulated. On a real site, that needs the owner's permission first.

## What Claude Code can access

Claude Code normally comes with files, a shell and the web. `tools/claude_worker.py` starts the ordinary program, with its own sign-in, but

- with none of those tools: only the look-ups above and one tool for handing in the answer,
- in an empty folder, without this repo's instructions, the user's settings or its memory,
- without any API key in its environment, so it can't switch to paid use.

Before each answer it reads what Claude Code reports having started with. If there is another tool, another connection or an API key, it stops it. It also stops it if the plan starts drawing on paid extra usage. The worker never reads or stores the sign-in.

This was tested by asking it to open files, run commands, open the web and reach the fault panel, with a false API key planted. It could do none of them and didn't use the key. Claude Code itself does tell the model the account's email address, the folder name and the kind of PC.

## The score

This score was measured without the search over past incidents, which the recordings don't have.

On 40 simulated plants it named the right fault in the right place for 24 of 29 faults. A lookup table with no AI got 20. Both were right on all 11 healthy plants.

- **40 cases is a small sample.** It was right on 5 faults the table missed, and wrong on 1 the table got. That lead could be chance.
- **It helps where nothing has tripped.** Of the 9 faults with no alarm or alert yet, it found the right cause for 5 and the table for none.
- **Hot air leaks are its weak spot.** It found the cause of only 1 of 5 hot air leaks. It took the other 4 for a drifting sensor.
- **"High confidence" is not certain.** 4 of its 26 high-confidence answers were wrong.
- When an alarm has already come, the table is the better value: 20 of 20, at no cost.

<!-- score: made by services.troubleshooter.score, don't edit -->

29 plants with one planted fault, and 11 with none.

| With a fault | right | wrong place | wrong cause | unsure | said normal |
|---|---|---|---|---|---|
| Troubleshooter | 24 | 0 | 5 | 0 | 0 |
| Lookup table | 20 | 0 | 0 | 0 | 9 |

| With no fault | said nothing is wrong | unsure | named a fault that isn't there |
|---|---|---|---|
| Troubleshooter | 11 | 0 | 0 |
| Lookup table | 11 | 0 | 0 |

### Right cause and right place, by fault

| Fault | Troubleshooter | Lookup table |
|---|---|---|
| CRAH fan failure | 4 of 4 | 4 of 4 |
| Water valve stuck | 3 of 3 | 3 of 3 |
| Filter clogging | 6 of 6 | 5 of 6 |
| Supply air sensor drifting | 2 of 3 | 0 of 3 |
| Sensor frozen | 3 of 3 | 3 of 3 |
| Hot air leaking into the cold aisle | 1 of 5 | 1 of 5 |
| Pump losing flow | 2 of 2 | 1 of 2 |
| Device off the network | 3 of 3 | 3 of 3 |

### Right, by severity and by whether anything had tripped

| Cases | Troubleshooter | Lookup table |
|---|---|---|
| Severity 25% | 5 of 7 | 3 of 7 |
| Severity 50% | 5 of 7 | 4 of 7 |
| Severity 75% | 9 of 9 | 7 of 9 |
| Severity 100% | 5 of 6 | 6 of 6 |
| An alarm or alert had come | 19 of 20 | 20 of 20 |
| Nothing had tripped | 5 of 9 | 0 of 9 |

### Does its confidence mean anything?

| It said | Right cause and place | Anything else |
|---|---|---|
| high | 22 | 4 |
| medium | 2 | 1 |
| low | 0 | 0 |

### Where it was wrong

| Planted | It said | Times |
|---|---|---|
| Hot air leaking into the cold aisle | sensor_drift | 4 |
| Supply air sensor drifting | filter_clog | 1 |

### Citations, time and cost

- 528 readings cited in 40 answers. 25 answers went back once because a citation was wrong. After that, 0 still had one.
- 0 questions got no usable answer. They count as unsure.
- Usual time to an answer: 32 s, with 8 look-ups.
- Run on a Claude plan, so nothing was billed. At API prices it would have been: $9.00 in all, $0.225 for each question.
- Model: claude-opus-5-6.

<!-- /score -->

## How it is measured

- Each case is a fresh simulated plant with one planted fault, or none, stopped 1 to 4 hours after the fault began. The question is always the same: "Is anything wrong with the cooling right now? If so, what is the most likely cause, and where?"
- The troubleshooter gets a recording of what the site server would know. The planted fault is not in it. The scoring script keeps that, and compares afterward.
- "Right" means its first cause is the right one, in the right place. A frozen sensor must be named exactly.
- The seeds are used for nothing else, not even practice.
- **The rival is a lookup table** with no language model: the most telling alarm decides, and otherwise the guess in the vector-based alert. It costs nothing, so the troubleshooter has to beat it to be worth its price. The table has an advantage: those guesses were learned from this same simulator, with these same eight faults.

To run it again with a Claude plan:

```
tools/score_troubleshooter.sh --log troubleshooter.jsonl docs/TROUBLESHOOTER.md
```

It stops when a plan limit is 80% full (`--stop-at 0.8`), to leave room for other use of the plan. In practice, 10 questions took up to 10% of a 5-hour limit on a Pro plan. The same command carries on from the log. `docs/scores/troubleshooter.jsonl` holds every case and answer behind the score above. To rebuild the tables from it without calling the model:

```
docker compose run --rm --no-deps -v "$PWD:/app:ro" troubleshooter \
  python -m services.troubleshooter.score --from-log --log docs/scores/troubleshooter.jsonl
```

Other options: `--only 40` does 40 cases and stops. `--tryout` uses the practice seeds. `--rival-only` scores just the lookup table, without Claude. `--with api` uses a paid key, and `--max-usd` is then its limit.
