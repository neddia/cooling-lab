"""The troubleshooter without a language model: a scripted stand-in asks for
look-ups and answers, so everything around the model is tested for free."""

import asyncio
import json
from types import SimpleNamespace as Obj

import httpx
import pytest
from fastapi import FastAPI

from services.detector.cases import Case
from services.simulator.faults import KINDS
from services.troubleshooter import agent, source
from services.troubleshooter.agent import ANSWER, CAUSES, PLACES, SYSTEM, NoAnswer, ask
from services.troubleshooter.desk import Desk
from services.troubleshooter.ledger import Ledger, same
from services.troubleshooter.replay import Replay, record
from services.troubleshooter.score import mark, rival, same_place
from services.troubleshooter.tools import EQUIPMENT, POINTS, SPECS, BadRequest, Tools

DRIFT = Case(500_900, 0, "sensor_drift", "CRAH-1", 1.0, 20.0)


@pytest.fixture(scope="module")
def recording():
    return record(DRIFT, 40)


def say(stop: str, *content) -> Obj:
    usage = Obj(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=None)
    return Obj(stop_reason=stop, content=list(content), usage=usage, model=agent.MODEL)


def look(name: str, **args) -> Obj:
    return Obj(type="tool_use", id=f"t-{name}", name=name, input=args)


def reply(reading: str, value: float | None, cause="sensor_drift", where="CRAH-1.SAT") -> Obj:
    return Obj(type="text", text=json.dumps({
        "verdict": "problem", "answer": f"The sensor is off [{reading}].",
        "causes": [{"cause": cause, "where": where, "confidence": "medium", "why": f"See [{reading}]."}],
        "evidence": [{"reading": reading, "value": value, "says": "x"}], "not_sure": "", "next_check": "Measure it."}))  # fmt: skip


class Scripted:
    """Stands in for the Anthropic client."""

    def __init__(self, *script):
        self.script, self.requests = list(script), []
        self.beta = Obj(messages=self)

    async def create(self, **request):
        self.requests.append(request | {"messages": list(request["messages"])})
        return self.script.pop(0)


def run(recording, *script):
    client = Scripted(*script)
    return asyncio.run(ask(client, Replay(recording), "What is wrong?")), client


def test_every_tool_reads_and_numbers_its_facts(recording):
    ledger = Ledger()
    tools = Tools(Replay(recording), ledger)
    args = {"live_values": {"equipment": list(EQUIPMENT)}, "trend": {"points": ["CRAH-1.SAT", "CRAH-1.EN"], "hours": 1}, "alarms": {"hours": 2},
            "detector": {"hours": 2}, "equipment": {"names": ["CRAH-1"]}, "control_logic": {}, "usual_values": {}}  # fmt: skip
    assert set(args) == {s["name"] for s in SPECS}
    for name, a in args.items():
        before = len(ledger.facts)
        text = asyncio.run(tools.run(name, a))
        assert len(ledger.facts) > before and f"[R{before + 1}]" in text, name


def test_usual_values_shows_what_the_drift_did_and_little_else(recording):
    ledger = Ledger()
    asyncio.run(Tools(Replay(recording), ledger).run("usual_values", {}))
    in_spreads = {f.text.split(":")[0]: abs(f.numbers[2]) / f.numbers[3] for f in ledger.facts.values()}
    # The loop holds the wrong reading on setpoint, so the valve and the air show it instead
    assert in_spreads["CRAH-1.SAT"] < 4 < in_spreads["CRAH-1.CHWV_FBK"]


def test_nothing_the_model_sees_names_the_planted_fault(recording):
    everything = json.dumps([vars(recording) | {"values": None}], default=str)
    assert "DRIFT" not in repr(vars(recording).keys()).upper() and "severity\": 1.0" not in everything
    ledger = Ledger()
    tools = Tools(Replay(recording), ledger)
    text = asyncio.run(tools.run("detector", {"hours": 4})) + asyncio.run(tools.run("alarms", {"hours": 4}))
    assert not any(kind in text or info.name in text for kind, info in KINDS.items())


def test_only_reading_is_possible():
    assert not any(word in path for path in source.ALLOWED for word in ("ack", "fault", "config"))
    with pytest.raises(PermissionError):
        asyncio.run(source.LiveSite("http://nowhere").get("/api/alarms/x/ack"))
    code = open(source.__file__).read()
    assert ".post(" not in code and ".put(" not in code and ".delete(" not in code


