"""The score: many faults at different loads, weather and severities, plus long
runs with no fault, on seeds that nothing else has used.

    python -m services.detector.score docs/RESULTS.md

Both methods watch the same runs. A fault counts as caught at the first alarm
or alert raised after it began, whatever that alarm says.
"""

import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from statistics import median

import numpy as np

from services.detector.build import FALSE_SHARE
from services.detector.cases import SCORE, TRIGGER, Case, Outcome, fault_cases, run_case
from services.detector.formula import Formula, raised
from services.detector.judge import (
    Judge, Model, looks_like, nearest_normal, nearest_patterns,
)
from services.simulator.faults import KINDS

PER_KIND, FAULT_H = 40, 6.0
NORMAL_RUNS, NORMAL_H = 100, 24.0
model = Model.load()
formula = Formula(model)


@dataclass
class Row:
    case: Case
    alarms: list[tuple[str, float]]
    alerts: list[tuple[float, str]]  # (minute, best guess at the kind)
    minutes: np.ndarray
    formula: np.ndarray  # how strange the simpler rival finds each minute


def watch(case: Case) -> Row:
    o: Outcome = run_case(case)
    judge, alerts = Judge(model), []
    for minute, w in zip(o.minutes, o.windows):
        if np.isnan(w).any():
            continue
        v = model.to_vector(w)
        distance, near = nearest_normal(model, v)
        changed = judge.window(v, distance, near, minute)
        if changed and changed.cleared_at is None:
            guess = looks_like(nearest_patterns(model, v - near))
            alerts.append((minute, guess[0]["kind"] if guess else "nothing known"))
    return Row(case, o.alarms, alerts, o.minutes, formula.strangeness(o.windows))


def first(times: list[float]) -> float | None:
    return min(times, default=None)


def caught(times: list[float | None]) -> str:
    return f"{sum(t is not None for t in times)} of {len(times)}"


def usual(times: list[float | None]) -> str:
    found = [t for t in times if t is not None]
    if not found:
        return "-"
    return f"{median(found):.0f} min" if median(found) >= 1 else f"{median(found) * 60:.0f} s"


def main() -> None:
    faults = fault_cases(SCORE, PER_KIND, FAULT_H)
    normals = [Case(SCORE + 50_000 + i, NORMAL_H) for i in range(NORMAL_RUNS)]
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(watch, faults, chunksize=2))
        quiet = list(pool.map(watch, normals))
        limit_runs = list(pool.map(watch, [Case(TRIGGER + i, 12.0) for i in range(60)]))

    out = []
    say = out.append
    say("| Fault | Basic alarms caught | Usual time | Vector-based alerts caught | Usual time | First to catch it (basic / vector-based) | Caught by either |")
    say("|---|---|---|---|---|---|---|")
    totals = [[], [], []]
    for kind, info in KINDS.items():
        mine = [r for r in rows if r.case.kind == kind]
        a = [first([m for _, m in r.alarms]) for r in mine]
        d = [first([m for m, _ in r.alerts]) for r in mine]
        both = [first([t for t in pair if t is not None]) for pair in zip(a, d)]
        far = float("inf")
        won = [sum((x if x is not None else far) < (y if y is not None else far) for x, y in p) for p in (zip(a, d), zip(d, a))]
        say(f"| {info.name} | {caught(a)} | {usual(a)} | {caught(d)} | {usual(d)} | {won[0]} / {won[1]} | {caught(both)} |")
        for total, more in zip(totals, (a, d, both)):
            total += more
    say(f"| **All** | {caught(totals[0])} | | {caught(totals[1])} | | | {caught(totals[2])} |")

    days = NORMAL_RUNS * NORMAL_H / 24
    a_false, d_false = sum(len(r.alarms) for r in quiet), sum(len(r.alerts) for r in quiet)
    say("\n### False alarms\n")
    say(f"{days:.0f} simulated days with no fault, each at its own load and weather.\n")
    say("| Method | False alarms | Per day |\n|---|---|---|")
    say(f"| Basic alarms | {a_false} | {a_false / days:.2f} |")
    say(f"| Vector-based alerts | {d_false} | {d_false / days:.2f} |")

    say("\n### By severity: caught by the basic alarms / by the vector-based alerts, out of 10\n")
    levels = sorted({r.case.severity for r in rows})
    say("| Fault | " + " | ".join(f"{s:.0%}" for s in levels) + " |\n|---" + "|---" * len(levels) + "|")
    for kind, info in KINDS.items():
        cells = []
        for s in levels:
            mine = [r for r in rows if r.case.kind == kind and r.case.severity == s]
            cells.append(f"{sum(bool(r.alarms) for r in mine)} / {sum(bool(r.alerts) for r in mine)}")
        say(f"| {info.name} | " + " | ".join(cells) + " |")

    say("\n### Did \"looks most like\" name the right fault?\n")
    say("The guess in the first vector-based alert, at the moment it was raised.\n")
    say("| Fault | Right | Most common wrong guess |\n|---|---|---|")
    for kind, info in KINDS.items():
        guesses = [r.alerts[0][1] for r in rows if r.case.kind == kind and r.alerts]
        wrong = [g for g in guesses if g != kind]
        worst = max(set(wrong), key=wrong.count) if wrong else None
        worst = f"{KINDS[worst].name if worst in KINDS else worst} ({wrong.count(worst)})" if worst else "-"
        say(f"| {info.name} | {len(guesses) - len(wrong)} of {len(guesses)} | {worst} |")

    first_rules = {}
    for r in rows:
        if r.alarms:
            rule = min(r.alarms, key=lambda x: x[1])[0]
            first_rules.setdefault(r.case.kind, []).append(rule.split(".", 1)[1].replace("A_", "").replace("B_", ""))
    say("\n### Which basic alarm came first\n")
    say("| Fault | Alarms |\n|---|---|")
    for kind, found in first_rules.items():
        counts = sorted(((found.count(x), x) for x in set(found)), reverse=True)
        say(f"| {KINDS[kind].name} | " + ", ".join(f"{x} {n}" for n, x in counts) + " |")

    limit = float(np.percentile(np.concatenate([r.formula for r in limit_runs]), FALSE_SHARE))
    say("\n### Would simpler math have done it?\n")
    say("A fitted formula instead of a search, built from the same normal minutes. Its limit was set the same way.\n")
    say("| Fault | Nearest neighbors caught | Usual time | Formula caught | Usual time |\n|---|---|---|---|---|")
    for kind, info in KINDS.items():
        mine = [r for r in rows if r.case.kind == kind]
        d = [first([m for m, _ in r.alerts]) for r in mine]
        f = [first(raised(r.formula, r.minutes, limit)) for r in mine]
        say(f"| {info.name} | {caught(d)} | {usual(d)} | {caught(f)} | {usual(f)} |")
    wrong = sum(len(raised(r.formula, r.minutes, limit)) for r in quiet)
    say(f"\nFalse alarms in the {days:.0f} normal days: nearest neighbors {d_false}, formula {wrong}.")

    text = "\n".join(out)
    print(text)
    if len(sys.argv) > 1:
        keep(sys.argv[1], text)


def keep(file: str, text: str) -> None:
    """Replace what is between the two marks, and leave the words around it."""
    start, end = "<!-- score: made by services.detector.score, don't edit -->", "<!-- /score -->"
    page = open(file).read()
    before, after = page.split(start)[0], page.split(end)[1]
    with open(file, "w") as f:
        f.write(f"{before}{start}\n\n{text}\n\n{end}{after}")


if __name__ == "__main__":
    main()
