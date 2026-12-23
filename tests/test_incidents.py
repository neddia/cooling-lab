"""The search over past incidents, without the database. services/incidents/score.py
tests the search in the database."""

import asyncio
import os

import pytest
import yaml

from services.detector import cases
from services.incidents.embed import FOLDER, SIZE, TextModel, plain
from services.incidents.score import QUESTIONS, problem
from services.incidents.search import IncidentSearch, current, load_record, mirrored, situation, together
from services.site.alarms import load_rules
from services.troubleshooter.agent import CAUSES, PLACES
from services.troubleshooter.ledger import Ledger
from services.troubleshooter.tools import SPECS, BadRequest, Tools

RECORD = load_record()


def on(rule: str) -> dict:
    return {"rule": rule, "cleared_at": None}


class Site:
    """Stands in for the site server's search."""

    has_incidents = True

    def __init__(self, seen_before=True):
        self.seen_before = seen_before

    async def get(self, path, **params):
        assert path == "/api/incidents/search" and params["text"]
        return {"seen_before": self.seen_before, "incidents": [vars(i) for i in RECORD[:2]]}


def test_the_record_uses_the_labs_own_names():
    rules = {r.id for r in load_rules()}
    assert len({i.id for i in RECORD}) == len(RECORD)
    for i in RECORD:
        assert i.cause in CAUSES and i.where in PLACES and set(i.alarms) <= rules, i.id
        assert i.saw and i.notes and i.fix and i.fix not in i.text


def test_the_questions_ask_about_problems_in_the_record_and_none_is_used_twice():
    asked = yaml.safe_load(QUESTIONS.read_text())
    known = {problem(i.cause, i.where) for i in RECORD} | {"none"}
    assert set(asked["practice"]) == set(asked["score"]) == known
    practice, score = ({t for texts in asked[part].values() for t in texts} for part in ("practice", "score"))
    assert not practice & score


def test_its_simulated_plants_are_used_for_nothing_else():
    blocks = [cases.LIBRARY, cases.TRIGGER, cases.PATTERNS, cases.TRYOUT, cases.SCORE, cases.ASK_TRYOUT, cases.ASK_SCORE]
    mine = {c.seed for first in (cases.SEEN_PRACTICE, cases.SEEN_SCORE) for c in cases.fault_cases(first, 20, 0)}
    assert len(mine) == 2 * 8 * 20
    assert not any(first <= seed < first + 60_000 for first in (cases.ASK_TRYOUT, cases.ASK_SCORE) for seed in mine)
    assert all(first not in mine for first in blocks)


def test_two_rankings_become_one():
    meaning, words = {"a": 0.9, "b": 0.8, "c": 0.1}, {"a": 0.0, "b": 5.0, "c": 0.0}
    assert together(meaning, words) == ["b", "a", "c"]
    assert together(meaning, dict.fromkeys("abc", 0.0)) == ["a", "b", "c"]  # no shared word earns nothing


def test_shared_alarms_go_first_and_the_twin_unit_counts():
    search = IncidentSearch(None)
    ranking = [i.id for i in RECORD]
    first = search.alarms_first(ranking, [on("CRAH-1.FILTER_DIRTY")])[:2]
    assert {search.record[id].cause for id in first} == {"filter_clog"} and "INC-007" in first  # INC-007 was on CRAH-2
    assert search.alarms_first(ranking, []) == ranking


def test_the_present_in_words():
    alarm = {"description": "Zone A cold aisle too warm"}
    alert = {"readings": [{"point": "CRAH-1.SAT", "difference": 4.0}, {"point": "HALL.A_HAT", "difference": -2.0}]}
    text = situation([alarm, alarm], [alert])
    assert text.count("too warm") == 1 and "CRAH-1 Supply air temperature higher than usual" in text and "Zone A hot aisle temperature lower" in text
    assert situation([], []) == ""