def test_a_right_citation_passes(recording):
    r, client = run(recording, say("tool_use", look("live_values", equipment=["HALL"])), say("end_turn", reply("R1", None)))
    assert not r.problems and not r.corrected and r.steps[0]["tool"] == "live_values"
    assert client.requests[1]["messages"][2]["content"][0]["content"].startswith("[R1] HALL.A_CAT")
    assert r.usd == pytest.approx(2 * (1000 * 4 + 100 * 20) / 1e6)


def test_a_made_up_reading_goes_back_and_is_reported_if_it_stays(recording):
    look_up = say("tool_use", look("live_values", equipment=["HALL"]))
    r, client = run(recording, look_up, say("end_turn", reply("R99", 70.0)), say("end_turn", reply("R1", None)))
    assert r.corrected and not r.problems and "R99 was never looked up" in client.requests[2]["messages"][-1]["content"]
    look_up = say("tool_use", look("live_values", equipment=["HALL"]))
    r, _ = run(recording, look_up, say("end_turn", reply("R1", -40.0)), say("end_turn", reply("R1", -40.0)))
    assert "R1 does not say -40" in r.problems[0]


def test_bad_look_ups_are_explained_to_the_model(recording):
    bad = [look("trend", points=["CRAH-9.SAT"], hours=1), look("trend", points=["HALL.OAT"], hours=999), look("reboot"),
           look("live_values", equipment="HALL"), look("alarms", hours="two"), look("trend", points=[], hours=1)]  # fmt: skip
    _, client = run(recording, say("tool_use", *bad), say("end_turn", reply("R1", None)), say("end_turn", reply("R1", None)))
    results = client.requests[1]["messages"][2]["content"]
    assert len(results) == len(bad) and all(r["is_error"] for r in results)


def test_it_must_answer_after_the_last_look_up(recording):
    looks = [say("tool_use", look("alarms", hours=1)) for _ in range(agent.MAX_ROUNDS)]
    _, client = run(recording, *looks, say("end_turn", reply("R1", None)))
    assert [r["tool_choice"]["type"] for r in client.requests] == ["auto"] * agent.MAX_ROUNDS + ["none"]


@pytest.mark.parametrize("response", [say("refusal"), say("max_tokens"), say("end_turn"), say("end_turn", Obj(type="text", text="{")),
                                      say("schema_enforcement_failed", look("alarms", hours=1))])  # fmt: skip
def test_no_answer_is_said_to_be_no_answer(recording, response):
    with pytest.raises(NoAnswer):
        run(recording, response)


def test_a_site_that_is_down_is_an_answer_too():
    client = Scripted(say("tool_use", look("alarms", hours=1)), *[say("end_turn", reply("R1", None))] * 2)
    r = asyncio.run(ask(client, source.LiveSite("http://127.0.0.1:9"), "What is wrong?"))
    assert "not answering" in client.requests[1]["messages"][2]["content"][0]["content"] and r.problems


def test_quotes_may_be_rounded_but_not_changed():
    assert same(65.2, 65.2341) and same(65, 65.2341) and same(0.51, 0.5061) and not same(65.3, 65.2341) and not same(66, 65.2341)


def test_the_list_of_causes_holds_every_fault_and_more():
    assert set(KINDS) < set(CAUSES) and len(CAUSES) >= len(KINDS) + 5
    assert all(any(same_place(kind, t, p) for p in PLACES) for kind, k in KINDS.items() for t in k.targets)
    assert "$ref" not in json.dumps(ANSWER) and all(p in SYSTEM for p in POINTS)


def test_marking():
    leak, frozen = Case(1, 0, "hot_air_leak", "HALL.A"), Case(1, 0, "sensor_frozen", "CRAH-1.SAT")
    assert mark(leak, "problem", "hot_air_leak", "HALL.A_CAT") == "right"
    assert mark(leak, "problem", "hot_air_leak", "HALL.B") == "wrong place"
    assert mark(leak, "unsure", "hot_air_leak", "HALL.A") == "unsure" and mark(leak, "normal", None, None) == "said normal"
    assert mark(frozen, "problem", "sensor_frozen", "CRAH-1") == "wrong place"
    assert mark(Case(1, 0), "normal", None, None) == "right" and mark(Case(1, 0), "problem", "other", "CH-1") == "wrong cause"


