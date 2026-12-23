"""Turns one minute of readings into one list of numbers.

The numbers are the averages of every analog sensor: temperatures, speeds,
valve positions, flow, filter pressure drop, power, IT load and outdoor air.
Commands and on/off states are left out: the basic alarms already compare those.
"""

import math

import numpy as np

from services.common.sample import GOOD, Sample

WINDOW_S = 60
# Listed one by one, so a new point can't slip in and change every distance
FEATURES = [
    "CRAH-1.SAT", "CRAH-1.RAT", "CRAH-1.SF_FBK", "CRAH-1.CHWV_FBK", "CRAH-1.FLT_DP",
    "CRAH-2.SAT", "CRAH-2.RAT", "CRAH-2.SF_FBK", "CRAH-2.CHWV_FBK", "CRAH-2.FLT_DP",
    "CH-1.CHWS_T", "CH-1.CHWR_T", "CH-1.LOAD", "CHWP-1.SPD_FBK", "CHWP-1.FLOW",
    "HALL.A_CAT", "HALL.A_HAT", "HALL.B_CAT", "HALL.B_HAT", "HALL.OAT",
    "METERS.CH1_KW", "METERS.CRAH1_KW", "METERS.CRAH2_KW", "METERS.PUMP_KW",
    "METERS.IT_A_KW", "METERS.IT_B_KW",
]  # fmt: skip


class Windows:
    def __init__(self):
        self._sums = [0.0] * len(FEATURES)
        self._count = 0
        self.missing: set[str] = set()  # readings that are lost right now

    def add(self, samples: dict[str, Sample]) -> np.ndarray | None:
        """Call once a second. Returns a row once a minute. If a reading was
        lost at any moment, its average is NaN: half a minute is not a minute."""
        self._count += 1
        self.missing = set()
        for i, id in enumerate(FEATURES):
            s = samples[id]
            if s.quality == GOOD:
                self._sums[i] += s.value
            else:
                self._sums[i] = math.nan
                self.missing.add(id)
        if self._count < WINDOW_S:
            return None
        row = np.array(self._sums) / self._count
        self._sums, self._count = [0.0] * len(FEATURES), 0
        return row
