"""One reading: a value, how much to trust it, and when it was measured."""

import time
from dataclasses import dataclass

GOOD = "good"  # fresh and trustworthy
STALE = "stale"  # was good, but it has stopped updating
BAD = "bad"  # the device itself says the reading is faulty, or there never was one

STALE_AFTER_S = 5.0


@dataclass(frozen=True)
class Sample:
    value: float | bool | None
    quality: str
    ts: float  # Unix seconds. When the value was read, not when it was passed on.

    def aged(self, now: float | None = None) -> "Sample":
        """The same reading, marked stale if it is too old. Bad stays bad."""
        now = time.time() if now is None else now
        if self.quality == GOOD and now - self.ts > STALE_AFTER_S:
            return Sample(self.value, STALE, self.ts)
        return self


NO_DATA = Sample(None, BAD, 0.0)
