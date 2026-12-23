"""Does pgvector give the same answers as plain math, and how long does each take?

    docker compose exec site python -m services.site.check_search
"""

import asyncio
import os
import time
from types import SimpleNamespace

import asyncpg
import numpy as np

from services.detector.judge import nearest_normal, nearest_patterns
from services.site.detect import LiveDetector

ASKED = 300


async def main() -> None:
    async with asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=1) as pool:
        live = LiveDetector(SimpleNamespace(pool=pool, up=True))
        model, rng = live.model, np.random.default_rng(5)
        # Normal minutes, pushed off by a little or a lot
        some = model.library[rng.integers(len(model.library), size=ASKED)]
        asked = (some + rng.normal(0, 1, some.shape) * rng.uniform(0, 8, (ASKED, 1))).astype(np.float32)

        start = time.perf_counter()
        ours = [nearest_normal(model, v) for v in asked]
        math_ms = (time.perf_counter() - start) / ASKED * 1000
        start = time.perf_counter()
        theirs = [await live.nearest_normal(v) for v in asked]
        database_ms = (time.perf_counter() - start) / ASKED * 1000

        off = max(abs(a[0] - b[0]) / a[0] for a, b in zip(ours, theirs))
        same = 0
        for v, (_, normal) in zip(asked, ours):
            a, b = nearest_patterns(model, v - normal), await live.nearest_patterns(v - normal)
            same += a[0][0] == b[0][0] and abs(a[0][1] - b[0][1]) < 1e-3
    print(f"{ASKED} searches of {len(model.library)} normal windows")
    print(f"plain math  {math_ms:.2f} ms each\npgvector    {database_ms:.2f} ms each, with the trip to the database")
    print(f"largest difference in distance: {off:.6%}\nsame best fault pattern: {same} of {ASKED}")
    raise SystemExit(off > 0.001 or same < ASKED)


if __name__ == "__main__":
    asyncio.run(main())
