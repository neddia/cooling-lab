"""Makes services/detector/model.npz:

    python -m services.detector.build

1. The library: minutes from 400 simulated normal runs, each at its own IT load
   and outdoor temperature.
2. The limit: from other normal runs that are not in the library.
3. The patterns: how each known fault moves the readings, from practice faults.

Run it again whenever "normal" changes: the physics, the control logic, a
setpoint or the sensors.
"""

from concurrent.futures import ProcessPoolExecutor

import numpy as np

from services.detector.cases import LIBRARY, PATTERNS, TRIGGER, Case, fault_cases, run_case
from services.detector.judge import MODEL_FILE, RAISE_AFTER, Model, nearest_normal

EVERY = 10  # keep one minute in ten: neighbours in time are nearly the same
FALSE_SHARE = 99.9  # percent of normal minutes that must lie within the limit


def reading_scale(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How much is a lot? For each reading: how much it differs between two
    similar normal minutes. A reading that similar minutes agree on closely
    then counts heavily when it is off, and a restless one counts less."""
    centre, spread = rows.mean(axis=0), rows.std(axis=0)
    z = ((rows - centre) / spread).astype(np.float32)
    some = np.arange(0, len(z), max(1, len(z) // 3000))
    gaps = []
    for i in some:
        d = ((z - z[i]) ** 2).sum(axis=1)
        d[i] = np.inf
        gaps.append(rows[i] - rows[d.argmin()])
    return centre, np.std(gaps, axis=0)


def main() -> None:
    with ProcessPoolExecutor() as pool:
        normal = list(pool.map(run_case, [Case(LIBRARY + i, 3.0) for i in range(400)], chunksize=4))
        held_out = list(pool.map(run_case, [Case(TRIGGER + i, 12.0) for i in range(60)]))
        practice = list(pool.map(run_case, fault_cases(PATTERNS, 24, 5.0)))
    rows = np.concatenate([o.windows[i % EVERY :: EVERY] for i, o in enumerate(normal)])
    centre, scale = reading_scale(rows)
    model = Model(centre, scale, 0.0, np.empty(0), np.empty((0, len(centre))), [])
    model.library = model.to_vector(rows)
    distances = [nearest_normal(model, model.to_vector(w))[0] for o in held_out for w in o.windows]
    model.limit = float(np.percentile(distances, FALSE_SHARE))

    patterns = []
    for o in practice:
        strange = []
        for w in o.windows:
            if np.isnan(w).any():
                continue
            v = model.to_vector(w)
            distance, near = nearest_normal(model, v)
            if distance > model.limit:
                strange.append(v - near)
        for difference in strange[RAISE_AFTER - 1 :: 20]:
            patterns.append(difference / np.linalg.norm(difference))
            model.labels.append(f"{o.case.kind} {o.case.target}")
    model.patterns = np.array(patterns, dtype=np.float32)
    model.save()
    print(f"{len(model.library)} normal minutes, limit {model.limit:.2f}, {len(patterns)} fault patterns -> {MODEL_FILE}")


if __name__ == "__main__":
    main()
