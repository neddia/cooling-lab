"""What the plant can't control: IT load and weather, as they vary over a day.

Both depend only on the time and a seed. The same seed gives exactly the same
day every time, so two control strategies can be compared fairly.
"""

import math
import random

DAY_S = 86_400.0


class World:
    def __init__(self, seed: int = 1):
        rng = random.Random(seed)
        # Slow waves of different lengths add up to a believable wobble
        self._waves = {
            name: [(rng.uniform(900, 9000), rng.uniform(0, 2 * math.pi)) for _ in range(4)]
            for name in ("A", "B", "outdoor")
        }

    def _wobble(self, name: str, t: float) -> float:
        """Between -1 and 1."""
        waves = self._waves[name]
        return sum(math.sin(2 * math.pi * t / length + phase) for length, phase in waves) / len(waves)

    def it_load_kw(self, zone: str, t: float) -> float:
        """t is seconds since midnight. Busiest in mid-afternoon."""
        middle, swing = {"A": (135.0, 25.0), "B": (120.0, 20.0)}[zone]
        return middle + swing * _daily(t, peak_hour=14) + 12.0 * self._wobble(zone, t)

    def outdoor_f(self, t: float) -> float:
        return 78.0 + 11.0 * _daily(t, peak_hour=16) + 2.0 * self._wobble("outdoor", t)


def _daily(t: float, peak_hour: float) -> float:
    """A smooth daily wave: 1 at the peak hour, -1 twelve hours away."""
    return math.cos(2 * math.pi * (t - peak_hour * 3600) / DAY_S)
