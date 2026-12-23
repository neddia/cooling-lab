"""Does the search find the right past incident? Compared with something simpler.

    docker compose run --rm site python -m services.incidents.score --practice
    docker compose run --rm -v "$PWD:/app" site python -m services.incidents.score docs/INCIDENTS.md

Two tests, both against the real search in the database:

1. Typed questions (questions.yaml), written by a language model that never saw
   the incidents.
2. Simulated plants with a planted fault. The search gets the alarms and the
   detector's alert of that moment, the same text the site server would make.

"Right" is an incident with the same cause on the same kind of equipment.
"""

import argparse
import asyncio
import math
import os
import random
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import yaml

from services.detector.cases import SEEN_PRACTICE, SEEN_SCORE, Case, fault_cases
from services.incidents.search import ALIKE_AT_LEAST, IncidentSearch, current, situation, together
from services.simulator.faults import KINDS
from services.site.history import SCHEMA
from services.troubleshooter.replay import record

QUESTIONS = Path(__file__).with_name("questions.yaml")
START, END = "<!-- score: made by services.incidents.score, don't edit -->", "<!-- /score -->"


def problem(cause: str, where: str) -> str:
    """cause/kind of equipment, such as fan_fail/CRAH"""
    return f"{cause}/{re.match('[A-Z]+', where)[0]}"


def play(case: Case) -> tuple[list[dict], str]:
    r = record(case, round(random.Random(case.seed + 7).uniform(60, 240)))
    alarms = current(r.alarms["alarms"], r.end)
    return alarms, situation(alarms, r.detector["alerts"])


async def rank(search: IncidentSearch, text: str) -> tuple[dict[str, list[str]], float]:
    alike, words = await search.scores(text)
    return {
        "Meaning and keywords": together(alike, words),
        "Meaning alone": together(alike, {}),
        "Keywords alone": together(dict.fromkeys(alike, 0.0), words),
    }, max(alike.values())


def place_of(right: str, ranking: list[str], search: IncidentSearch) -> int:
    return next(n for n, id in enumerate(ranking, 1) if problem(search.record[id].cause, search.record[id].where) == right)


def table(rows: list[tuple[str, dict[str, int]]], first: str) -> list[str]:
    out = [f"| {first} | Right one first | Right one in the first three |", "|---|---|---|"]
    for method in rows[0][1]:
        at = [places[method] for _, places in rows]
        out.append(f"| {method} | {sum(p == 1 for p in at)} of {len(at)} | {sum(p <= 3 for p in at)} of {len(at)} |")
    return out


def sign_test(rows: list[tuple[str, dict[str, int]]], a: str, b: str, within: int) -> tuple[int, int, float]:
    """How often only a was right, only b was, and the chance of so uneven a split by luck."""
    only_a = sum(p[a] <= within < p[b] for _, p in rows)
    only_b = sum(p[b] <= within < p[a] for _, p in rows)
    n, k = only_a + only_b, max(only_a, only_b)
    luck = min(1.0, 2 * sum(math.comb(n, i) for i in range(k, n + 1)) / 2**n) if n else 1.0
    return only_a, only_b, luck


async def measure(practice: bool, per_kind: int) -> str:
    out: list[str] = []
    async with asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=2) as pool:
        await pool.execute(SCHEMA.read_text())
        search = IncidentSearch(SimpleNamespace(pool=pool, up=True))
        await search.load()

        asked = yaml.safe_load(QUESTIONS.read_text())["practice" if practice else "score"]
        rows, near = [], []
        for right, texts in asked.items():
            for text in texts:
                ranking, best = await rank(search, text)
                near.append((right, best))
                if right != "none":
                    rows.append((right, {m: place_of(right, r, search) for m, r in ranking.items()}))
        out += [f"### {len(rows)} typed questions\n", *table(rows, "Searched by"), ""]
        for within, name in ((1, "first"), (3, "in the first three")):
            for rival in ("Keywords alone", "Meaning alone"):
                a, b, luck = sign_test(rows, "Meaning and keywords", rival, within)
                out.append(f"- Right one {name}, both together against {rival.lower()}: {a} questions only the first got, {b} only the second. Chance of a split this uneven by luck: {luck:.0%}.")
        strange = [b for r, b in near if r == "none"]
        known = [b for r, b in near if r != "none"]
        out += [f"\n**Saying \"nothing like this\"** (likeness below {ALIKE_AT_LEAST:.2f}): right for {sum(b < ALIKE_AT_LEAST for b in strange)} of {len(strange)} questions about things the record doesn't hold, "
                f"and wrongly for {sum(b < ALIKE_AT_LEAST for b in known)} of {len(known)} about things it does.\n"]
        out += ["| Problem | Questions | " + " | ".join(rows[0][1]) + " |", "|---|---|---|---|---|"]
        for right in asked:
            mine = [p for r, p in rows if r == right]
            if mine:
                out.append(f"| {right} | {len(mine)} | " + " | ".join(str(sum(p[m] <= 3 for p in mine)) for m in mine[0]) + " |")
        out.append("\nThe right one in the first three, by problem.\n")

        cases = fault_cases(SEEN_PRACTICE if practice else SEEN_SCORE, per_kind, 0)
        with ProcessPoolExecutor(min(8, os.cpu_count())) as workers:
            played = list(workers.map(play, cases))
        rows = []
        for case, (alarms, text) in zip(cases, played):
            if text:
                right = problem(case.kind, case.target)
                if right not in {problem(i.cause, i.where) for i in search.record.values()}:
                    continue  # the record holds no such incident, so nothing could be right
                ranking, _ = await rank(search, text)
                ranking["Same alarms, no search"] = search.alarms_first(list(search.record), alarms)
                ranking["Same alarms, then the search"] = search.alarms_first(ranking["Meaning and keywords"], alarms)
                rows.append((right, {m: place_of(right, r, search) for m, r in ranking.items()}))
        out += [f"### {len(cases)} plants with a planted fault\n",
                f"{sum(not t for _, t in played)} had no alarm or alert at that moment, so there was nothing to search with. {len(cases) - len(rows) - sum(not t for _, t in played)} had a fault that is not in the record. The other {len(rows)}:\n",
                *table(rows, "Searched by"), ""]
        out += ["| Fault | Plants | " + " | ".join(rows[0][1]) + " |", "|---|---|" + "---|" * len(rows[0][1])]
        for right in dict.fromkeys(r for r, _ in rows):
            mine = [p for r, p in rows if r == right]
            out.append(f"| {KINDS[right.split('/')[0]].name} ({right.split('/')[1]}) | {len(mine)} | " + " | ".join(str(sum(p[m] <= 3 for p in mine)) for m in mine[0]) + " |")
        out.append("\nThe right one in the first three, by fault.")
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("page", nargs="?", type=Path, help="write the tables into this file")
    p.add_argument("--practice", action="store_true", help="the practice questions and seeds, for tuning. Never tune on the others.")
    p.add_argument("--per-kind", type=int, default=20)
    a = p.parse_args()
    text = asyncio.run(measure(a.practice, a.per_kind))
    print(text)
    if a.page:
        page = a.page.read_text()
        a.page.write_text(f"{page.split(START)[0]}{START}\n\n{text}\n\n{END}{page.split(END)[1]}")


if __name__ == "__main__":
    main()
