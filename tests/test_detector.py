"""The detector's rules, on a tiny made-up library, and the bench it is scored on."""

import math

import numpy as np
import pytest

from services.common.sample import GOOD, STALE, Sample
from services.detector.bench import Bench
from services.detector.cases import LIBRARY, PATTERNS, SCORE, TRIGGER, TRYOUT, Case, fault_cases, run_case
from services.detector.judge import (
    CLEAR_AFTER, RAISE_AFTER, Judge, Model, explain, looks_like, nearest_normal, nearest_patterns,
)
from services.detector.window import FEATURES, WINDOW_S, Windows

N = len(FEATURES)
SAT = FEATURES.index("CRAH-1.SAT")


def make_model() -> Model:
    rng = np.random.default_rng(1)
    library = rng.normal(0, 0.1, (50, N)).astype(np.float32)
    patterns = np.eye(N, dtype=np.float32)[:2]
    return Model(np.full(N, 60.0), np.full(N, 2.0), 3.0, library, patterns, ["valve_stuck CRAH-1", "pump_wear CHWP-1"])


def give(judge: Judge, sat: float, windows: int) -> list:
    """The same window several times, with only the supply air off by `sat` degrees."""
    row = np.full(N, 60.0)
    row[SAT] += sat
    vector = judge.model.to_vector(row)
    out = []
    for i in range(windows):
        out.append(judge.window(vector, *nearest_normal(judge.model, vector), float(i)))
    return out


def test_alert_needs_the_problem_to_last_and_so_does_clearing():
    judge = Judge(make_model())
    assert judge.state == "starting"
    assert not any(give(judge, 10, RAISE_AFTER - 1)) and judge.state == "unusual"
    give(judge, 0, 1)  # one normal minute starts the count again
    assert not any(give(judge, 10, RAISE_AFTER - 1))
    alert = give(judge, 10, 1)[0]
    assert alert is judge.alert and judge.state == "alert"
    assert not any(give(judge, 0, CLEAR_AFTER - 1)) and judge.state == "alert"
    assert give(judge, 0, 1)[0] is alert and alert.cleared_at is not None and judge.state == "normal"


def test_explanation_names_the_reading_that_is_off():
    model = make_model()
    row = np.full(N, 60.0)
    row[SAT] = 70.0
    vector = model.to_vector(row)
    readings, words = explain(model, vector, nearest_normal(model, vector)[1])
    assert readings[0]["point"] == "CRAH-1.SAT" and readings[0]["share"] > 0.9
    assert readings[0]["difference"] == pytest.approx(10, abs=0.3)
    assert words.startswith("CRAH-1 supply air temperature is 70.0 °F. In the most similar normal cases it is 60.")


def test_looks_like_compares_direction_not_size_and_stays_quiet_when_unsure():
    model, small, other = make_model(), np.zeros(N), np.zeros(N)
    small[0], other[9] = 0.3, 5.0
    assert looks_like(nearest_patterns(model, small))[0] == {
        "kind": "valve_stuck", "name": "Water valve stuck", "target": "CRAH-1", "similarity": 1.0}
    assert looks_like(nearest_patterns(model, other)) == []


def test_a_window_with_any_lost_reading_is_not_used():
    windows, rows = Windows(), []
    for second in range(2 * WINDOW_S):
        samples = {id: Sample(50.0, GOOD, second) for id in FEATURES}
        if second == 10:
            samples["HALL.OAT"] = Sample(50.0, STALE, 0)
        row = windows.add(samples)
        assert windows.missing == ({"HALL.OAT"} if second == 10 else set())
        if row is not None:
            rows.append(row)
    assert np.isnan(rows[0]).any() and np.allclose(rows[1], 50.0)


def test_seeds_are_never_shared():
    def fault_seeds(first):
        return {c.seed for c in fault_cases(first, 40, 1)}

    used = [set(range(LIBRARY, LIBRARY + 400)), set(range(TRIGGER, TRIGGER + 60)), fault_seeds(PATTERNS),
            fault_seeds(TRYOUT), fault_seeds(SCORE), set(range(SCORE + 50_000, SCORE + 50_100))]  # fmt: skip
    assert len(set().union(*used)) == sum(map(len, used))


def test_the_bench_is_repeatable_and_plays_a_lost_device_as_stale():
    a, b = (run_case(Case(7, 0.2)) for _ in range(2))
    assert np.array_equal(a.windows, b.windows) and not a.alarms
    bench = Bench(7)
    list(bench.run(0.1))
    bench.plant.start_fault("device_offline", "HALL", 1.0)
    samples = list(bench.run(0.01))
    assert samples[3]["HALL.OAT"].quality == GOOD and samples[-1]["HALL.OAT"].quality == STALE
    assert math.isfinite(samples[-1]["CRAH-1.SAT"].value) and samples[-1]["CRAH-1.SAT"].quality == GOOD
