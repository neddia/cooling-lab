"""Have we seen this before? Finds the past incidents most like a description.

    description -> 384 numbers -> pgvector: which incidents mean about the same?
                -> its words   -> pg_textsearch: which incidents use the same words?
                -> both rankings together -> the best few

If alarms are given too, incidents that had the same alarms go first, and the
search only orders the rest. Matching alarms needs no search, and does better.

The record is services/incidents/incidents.yaml. All of it is made up.
"""

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import yaml

from services.detector.judge import DESCRIBE
from services.incidents.embed import TextModel, plain
from services.site.alarms import load_rules

log = logging.getLogger("incidents")
RECORD = Path(__file__).with_name("incidents.yaml")
TEXT_MODEL_NAME = "all-MiniLM-L6-v2"
ALIKE_AT_LEAST = 0.40  # below this, the best match is no match. Set on practice questions.
JUST_NOW_S = 600
HEAD_START = 10  # how fast a lower place loses its worth when two rankings are added


RULES = {r.id: r for r in load_rules()}


def mirrored(rule: str) -> str:
    """The same alarm on the twin unit, or in the other zone."""
    return re.sub(r"(?<=CRAH-)[12]|(?<=HALL\.)[AB]", lambda m: {"1": "2", "2": "1", "A": "B", "B": "A"}[m[0]], rule)


@dataclass(frozen=True)
class Incident:
    id: str
    when: str
    where: str
    cause: str
    title: str
    alarms: list[str]
    saw: str
    notes: str
    fix: str

    @property
    def text(self) -> str:
        """What is searched. The repair is left out: nobody knows it yet when asking."""
        alarms = ". ".join(RULES[a].description for a in self.alarms)
        return plain(f"{self.title}. {alarms}. {self.saw} {self.notes}")

    def same_alarms(self, rules: set[str]) -> list[str]:
        """Which of its alarms are in `rules`. What happened to one unit can happen
        to its twin, so the incident is also tried mirrored, but only as a whole:
        CRAH-1 stays one unit and CRAH-2 the other."""
        as_it_was = [a for a in self.alarms if a in rules]
        on_the_twin = [a for a in self.alarms if mirrored(a) in rules]
        return max(as_it_was, on_the_twin, key=len)

    def shares(self, rules: set[str]) -> float:
        """How much its alarms and these are the same, 0 to 1"""
        same = len(self.same_alarms(rules))
        return same / (len(self.alarms) + len(rules) - same) if rules else 0.0


def load_record(file: Path = RECORD) -> list[Incident]:
    return [Incident(**i | {"when": str(i["when"])}) for i in yaml.safe_load(file.read_text())["incidents"]]


def to_text(vector) -> str:
    return "[" + ",".join(f"{x:.6g}" for x in vector) + "]"


def together(by_meaning: dict[str, float], by_words: dict[str, float]) -> list[str]:
    """One ranking out of two, best first. Only the places count, because a
    likeness of 0.5 and a keyword score of 7 can't be added."""
    worth = dict.fromkeys(by_meaning, 0.0)
    for scores in (by_meaning, by_words):
        found = sorted((id for id, s in scores.items() if s > 0), key=lambda id: -scores[id])
        for place, id in enumerate(found):
            worth[id] += 1 / (HEAD_START + place)
    return sorted(worth, key=lambda id: -worth[id])


