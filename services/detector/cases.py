"""One simulated run, with or without a fault, watched by the basic alarms and
cut into windows for the detector. Seeds are kept apart by purpose, so that
nothing is ever scored on data it has seen."""

import random
from dataclasses import dataclass

import numpy as np

from services.detector.bench import Bench
from services.detector.window import Windows
from services.simulator.faults import KINDS
from services.site.alarms import AlarmEngine, load_rules

WARM_UP_H = 2.0  # for the plant to settle before anything counts

# First seed of each block. A block is never used for anything else.
LIBRARY, TRIGGER, PATTERNS, TRYOUT, SCORE = 100_000, 200_000, 300_000, 400_000, 900_000
ASK_TRYOUT, ASK_SCORE = 500_000, 700_000  # for the AI troubleshooter
SEEN_PRACTICE, SEEN_SCORE = 800_000, 860_000  # for the search over past incidents


@dataclass(frozen=True)
class Case:
    seed: int
    hours: float  # after the warm-up
    kind: str | None = None
    target: str | None = None
    severity: float = 0.0
    over_min: float = 0.0


@dataclass
class Outcome:
    case: Case
    minutes: np.ndarray  # when each window ended, since the warm-up (when any fault began)
    windows: np.ndarray  # one row per window. NaN where data was lost.
    alarms: list[tuple[str, float]]  # (rule, minutes) for each alarm raised after the warm-up


def run_case(case: Case) -> Outcome:
    bench, engine, windows = Bench(case.seed), AlarmEngine(load_rules()), Windows()
    start = WARM_UP_H * 3600
    minutes, rows, alarms, seen = [], [], [], set()
    for samples in bench.run(WARM_UP_H + case.hours):
        engine.scan(samples, bench.now)
        after = (bench.now - start) / 60
        for alarm in engine.changed.values():
            if alarm.id not in seen:
                seen.add(alarm.id)
                if after > 0:
                    alarms.append((alarm.rule, after))
        engine.changed.clear()
        row = windows.add(samples)
        if row is not None and after > 0:
            minutes.append(after)
            rows.append(row)
        if case.kind and bench.now == start:
            bench.plant.start_fault(case.kind, case.target, case.severity, case.over_min)
    return Outcome(case, np.array(minutes), np.array(rows), alarms)


def fault_cases(first_seed: int, per_kind: int, hours: float) -> list[Case]:
    """Every kind of fault, at a spread of severities and targets. The seed of
    each case decides its load and weather."""
    cases = []
    for k, (kind, info) in enumerate(KINDS.items()):
        for n in range(per_kind):
            seed = first_seed + 1000 * k + n
            rng = random.Random(seed)
            severity = (0.25, 0.5, 0.75, 1.0)[n % 4]
            over = 120.0 if info.slow else 0.0
            cases.append(Case(seed, hours, kind, rng.choice(info.targets), severity, over))
    return cases
