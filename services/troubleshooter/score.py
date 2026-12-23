"""The troubleshooter's score, on planted faults it is never told about.

    tools/score_troubleshooter.sh --tryout        practice
    tools/score_troubleshooter.sh docs/TROUBLESHOOTER.md

Each case is a simulated plant with one fault, or none, stopped at a moment that
the seed picks. The troubleshooter gets the same question every time and a
recording that holds only what the site server would know. The planted fault
stays in this file and is compared with the answer afterward.

Every finished case is a line in the log, so a run that was stopped carries on
where it was. By default Claude Code answers, with your Claude plan, through
tools/claude_worker.py. --stop-at leaves the rest of the plan's limit for other
work. --with api uses a paid key instead, and --max-usd stops it.
--rival-only uses neither.
"""

import argparse
import asyncio
import json
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path
from statistics import median

import uvicorn
from fastapi import FastAPI

from services.detector.cases import ASK_SCORE, ASK_TRYOUT, Case, fault_cases
from services.simulator.faults import KINDS
from services.troubleshooter.agent import MODEL, NoAnswer, Usage, ask
from services.troubleshooter.desk import Desk
from services.troubleshooter.replay import Recording, Replay, record

QUESTION = "Is anything wrong with the cooling right now? If so, what is the most likely cause, and where?"
AT_ONCE = 3
OUTCOMES = ["right", "wrong place", "wrong cause", "unsure", "said normal"]


def cases(first_seed: int, per_kind: int, normal: int) -> list[Case]:
    return fault_cases(first_seed, per_kind, 0) + [Case(first_seed + 50_000 + i, 0) for i in range(normal)]


def ask_after(case: Case) -> float:
    """Minutes from the start of the fault to the question."""
    return round(random.Random(case.seed + 7).uniform(60, 240))


def play(case: Case) -> Recording:
    return record(case, ask_after(case))


# --- The rival: a lookup table, with no language model. It takes the most telling
# alarm, and otherwise the detector's own "looks most like", which the
# troubleshooter is not shown.

TELLING = [(".LOST", "device_offline"), ("_FROZEN", "sensor_frozen"), (".FAN_FAIL", "fan_fail"), (".FAN_MISMATCH", "fan_fail"),
           (".FILTER_DIRTY", "filter_clog"), (".FLOW_LO", "pump_wear")]  # fmt: skip


def rival(r: Recording) -> dict:
    alarms = [a["rule"] for a in r.past_alarms if not a["rule"].startswith(("CTRL.", "SITE."))]
    for ending, cause in TELLING:
        for rule in alarms:
            if rule.endswith(ending):
                return {"verdict": "problem", "cause": cause, "where": rule.removesuffix(ending)}
    for alert in sorted(r.alerts, key=lambda a: -a["raised_at"]):
        if alert["looks_like"]:
            return {"verdict": "problem", "cause": alert["looks_like"][0]["kind"], "where": alert["looks_like"][0]["target"]}
    for rule in alarms:
        if rule.endswith(".SAT_OFF_SETPOINT"):
            return {"verdict": "problem", "cause": "valve_stuck", "where": rule.split(".")[0]}
    return {"verdict": "unsure" if alarms or r.alerts else "normal"}


# --- Marking


def same_place(kind: str, target: str, where: str) -> bool:
    """A zone or a unit may also be named by one of its own readings. A frozen
    sensor must be named exactly."""
    if where == target:
        return True
    if kind == "sensor_frozen":
        return False
    return where.startswith(target + ("_" if target in ("HALL.A", "HALL.B") else "."))


def mark(case: Case, verdict: str, cause: str | None, where: str | None) -> str:
    if case.kind is None:
        return {"normal": "right", "unsure": "unsure"}.get(verdict) or ("right" if cause == "high_load_or_weather" else "wrong cause")
    if verdict == "normal":
        return "said normal"
    if verdict == "unsure" or cause is None:
        return "unsure"
    if cause != case.kind:
        return "wrong cause"
    return "right" if same_place(case.kind, case.target, where) else "wrong place"


