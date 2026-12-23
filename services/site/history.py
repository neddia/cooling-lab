"""Saves readings and alarms in TimescaleDB, and reads them back for trends.

If the database is away, new rows wait in memory and are saved when it returns.
Live values and alarms never wait for the database.
"""

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import asyncpg

from services.common.sample import GOOD, STALE, STALE_AFTER_S, Sample
from services.site.alarms import Alarm, AlarmEngine

log = logging.getLogger("history")
SCHEMA = Path(__file__).with_name("schema.sql")
MAX_WAITING = 200_000  # rows kept in memory: about an hour for the full plant
BATCH = 5_000
BUCKETS_S = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 43200, 86400]


def to_time(ts: float | None) -> datetime | None:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc)


def to_ts(t: datetime | None) -> float | None:
    return None if t is None else t.timestamp()


class Recorder:
    """Decides which readings are worth a row."""

    def __init__(self):
        self.waiting: deque[tuple] = deque(maxlen=MAX_WAITING)
        self.dropped = 0
        self._last: dict[str, tuple[str, float]] = {}

    def add(self, samples: dict[str, Sample]) -> None:
        """Keep each new good reading. When data is lost, keep one row with no
        value, which marks where the gap starts."""
        for id, s in samples.items():
            if not s.ts:
                continue  # nothing has ever arrived
            quality, last_ts = self._last.get(id, (None, 0.0))
            if s.quality == GOOD:
                if quality == GOOD and s.ts <= last_ts:
                    continue  # the same reading as last time
                ts, value = s.ts, float(s.value)
            else:
                if s.quality == quality:
                    continue
                # When it was lost, not when we noticed: a newer good reading
                # may already be on its way, and must come after this row
                lost_at = s.ts + STALE_AFTER_S if s.quality == STALE else s.ts
                ts, value = max(lost_at, last_ts + 0.001), None
            row = (to_time(ts), id, value, s.quality)
            self._last[id] = (s.quality, ts)
            self.dropped += len(self.waiting) == MAX_WAITING
            self.waiting.append(row)


class History:
    def __init__(self, url: str, engine: AlarmEngine):
        self.url, self.engine = url, engine
        self.recorder = Recorder()
        self.pool: asyncpg.Pool | None = None
        self.up = False
        self._restored = False

    async def run(self) -> None:
        """Save once a second. After any failure, reconnect."""
        while True:
            try:
                self.pool = await asyncpg.create_pool(
                    self.url, min_size=1, max_size=4, timeout=5, command_timeout=15
                )
                await self.pool.execute(SCHEMA.read_text())
                if not self._restored:  # only once: after that, the engine knows best
                    self.engine.restore(await self._latest_alarms())
                    self._restored = True
                log.info("connected to the database")
                while True:
                    await self.flush()
                    self.up = True
                    await asyncio.sleep(1)
            except (OSError, asyncio.TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as err:
                if self.up or self.pool is None:
                    log.warning("database unavailable, keeping rows in memory: %r", err)
                self.up = False
                if self.pool:
                    self.pool.terminate()
            await asyncio.sleep(2)

    async def flush(self) -> None:
        """Rows leave memory only after the database has confirmed them."""
        waiting = self.recorder.waiting
        while waiting:
            rows = [waiting[i] for i in range(min(BATCH, len(waiting)))]
            await self.pool.execute(
                """INSERT INTO readings (ts, point, value, quality)
                   SELECT * FROM unnest($1::timestamptz[], $2::text[], $3::float8[], $4::text[])
                   ON CONFLICT DO NOTHING""",
                *map(list, zip(*rows)),
            )
            # New rows may have pushed old ones out while we waited
            while waiting and rows and waiting[0] is not rows[0]:
                rows.pop(0)
            for _ in rows:
                waiting.popleft()
        if self.recorder.dropped:
            log.warning("the database was away too long: %d readings lost", self.recorder.dropped)
            self.recorder.dropped = 0

        for id, a in list(self.engine.changed.items()):
            saved = (a.acked_at, a.cleared_at)
            await self.pool.execute(
                """INSERT INTO alarms (id, rule, value, raised_at, acked_at, cleared_at)
                   VALUES ($1, $2, $3, $4, $5, $6)
                   ON CONFLICT (id) DO UPDATE
                   SET acked_at = excluded.acked_at, cleared_at = excluded.cleared_at""",
                id, a.rule, None if a.value is None else float(a.value),
                to_time(a.raised_at), to_time(a.acked_at), to_time(a.cleared_at),
            )  # fmt: skip
            if saved == (a.acked_at, a.cleared_at):  # else it changed again: save it next time
                self.engine.changed.pop(id, None)

    async def _latest_alarms(self) -> list[Alarm]:
        rows = await self.pool.fetch(
            "SELECT DISTINCT ON (rule) * FROM alarms ORDER BY rule, raised_at DESC"
        )
        return [to_alarm(r) for r in rows]

    async def past_alarms(self, start: float, end: float, limit: int) -> list[Alarm]:
        """Every alarm that was active at some moment in the period, newest first."""
        rows = await self.pool.fetch(
            """SELECT * FROM alarms
               WHERE raised_at <= $2 AND (cleared_at IS NULL OR cleared_at >= $1)
               ORDER BY raised_at DESC LIMIT $3""",
            to_time(start), to_time(end), limit,
        )  # fmt: skip
        return [to_alarm(r) for r in rows]

    async def trend(self, point: str, start: float, end: float, max_points: int) -> dict:
        bucket = next((b for b in BUCKETS_S if (end - start) / b <= max_points), BUCKETS_S[-1])
        rows = await self.pool.fetch(
            """SELECT time_bucket(make_interval(secs => $4), ts) AS t,
                      avg(value) AS avg, min(value) AS min, max(value) AS max,
                      bool_or(quality <> 'good') AS lost
               FROM readings WHERE point = $1 AND ts >= $2 AND ts <= $3
               GROUP BY t ORDER BY t""",
            point, to_time(start), to_time(end), float(bucket),
        )  # fmt: skip
        return {"bucket_s": bucket, "rows": with_gaps([(to_ts(r["t"]), *list(r)[1:]) for r in rows], bucket)}


def with_gaps(buckets: list[tuple], bucket_s: float) -> list[list]:
    """[ts, average, lowest, highest] per bucket. A row of nulls marks lost
    data, so a chart breaks its line there instead of drawing across."""
    out, previous = [], None
    for ts, avg, low, high, lost in buckets:
        if previous is not None and ts - previous > bucket_s + STALE_AFTER_S:
            out.append([previous + bucket_s, None, None, None])  # nobody was recording
        out.append([ts, avg, low, high])
        if lost and avg is not None:
            out.append([ts + bucket_s / 2, None, None, None])
        previous = ts
    return out


def to_alarm(r: asyncpg.Record) -> Alarm:
    return Alarm(
        rule=r["rule"], id=str(r["id"]), value=r["value"],
        raised_at=to_ts(r["raised_at"]), acked_at=to_ts(r["acked_at"]), cleared_at=to_ts(r["cleared_at"]),
    )  # fmt: skip
