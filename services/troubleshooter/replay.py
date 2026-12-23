"""A recorded run of the simulated plant that answers like the site server.

The recording holds what the site server would know and nothing else. Which
fault was planted, if any, is not in it: score.py keeps that to itself.
"""

import json
from dataclasses import dataclass

import numpy as np

from services.common.sample import GOOD, Sample
from services.detector.bench import Bench
from services.detector.cases import WARM_UP_H, Case
from services.detector.judge import Judge, Model, looks_like, nearest_normal, nearest_patterns
from services.detector.window import Windows
from services.site.alarms import AlarmEngine, describe, load_rules
from services.site.history import BUCKETS_S, with_gaps
from services.troubleshooter.source import ALLOWED

SETTLED_H = 1.0  # the plant's own start-up is left out of the recording
EPOCH = 1_790_000_000.0  # any moment will do. Recorded time counts from here.


@dataclass
class Recording:
    ids: list[str]
    first: int  # second of the first row
    values: np.ndarray  # one row per second, one column per point. NaN where not good.
    snapshot: dict
    alarms: dict
    past_alarms: list[dict]
    detector: dict
    alerts: list[dict]
    logic: dict

    @property
    def end(self) -> float:
        return EPOCH + self.first + len(self.values) - 1


def record(case: Case, ask_after_min: float) -> Recording:
    """Play a case until someone asks, `ask_after_min` after the fault began."""
    bench, engine, windows = Bench(case.seed), AlarmEngine(load_rules()), Windows()
    model = Model.load()
    judge, begin, start = Judge(model), SETTLED_H * 3600, WARM_UP_H * 3600
    ids, rows, alarms, alerts, samples = [], [], {}, {}, {}
    for samples in bench.run(WARM_UP_H + ask_after_min / 60):
        now = EPOCH + bench.now
        samples["CTRL.OPT_EN"] = Sample(False, GOOD, bench.now)  # the bench runs without the optimizer
        engine.scan(samples, now)
        alarms |= engine.changed
        engine.changed.clear()
        window = windows.add(samples)
        if window is not None and not np.isnan(window).any():
            v = model.to_vector(window)
            distance, near = nearest_normal(model, v)
            if changed := judge.window(v, distance, near, now):
                if changed.cleared_at is None:
                    changed.looks_like = looks_like(nearest_patterns(model, v - near))
                alerts[changed.id] = changed
        if bench.now >= begin:
            ids = ids or list(samples)
            rows.append([float(samples[id].value) if samples[id].quality == GOOD else np.nan for id in ids])
        if case.kind and bench.now == start:
            bench.plant.start_fault(case.kind, case.target, case.severity, case.over_min)

    now = EPOCH + bench.now
    # Whatever came and went while the plant was still settling is left out
    recent = lambda x: x.cleared_at is None or x.cleared_at > EPOCH + begin  # noqa: E731
    lost = sorted({id.split(".")[0] for id in windows.missing})
    return Recording(
        ids=ids, first=int(begin), values=np.array(rows, dtype=np.float32),
        snapshot={"type": "snapshot", "ts": now, "controller_link": True, "points": {
            id: {"value": s.value, "quality": s.quality, "ts": EPOCH + s.ts} for id, s in samples.items() if id != "SITE.RECORDING"}},
        alarms=engine.message() | {"ts": now},
        past_alarms=[describe(a, engine.rules[a.rule]) for a in alarms.values() if recent(a)],
        detector={"type": "detector", "ts": now, "state": "blind" if lost else judge.state,
                  "why": f"No good readings from {', '.join(lost)}" if lost else "",
                  "distance": None if lost or judge.distance is None else round(judge.distance, 2), "limit": round(model.limit, 2),
                  "alerts": [vars(judge.alert)] if judge.alert else []},
        alerts=[dict(vars(a)) for a in alerts.values() if recent(a)],
        logic={"type": "logic", "ts": now, "quality": GOOD, "outputs": json.loads(json.dumps(bench.explained))},
    )  # fmt: skip


class Replay:
    """A Source, like LiveSite, but reading a recording. It has no past incidents,
    so the score says what the troubleshooter does without them."""

    has_incidents = False

    def __init__(self, recording: Recording):
        self.r = recording

    def now(self) -> float:
        return self.r.end

    async def get(self, path: str, **q):
        if path not in ALLOWED:
            raise PermissionError(f"The troubleshooter may not read {path}")
        r = self.r
        if path == "/api/history":
            return self._history(**q)
        if path in ("/api/alarms/history", "/api/detector/history"):
            rows = r.past_alarms if "alarms" in path else r.alerts
            during = [a for a in rows if a["raised_at"] <= q["end"] and (a["cleared_at"] is None or a["cleared_at"] >= q["start"])]
            return sorted(during, key=lambda a: -a["raised_at"])[: q["limit"]]
        return {"/api/snapshot": r.snapshot, "/api/alarms": r.alarms, "/api/detector": r.detector, "/api/logic": r.logic}[path]

    def _history(self, point: list[str], start: float, end: float, max_points: int) -> dict:
        """The same buckets as history.py makes in the database."""
        bucket = next(b for b in BUCKETS_S if (end - start) / b <= max_points)
        first = EPOCH + self.r.first
        a, b = max(0, int(start - first)), int(end - first) + 1
        times = first + np.arange(a, b)
        group = (times // bucket).astype(int)
        points = {}
        for id in point:
            v = self.r.values[a:b, self.r.ids.index(id)]
            rows = []
            for g in np.unique(group):
                part = v[group == g]
                good = part[~np.isnan(part)]
                found = (float(good.mean()), float(good.min()), float(good.max())) if len(good) else (None, None, None)
                if len(good) or len(part) == bucket:
                    rows.append((float(g * bucket), *found, len(good) < len(part)))
            points[id] = with_gaps(rows, bucket)
        return {"start": start, "end": end, "bucket_s": bucket, "points": points}