async def answer_all(todo: list[Case], a: argparse.Namespace, done: list[dict]) -> None:
    gate, spent, stop = asyncio.Semaphore(AT_ONCE), sum(d["usd"] for d in done), ""
    if a.answers == "api":
        import anthropic

        client = anthropic.AsyncAnthropic(timeout=180)
        put = lambda recording, usage: ask(client, Replay(recording), QUESTION, a.model, usage)  # noqa: E731
    else:
        desk, app = Desk(), FastAPI()
        app.include_router(desk.router)
        server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=8000, log_level="warning"))
        serving = asyncio.create_task(server.serve())
        put = lambda recording, usage: desk.ask(Replay(recording), QUESTION, a.model, usage)  # noqa: E731
    loop = asyncio.get_running_loop()

    async def one(case: Case) -> None:
        nonlocal spent, stop
        async with gate:
            if stop:
                return
            recording = await loop.run_in_executor(pool, play, case)
            row = {"case": asdict(case), "after_min": ask_after(case), "rival": rival(recording),
                   "noticed": bool(recording.past_alarms or recording.alerts)}
            usage, began = Usage(), loop.time()
            try:
                r = await put(recording, usage)
                row |= {"answer": r.answer, "bad_citations": r.problems, "corrected": r.corrected, "steps": r.steps,
                        "facts": {id: f.text for id, f in r.ledger.facts.items()}}
            except NoAnswer as err:
                row |= {"answer": None, "error": str(err)}
                if a.answers != "api" and not usage.usd:  # it never got going, so it says nothing about the answers
                    stop = f"Claude Code gave no answer: {err}"
                    return
            spent += usage.usd
            full = usage.limits  # {"five_hour": 0.59, "seven_day": 0.42}
            if a.answers == "api" and spent >= a.max_usd:
                stop = f"The ${a.max_usd:.2f} limit is reached."
            if any((x or 0) >= a.stop_at for x in full.values()):
                stop = f"The Claude plan is at {full}."
            row |= {"with": a.answers, "limits": usage.limits, "usd": usage.usd, "seconds": round(loop.time() - began, 1), "models": sorted(usage.models)}
            with a.log.open("a") as f:
                f.write(json.dumps(row) + "\n")
            done.append(row)
            print(f"{len(done)} answered, {outcome(row)}, ${spent:.2f} at API prices, plan limits {full}", flush=True)

    with ProcessPoolExecutor(AT_ONCE) as pool:
        await asyncio.gather(*(one(c) for c in todo))
    if stop:
        print(f"Stopped early. {stop} Run the same command to carry on.")
    if a.answers != "api":
        server.should_exit = True
        await serving


# --- The report


def outcome(row: dict) -> str:
    a, case = row["answer"], Case(**row["case"])
    if a is None:
        return "unsure"
    first = a["causes"][0] if a["causes"] else {"cause": None, "where": None}
    return mark(case, a["verdict"], first["cause"], first["where"])


def rival_outcome(row: dict) -> str:
    g = row["rival"]
    return mark(Case(**row["case"]), g["verdict"], g.get("cause"), g.get("where"))