def test_the_recording_shows_a_lost_device():
    r = record(Case(500_901, 0, "device_offline", "CRAH-2", 1.0), 5)
    text = asyncio.run(Tools(Replay(r), Ledger()).run("live_values", {"equipment": ["CRAH-2"]}))
    assert "quality stale" in text and rival(r) == {"verdict": "problem", "cause": "device_offline", "where": "CRAH-2"}
    assert r.detector["state"] == "blind" and set(EQUIPMENT) >= {"CRAH-2"}
    with pytest.raises(BadRequest):
        asyncio.run(Tools(Replay(r), Ledger()).run("nothing", {}))


# --- Through Claude Code (desk.py and tools/claude_worker.py)


def load_worker():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("claude_worker", Path(__file__).parents[1] / "tools" / "claude_worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def at_the_desk(recording, *calls, report=None):
    """Play the worker and Claude Code: take the job, make the calls, report."""
    async def go():
        desk, app, said = Desk(), FastAPI(), []
        app.include_router(desk.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://desk") as http:
            asking = asyncio.create_task(desk.ask(Replay(recording), "What is wrong?"))
            await asyncio.sleep(0)
            job = (await http.post("/work")).json()
            assert (await http.post("/work")).json() == {"id": None} and (await http.post("/mcp/guess", json={})).status_code == 404

            async def mcp(method, **params):
                return (await http.post(f"/mcp/{job['id']}", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})).json()["result"]

            assert (await mcp("initialize", protocolVersion="2025-06-18"))["protocolVersion"] == "2025-06-18"
            assert {t["name"] for t in (await mcp("tools/list"))["tools"]} == {s["name"] for s in SPECS} | {"give_answer"} == set(job["tools"])
            for name, args in calls:
                said.append(await mcp("tools/call", name=name, arguments=args))
            await http.post(f"/work/{job['id']}/done", json=report or {"usd": 0.1, "models": ["m"]})
            return await asking, said

    return asyncio.run(go())


def as_input(answer: Obj) -> dict:
    return json.loads(answer.text)


def test_claude_code_gets_the_same_look_ups_and_the_same_check(recording):
    hall, good, bad = ("live_values", {"equipment": ["HALL"]}), as_input(reply("R1", None)), as_input(reply("R99", None))
    r, said = at_the_desk(recording, hall, ("give_answer", good))
    assert not r.problems and not r.corrected and said[0]["content"][0]["text"].startswith("[R1] HALL.A_CAT") and r.models == {"m"}
    r, said = at_the_desk(recording, hall, ("give_answer", bad), ("give_answer", good))
    assert r.corrected and not r.problems and said[1]["isError"] and "R99 was never looked up" in said[1]["content"][0]["text"]
    r, _ = at_the_desk(recording, hall, *[("give_answer", bad)] * 3)
    assert "R99" in r.problems[0]


def test_an_answer_that_does_not_fit_the_form_is_not_taken(recording):
    odd = as_input(reply("R1", None)) | {"verdict": "maybe"}
    with pytest.raises(NoAnswer, match="without giving an answer"):
        at_the_desk(recording, ("give_answer", odd), ("reboot", {}), ("give_answer", {}))
    with pytest.raises(NoAnswer, match="stopped"):
        at_the_desk(recording, report={"problem": "It was stopped."})


def test_the_worker_keeps_keys_and_tools_away_from_claude_code(monkeypatch):
    worker = load_worker()
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "DB_PASSWORD"):
        monkeypatch.setenv(name, "x")
    assert not any(k.startswith("ANTHROPIC") or k in ("CLAUDE_CODE_USE_BEDROCK", "DB_PASSWORD") for k in worker.clean_environment())
    job = {"id": "1", "tools": ["alarms"], "system": "s", "model": "m", "effort": "low"}
    c = worker.command(job)
    assert c[c.index("--tools") + 1] == "" and c[c.index("--setting-sources") + 1] == "" and "--strict-mcp-config" in c
    fine = {"tools": ["mcp__plant__alarms"], "mcp_servers": [{"name": "plant"}], "apiKeySource": "none"}
    assert not worker.not_as_agreed(fine, job)
    for change in ({"tools": ["mcp__plant__alarms", "Bash"]}, {"mcp_servers": [{"name": "plant"}, {"name": "drive"}]}, {"apiKeySource": "ANTHROPIC_API_KEY"}):
        assert worker.not_as_agreed(fine | change, job)
    assert worker.not_as_agreed({}, job)
