"""Runs the vector detector live, beside the basic alarms.

It gets exactly what the alarms get: readings from the controller. The library
of normal minutes and the fault patterns live in pgvector, and PostgreSQL does
the searching. With the database away it is blind, and says so. The basic
alarms don't need the database.
"""

import asyncio
import hashlib
import json
import logging
import time
from collections import deque

import asyncpg
import numpy as np

from services.common.sample import Sample
from services.detector.judge import MODEL_FILE, NEIGHBOURS, PATTERNS_ASKED, Alert, Judge, Model, looks_like
from services.detector.window import Windows
from services.site.history import History, to_time, to_ts

log = logging.getLogger("detector")
DATABASE_ERRORS = (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError)


def to_text(vector: np.ndarray) -> str:
    """pgvector's own way of writing a vector: [1.5,-0.2,...]"""
    return "[" + ",".join(f"{x:.6g}" for x in vector) + "]"


class LiveDetector:
    def __init__(self, history: History):
        self.history = history
        self.model = Model.load() if MODEL_FILE.exists() else None
        self.judge = Judge(self.model) if self.model else None
        self.windows = Windows()
        self.lost: set[str] = set()  # readings missing right now
        self.unsaved: dict[str, Alert] = {}
        self._ready: deque[tuple[float, np.ndarray]] = deque(maxlen=60)
        self._loaded = False

    def add(self, samples: dict[str, Sample], now: float) -> None:
        """Called once a second. Never waits for anything."""
        row = self.windows.add(samples)
        self.lost = self.windows.missing
        if row is not None and not np.isnan(row).any():
            self._ready.append((now, row))

    async def run(self) -> None:
        if not self.model:
            log.warning("no model file: run services.detector.build")
            return
        while True:
            if self.history.up:
                try:
                    if not self._loaded:
                        await self._load()
                        self._loaded = True
                    while self._ready:
                        await self._look(*self._ready[0])
                        self._ready.popleft()
                    await self._save()
                except DATABASE_ERRORS as err:
                    log.warning("the detector's search failed: %r", err)
            await asyncio.sleep(1)

    async def _load(self) -> None:
        """Copy the model into pgvector, unless this one is already there."""
        version = hashlib.sha256(MODEL_FILE.read_bytes()).hexdigest()
        pool, model = self.history.pool, self.model
        if await pool.fetchval("SELECT version FROM detector_model") != version:
            async with pool.acquire() as db, db.transaction():
                await db.execute("TRUNCATE detector_model, normal_windows, fault_patterns")
                await db.execute(
                    "INSERT INTO normal_windows (v) SELECT x::vector FROM unnest($1::text[]) x",
                    [to_text(v) for v in model.library],
                )
                await db.execute(
                    "INSERT INTO fault_patterns (label, v) SELECT l, x::vector FROM unnest($1::text[], $2::text[]) t(l, x)",
                    model.labels, [to_text(v) for v in model.patterns],
                )  # fmt: skip
                await db.execute("INSERT INTO detector_model (version) VALUES ($1)", version)
            log.info("loaded %d normal windows and %d fault patterns", len(model.library), len(model.labels))
        # Carry on with an alert from before a restart
        if self.judge.alert is None:
            row = await pool.fetchrow("SELECT * FROM detector_alerts WHERE cleared_at IS NULL ORDER BY raised_at DESC LIMIT 1")
            self.judge.alert = to_alert(row) if row else None

    async def nearest_normal(self, vector: np.ndarray) -> tuple[float, np.ndarray]:
        """(average distance to the nearest normal windows, their average)."""
        rows = await self.history.pool.fetch(
            "SELECT v <-> $1::text::vector AS distance, v::real[] AS v FROM normal_windows ORDER BY 1 LIMIT $2",
            to_text(vector), NEIGHBOURS,
        )  # fmt: skip
        return float(np.mean([r["distance"] for r in rows])), np.mean([r["v"] for r in rows], axis=0)

    async def nearest_patterns(self, difference: np.ndarray) -> list[tuple[str, float]]:
        """<=> is cosine distance: it compares directions, not sizes. So a mild
        stuck valve matches a bad one."""
        rows = await self.history.pool.fetch(
            "SELECT label, 1 - (v <=> $1::text::vector) AS similarity FROM fault_patterns ORDER BY 2 DESC LIMIT $2",
            to_text(difference), PATTERNS_ASKED,
        )  # fmt: skip
        return [(r["label"], r["similarity"]) for r in rows]

    async def _look(self, now: float, row: np.ndarray) -> None:
        vector = self.model.to_vector(row)
        distance, normal = await self.nearest_normal(vector)
        # Ask before judging: if the database fails here, nothing has changed yet
        guess = looks_like(await self.nearest_patterns(vector - normal))
        changed = self.judge.window(vector, distance, normal, now)
        if changed:
            if changed.cleared_at is None:
                changed.looks_like = guess
            self.unsaved[changed.id] = changed

    async def _save(self) -> None:
        for id, a in list(self.unsaved.items()):
            await self.history.pool.execute(
                """INSERT INTO detector_alerts (id, raised_at, cleared_at, details) VALUES ($1, $2, $3, $4)
                   ON CONFLICT (id) DO UPDATE SET cleared_at = excluded.cleared_at""",
                id, to_time(a.raised_at), to_time(a.cleared_at),
                json.dumps({k: getattr(a, k) for k in DETAILS}),
            )  # fmt: skip
            self.unsaved.pop(id, None)

    async def past_alerts(self, start: float, end: float, limit: int) -> list[dict]:
        rows = await self.history.pool.fetch(
            """SELECT * FROM detector_alerts
               WHERE raised_at <= $2 AND (cleared_at IS NULL OR cleared_at >= $1)
               ORDER BY raised_at DESC LIMIT $3""",
            to_time(start), to_time(end), limit,
        )  # fmt: skip
        return [vars(to_alert(r)) for r in rows]

    def message(self) -> dict:
        state, why = ("starting", "There are no normal minutes to compare with") if not self.judge else (self.judge.state, "")
        if self.judge:
            if self.lost:
                devices = sorted({id.split(".")[0] for id in self.lost})
                state, why = "blind", f"No good readings from {', '.join(devices)}"
            elif not self.history.up:
                state, why = "blind", "The database is unreachable, and it does the searching"
        distance = self.judge.distance if self.judge and state != "blind" else None
        return {
            "type": "detector",
            "ts": time.time(),
            "state": state,
            "why": why,
            "distance": None if distance is None else round(distance, 2),
            "limit": round(self.model.limit, 2) if self.model else None,
            "alerts": [vars(self.judge.alert)] if self.judge and self.judge.alert else [],
        }


DETAILS = ("distance", "limit", "readings", "summary", "looks_like")


def to_alert(r: asyncpg.Record) -> Alert:
    return Alert(id=str(r["id"]), raised_at=to_ts(r["raised_at"]), cleared_at=to_ts(r["cleared_at"]), **json.loads(r["details"]))