def report(rows: list[dict], with_model: bool) -> str:
    out: list[str] = []
    say = out.append
    marks = {"Lookup table": [rival_outcome(r) for r in rows]}
    if with_model:
        marks = {"Troubleshooter": [outcome(r) for r in rows]} | marks
    faults = [i for i, r in enumerate(rows) if r["case"]["kind"]]
    healthy = [i for i, r in enumerate(rows) if not r["case"]["kind"]]

    say(f"{len(faults)} plants with one planted fault, and {len(healthy)} with none.\n")
    say("| With a fault | " + " | ".join(OUTCOMES) + " |\n|---" + "|---" * len(OUTCOMES) + "|")
    for who, m in marks.items():
        count = Counter(m[i] for i in faults)
        say(f"| {who} | " + " | ".join(str(count[o]) for o in OUTCOMES) + " |")
    say("\n| With no fault | said nothing is wrong | unsure | named a fault that isn't there |\n|---|---|---|---|")
    for who, m in marks.items():
        count = Counter(m[i] for i in healthy)
        say(f"| {who} | {count['right']} | {count['unsure']} | {count['wrong cause']} |")

    say("\n### Right cause and right place, by fault\n")
    say("| Fault | " + " | ".join(marks) + " |\n|---" + "|---" * len(marks) + "|")
    for kind, info in KINDS.items():
        mine = [i for i in faults if rows[i]["case"]["kind"] == kind]
        say(f"| {info.name} | " + " | ".join(f"{sum(m[i] == 'right' for i in mine)} of {len(mine)}" for m in marks.values()) + " |")

    say("\n### Right, by severity and by whether anything had tripped\n")
    say("| Cases | " + " | ".join(marks) + " |\n|---" + "|---" * len(marks) + "|")
    groups = [(f"Severity {s:.0%}", [i for i in faults if rows[i]["case"]["severity"] == s]) for s in (0.25, 0.5, 0.75, 1.0)]
    groups += [("An alarm or alert had come", [i for i in faults if rows[i]["noticed"]]),
               ("Nothing had tripped", [i for i in faults if not rows[i]["noticed"]])]  # fmt: skip
    for name, mine in groups:
        say(f"| {name} | " + " | ".join(f"{sum(m[i] == 'right' for i in mine)} of {len(mine)}" for m in marks.values()) + " |")

    if not with_model:
        return "\n".join(out)
    answered = [r for r in rows if r["answer"]]
    say("\n### Does its confidence mean anything?\n")
    say("| It said | Right cause and place | Anything else |\n|---|---|---|")
    for level in ("high", "medium", "low"):
        got = [outcome(r) == "right" for r in answered if r["answer"]["verdict"] == "problem" and r["answer"]["causes"] and r["answer"]["causes"][0]["confidence"] == level]
        say(f"| {level} | {sum(got)} | {len(got) - sum(got)} |")

    wrong = Counter()
    for r in answered:
        if outcome(r) == "wrong cause":
            wrong[KINDS[r["case"]["kind"]].name if r["case"]["kind"] else "No fault", (r["answer"]["causes"] or [{"cause": "a problem, no cause given"}])[0]["cause"]] += 1
    say("\n### Where it was wrong\n")
    say("| Planted | It said | Times |\n|---|---|---|")
    for (planted, said), n in wrong.most_common():
        say(f"| {planted} | {said} | {n} |")

    cited = sum(len(r["answer"]["evidence"]) for r in answered)
    say("\n### Citations, time and cost\n")
    say(f"- {cited} readings cited in {len(answered)} answers. {sum(r['corrected'] for r in answered)} answers went back once because a citation was wrong. "
        f"After that, {sum(bool(r['bad_citations']) for r in answered)} still had one.")
    say(f"- {len(rows) - len(answered)} questions got no usable answer. They count as unsure.")
    say(f"- Usual time to an answer: {median(r['seconds'] for r in rows):.0f} s, with {median(len(r.get('steps', [])) for r in rows):.0f} look-ups.")
    billed = "Cost" if all(r["with"] == "api" for r in rows) else "Run on a Claude plan, so nothing was billed. At API prices it would have been"
    say(f"- {billed}: ${sum(r['usd'] for r in rows):.2f} in all, ${sum(r['usd'] for r in rows) / len(rows):.3f} for each question.")
    say(f"- Model: {', '.join(sorted({m for r in rows for m in r['models']}))}.")
    return "\n".join(out)


START, END = "<!-- score: made by services.troubleshooter.score, don't edit -->", "<!-- /score -->"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("page", nargs="?", help="write the tables into this file")
    p.add_argument("--log", type=Path, default=Path("troubleshooter.jsonl"))
    p.add_argument("--model", default=MODEL)
    p.add_argument("--per-kind", type=int, default=8)
    p.add_argument("--normal", type=int, default=16)
    p.add_argument("--with", dest="answers", choices=["claude-code", "api"], default="claude-code")
    p.add_argument("--stop-at", type=float, default=0.8, help="how full a plan limit may get, 0 to 1")
    p.add_argument("--only", type=int, help="stop after this many cases, picked at random")
    p.add_argument("--max-usd", type=float, default=1.0)
    p.add_argument("--tryout", action="store_true", help="the practice seeds, for tuning. Never tune on the others.")
    p.add_argument("--rival-only", action="store_true", help="only the lookup table. No language model, no cost.")
    p.add_argument("--from-log", action="store_true", help="only make the tables from the log. Asks nothing.")
    a = p.parse_args()
    plan = cases(ASK_TRYOUT if a.tryout else ASK_SCORE, a.per_kind, a.normal)
    if a.rival_only:
        with ProcessPoolExecutor() as pool:
            rows = [{"case": asdict(c), "rival": rival(r), "noticed": bool(r.past_alarms or r.alerts)} for c, r in zip(plan, pool.map(play, plan))]
    elif a.from_log:
        rows = [json.loads(line) for line in a.log.read_text().splitlines()]
    else:
        rows = [json.loads(line) for line in a.log.read_text().splitlines()] if a.log.exists() else []
        seen = {r["case"]["seed"] for r in rows}
        todo = [c for c in plan if c.seed not in seen]
        random.Random(1).shuffle(todo)  # so that a run stopped early is still a fair sample
        asyncio.run(answer_all(todo[: a.only], a, rows))
    if not rows:
        raise SystemExit("Nothing was answered.")
    text = report(rows, not a.rival_only)
    print(text)
    if a.page:
        page = Path(a.page).read_text()
        Path(a.page).write_text(f"{page.split(START)[0]}{START}\n\n{text}\n\n{END}{page.split(END)[1]}")


if __name__ == "__main__":
    main()
