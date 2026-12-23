"""The simpler rival, only used in the score: no library and no search.

A normal plant is driven by three things: the IT load of each zone and the
weather. So fit a formula that predicts every other reading from those three.
Strange means far from the prediction.
"""

import numpy as np

from services.detector.judge import CLEAR_AFTER, RAISE_AFTER, Model
from services.detector.window import FEATURES

DRIVERS = [FEATURES.index(id) for id in ("METERS.IT_A_KW", "METERS.IT_B_KW", "HALL.OAT")]
OTHERS = [i for i in range(len(FEATURES)) if i not in DRIVERS]


class Formula:
    def __init__(self, model: Model):
        rows = model.library * model.scale + model.centre  # the same normal minutes
        self.weights = np.linalg.lstsq(self._terms(rows), rows, rcond=None)[0]
        self.usual_miss = (rows - self._terms(rows) @ self.weights).std(axis=0)

    @staticmethod
    def _terms(rows: np.ndarray) -> np.ndarray:
        """1, a, b, w, and every product of two of them: curves, not just lines."""
        a, b, w = ((rows[:, DRIVERS] - [120, 120, 70]) / [50, 50, 25]).T
        return np.column_stack([np.ones(len(a)), a, b, w, a * a, b * b, w * w, a * b, a * w, b * w])

    def strangeness(self, rows: np.ndarray) -> np.ndarray:
        misses = (rows - self._terms(rows) @ self.weights) / self.usual_miss
        return np.sqrt((misses[:, OTHERS] ** 2).sum(axis=1))


def raised(strangeness: np.ndarray, minutes: np.ndarray, limit: float) -> list[float]:
    """When alerts were raised, by the detector's own rule for how long it must last."""
    out, active, streak = [], False, 0
    for minute, x in zip(minutes, strangeness):
        if np.isnan(x):
            continue
        streak = streak + 1 if (x > limit) != active else 0
        if streak >= (CLEAR_AFTER if active else RAISE_AFTER):
            active, streak = not active, 0
            if active:
                out.append(float(minute))
    return out
