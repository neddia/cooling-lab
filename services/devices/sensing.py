"""What a sensor reports, given what it feels."""

import random

from services.common.points import Point


def measure(point: Point, feels: float, frozen: dict[str, float] = {}) -> float:
    """Add noise. A frozen sensor repeats one number exactly."""
    held = frozen.get(point.id)
    return feels + random.gauss(0, point.noise) if held is None else held