class IncidentSearch:
    def __init__(self, history):
        self.history = history  # for its connection to the database
        self.record = {i.id: i for i in load_record()}
        self.model: TextModel | None = None
        self.ready = False

    async def run(self) -> None:
        """Copy the record into the database, once it is there."""
        while not self.ready:
            if self.history.up:
                try:
                    await self.load()
                except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as err:
                    log.warning("could not load the past incidents: %r", err)
                except Exception:  # no model file, for one. The alarms must go on without this.
                    log.exception("the search over past incidents can't start")
                    return
            await asyncio.sleep(1)

    async def load(self) -> None:
        self.model = self.model or await asyncio.to_thread(TextModel)
        incidents = list(self.record.values())
        version = hashlib.sha256((TEXT_MODEL_NAME + "".join(i.text for i in incidents)).encode()).hexdigest()
        pool = self.history.pool
        if await pool.fetchval("SELECT max(version) FROM incidents HAVING count(*) = $1 AND min(version) = max(version)", len(incidents)) != version:
            vectors = await asyncio.to_thread(lambda: [self.model.vector(i.text) for i in incidents])
            async with pool.acquire() as db, db.transaction():
                await db.execute("TRUNCATE incidents")
                await db.executemany(
                    "INSERT INTO incidents (id, body, v, version) VALUES ($1, $2, $3::text::vector, $4)",
                    [(i.id, i.text, to_text(v), version) for i, v in zip(incidents, vectors)],
                )
            log.info("loaded %d past incidents", len(incidents))
        self.ready = True

    async def scores(self, text: str) -> tuple[dict[str, float], dict[str, float]]:
        """Every incident's likeness in meaning, and in words. With this few
        rows both are worked out for all of them, so nothing is approximate."""
        text = plain(text)
        vector = await asyncio.to_thread(self.model.vector, text)
        # <=> is cosine distance. <@> is a BM25 keyword score, made negative.
        rows = await self.history.pool.fetch(
            """SELECT id, 1 - (v <=> $1::text::vector) AS alike,
                      -(body <@> to_bm25query($2, 'incidents_by_words')) AS words
               FROM incidents""",
            to_text(vector), text,
        )  # fmt: skip
        return {r["id"]: r["alike"] for r in rows}, {r["id"]: r["words"] for r in rows}

    def alarms_first(self, ranking: list[str], alarms: list[dict]) -> list[str]:
        """An alarm that has cleared still tells something, so it counts. But when
        two incidents share as much, the alarms that are still on decide."""
        listed = {a["rule"] for a in alarms}
        still_on = {a["rule"] for a in alarms if a["cleared_at"] is None}
        def shared(id: str) -> tuple[float, float]:
            i = self.record[id]
            return -i.shares(listed), -i.shares(still_on)
        return sorted(ranking, key=shared)  # ties keep their order

    async def find(self, text: str, alarms: list[dict] = [], limit: int = 3) -> dict:
        alike, words = await self.scores(text)
        best = self.alarms_first(together(alike, words), alarms)[:limit]
        now = {a["rule"] for a in alarms}
        same = {id: self.record[id].same_alarms(now) for id in best}
        return {
            "text": text,
            "made_up": True,  # the whole record is
            # False: these are the nearest, but not near
            "seen_before": max(alike.values()) >= ALIKE_AT_LEAST or any(same.values()),
            "incidents": [vars(self.record[id]) | {"alike": round(alike[id], 2), "same_alarms": same[id]} for id in best],
        }


# --- What is going on now, in words


def current(alarms: list[dict], now: float) -> list[dict]:
    """The alarms that belong to the present trouble. A cleared alarm stays listed
    until someone acknowledges it, perhaps for hours. It counts if it was still on
    when the oldest active alarm came. With none active, it counts for a while, as
    a device that comes and goes has no alarm half of the time."""
    active = [a["raised_at"] for a in alarms if a["cleared_at"] is None]
    since = min(active, default=now - JUST_NOW_S)
    return [a for a in alarms if a["cleared_at"] is None or a["cleared_at"] >= since]


def situation(alarms: list[dict], alerts: list[dict]) -> str:
    """The alarms and the detector's alert as one description. Both in the form
    in which the site server sends them. Empty if there is nothing to report."""
    said = list(dict.fromkeys(a["description"] for a in alarms))
    for alert in alerts:
        for r in alert["readings"]:
            p = DESCRIBE[r["point"]]
            device = "" if p.device in ("HALL", "METERS") else f"{p.device} "
            said.append(f"{device}{p.description} {'higher' if r['difference'] > 0 else 'lower'} than usual")
    return ". ".join(said)