def test_an_incident_is_mirrored_as_a_whole():
    """Seen live: a stopped CRAH-1 fan, which also upset CRAH-2's supply air. The
    jammed valve had all its alarms on CRAH-1's side, so only two of them match."""
    rules = ["HALL.A_CAT_HIHI", "CRAH-2.SAT_OFF_SETPOINT", "CRAH-1.FAN_FAIL", "HALL.A_CAT_HI", "CRAH-1.FAN_MISMATCH", "CTRL.FAILOVER"]
    search = IncidentSearch(None)
    valve, fan = search.record["INC-006"], search.record["INC-001"]
    for now in (set(rules), {mirrored(r) for r in rules}):
        assert len(fan.same_alarms(now)) == 3 and len(valve.same_alarms(now)) == 2
        assert search.alarms_first(["INC-006", "INC-001"], [on(r) for r in now])[0] == "INC-001"  # however the text ranks them


def test_alarms_that_are_still_on_break_a_tie():
    search = IncidentSearch(None)
    alarms = [on("CRAH-1.FILTER_DIRTY"), {"rule": "CRAH-1.FAN_MISMATCH", "cleared_at": 5.0}]
    assert search.alarms_first(["INC-002", "INC-007"], alarms) == ["INC-007", "INC-002"]


def test_alarms_from_an_earlier_trouble_are_left_out():
    now = 10_000.0
    old = {"rule": "CTRL.LOST", "raised_at": 100.0, "cleared_at": 200.0}
    fan = {"rule": "CRAH-1.FAN_FAIL", "raised_at": 9_000.0, "cleared_at": None}
    during = {"rule": "CRAH-2.SAT_OFF_SETPOINT", "raised_at": 9_100.0, "cleared_at": 9_200.0}
    flapping = {"rule": "CRAH-1.LOST", "raised_at": 9_900.0, "cleared_at": 9_950.0}
    assert current([old, fan, during], now) == [fan, during]
    assert current([old, flapping], now) == [flapping]
    assert current([old], now) == []


def test_the_unit_number_does_not_matter():
    assert plain("crah2 fan") == plain("CRAH-1 fan") == "CRAH air handler fan"


@pytest.mark.skipif(not FOLDER.exists(), reason="the text model comes with the Docker image")
def test_like_meanings_lie_close_together():
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"
    model = TextModel()
    a, b, c = (model.vector(t) for t in ("The fan has stopped", "No air is moving, the blower quit", "The invoice was paid late"))
    assert a.shape == (SIZE,) and a @ a == pytest.approx(1, abs=1e-5) and a @ b > a @ c + 0.2


def test_the_troubleshooter_says_the_incidents_are_made_up():
    ledger = Ledger()
    tools = Tools(Site(), ledger)
    assert [s["name"] for s in tools.specs] == [s["name"] for s in SPECS] + ["past_incidents"]
    text = asyncio.run(tools.run("past_incidents", {"description": "The fan stopped"}))
    assert text.startswith("[R1] Past incident INC-001 (made up for this lab)") and text.count("made up") == 2
    text = asyncio.run(Tools(Site(seen_before=False), Ledger()).run("past_incidents", {"description": "Water on the floor"}))
    assert text.startswith("Nothing in the record is much like that")
    with pytest.raises(BadRequest):
        asyncio.run(tools.run("past_incidents", {"description": "x" * 501}))


def test_a_cause_can_not_rest_on_past_incidents_alone():
    ledger = Ledger()
    ledger.add("Past incident INC-001", past=True)
    ledger.add("CRAH-1.SF_FBK: 0%", 0.0)
    def answer(why):
        cited = [{"reading": id, "value": None, "says": ""} for id in ("R1", "R2") if id in why]
        return {"answer": "", "causes": [{"cause": "fan_fail", "where": "CRAH-1", "why": why}], "evidence": cited}
    assert "past incidents alone" in ledger.problems(answer("As before [R1]."))[0]
    assert ledger.problems(answer("Stopped [R2], as before [R1].")) == []


def test_the_scored_recordings_have_no_past_incidents():
    from services.troubleshooter.replay import Replay

    assert Tools(Replay(None), Ledger()).specs is SPECS
