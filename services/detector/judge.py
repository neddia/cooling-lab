"""The detector itself. No network, no database, no clock of its own.

    one minute of readings -> how far is it from the most similar normal minutes?
                           -> too far, for five minutes in a row? -> alert

It never says what is broken. It says which readings don't fit, and which known
fault that looks most like.
"""

import uuid
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from services.common.points import UNITS, load
from services.detector.window import FEATURES
from services.simulator.faults import KINDS

MODEL_FILE = Path(__file__).with_name("model.npz")
NEIGHBOURS = 5  # compare with the average of this many normal minutes
RAISE_AFTER = 5  # windows in a row beyond the limit. A window is one minute.
CLEAR_AFTER = 5  # and in a row back within it
PATTERNS_ASKED = 10
LEAST_SIMILAR = 0.5  # below this, "looks like" would be a wild guess

DESCRIBE = {p.id: p for d in load()[0].values() for p in d.points}


@dataclass
class Model:
    """Made by build.py from simulated normal days and practice faults."""

    centre: np.ndarray
    scale: np.ndarray  # how much each reading differs between two similar normal minutes
    limit: float
    library: np.ndarray  # scaled normal minutes, one per row
    patterns: np.ndarray  # one direction per row: how a known fault moved the readings
    labels: list[str]  # "kind target" of each pattern

    def to_vector(self, row: np.ndarray) -> np.ndarray:
        return ((row - self.centre) / self.scale).astype(np.float32)

    def save(self, file: Path = MODEL_FILE) -> None:
        np.savez_compressed(file, features=FEATURES, **vars(self))

    @staticmethod
    def load(file: Path = MODEL_FILE) -> "Model":
        with np.load(file) as f:
            if list(f["features"]) != FEATURES:
                raise ValueError("the model was built for other readings: run services.detector.build")
            return Model(f["centre"], f["scale"], float(f["limit"]), f["library"], f["patterns"],
                         [str(x) for x in f["labels"]])  # fmt: skip


# --- Plain math versions of the two searches. The live site server asks pgvector
# instead; tools/fault_test.py checks that both give the same answer.


def nearest_normal(model: Model, vector: np.ndarray) -> tuple[float, np.ndarray]:
    """(average distance to the nearest normal minutes, their average)."""
    distances = np.sqrt(((model.library - vector) ** 2).sum(axis=1))
    closest = np.argpartition(distances, NEIGHBOURS)[:NEIGHBOURS]
    return float(distances[closest].mean()), model.library[closest].mean(axis=0)


def nearest_patterns(model: Model, difference: np.ndarray) -> list[tuple[str, float]]:
    """[(label, similarity)], best first. 1 is exactly the same direction."""
    if not len(model.patterns):
        return []
    similarity = model.patterns @ (difference / np.linalg.norm(difference))
    best = np.argsort(-similarity)[:PATTERNS_ASKED]
    return [(model.labels[i], float(similarity[i])) for i in best]


def looks_like(matches: list[tuple[str, float]]) -> list[dict]:
    """The best match of each kind of fault, best first."""
    best: dict[str, dict] = {}
    for label, similarity in matches:
        kind, target = label.split()
        if similarity >= LEAST_SIMILAR and kind not in best:
            best[kind] = {"kind": kind, "name": KINDS[kind].name, "target": target, "similarity": round(similarity, 3)}
    return list(best.values())[:3]


def explain(model: Model, vector: np.ndarray, normal: np.ndarray) -> tuple[list[dict], str]:
    """Which readings differ most from the nearest normal cases, and by how much."""
    parts = (vector - normal) ** 2
    shares = parts / parts.sum()
    value, expected = (v * model.scale + model.centre for v in (vector, normal))
    readings = [
        {
            "point": FEATURES[i],
            "value": round(float(value[i]), 3),
            "normal": round(float(expected[i]), 3),
            "difference": round(float(value[i] - expected[i]), 3),
            "share": round(float(shares[i]), 3),
        }
        for i in np.argsort(-shares)[:4]
    ]
    return readings, " ".join(_in_words(r) for r in readings[:2])


def _in_words(r: dict) -> str:
    p = DESCRIBE[r["point"]]
    units = UNITS[p.units][1]
    units = units if units == "%" else " " + units
    digits = 2 if p.units == "inH2O" else 1
    what = p.description[0].lower() + p.description[1:]
    where = "" if p.device in ("HALL", "METERS") else f"{p.device} "
    text = f"{where}{what} is {r['value']:.{digits}f}{units}. In the most similar normal cases it is {r['normal']:.{digits}f}{units}."
    return text[0].upper() + text[1:]


@dataclass
class Alert:
    raised_at: float
    distance: float
    limit: float
    readings: list[dict]
    summary: str
    looks_like: list[dict]
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    cleared_at: float | None = None


class Judge:
    """Decides when strange has lasted long enough."""

    def __init__(self, model: Model):
        self.model = model
        self.alert: Alert | None = None
        self.distance: float | None = None
        self._streak = 0  # windows in a row that argue for a change

    @property
    def state(self) -> str:
        if self.alert:
            return "alert"
        if self.distance is None:
            return "starting"
        return "unusual" if self.distance > self.model.limit else "normal"

    def window(self, vector: np.ndarray, distance: float, normal: np.ndarray, now: float) -> Alert | None:
        """Take in one complete window. Returns the alert if it was raised or
        cleared just now. A window with lost data must not be given at all, so
        it neither raises nor clears."""
        self.distance = distance
        beyond = distance > self.model.limit
        self._streak = self._streak + 1 if beyond != bool(self.alert) else 0
        if self.alert and self._streak >= CLEAR_AFTER:
            done, self.alert, self._streak = self.alert, None, 0
            done.cleared_at = now
            return done
        if not self.alert and self._streak >= RAISE_AFTER:
            readings, summary = explain(self.model, vector, normal)
            self.alert = Alert(now, round(distance, 2), round(self.model.limit, 2), readings, summary, [])
            self._streak = 0
            return self.alert
        return None
