"""The optimizer's limits, its way back to normal control, and that it saves energy."""

import math
import random
import re
from pathlib import Path

import pytest

from services.common.sample import BAD, GOOD, STALE, Sample
from services.controller import optimizer
from services.controller.logic import CHILLED_WATER_F, COLD_AISLE_F, PUMP_MIN, VALVE_TARGET
from services.site.alarms import AlarmEngine, load_rules
from tests.test_control import NOISE, Rig, column

POWER = ["METERS.CH1_KW", "METERS.CRAH1_KW", "METERS.CRAH2_KW", "METERS.PUMP_KW", "METERS.IT_A_KW", "METERS.IT_B_KW"]


def optimizing(minutes=90, **plant) -> Rig:
    rig = Rig(**plant)
    rig.control.optimizer.enabled = True
    rig.run(minutes)
    return rig


def is_normal(rig: Rig) -> bool:
    s = rig.control.settings
    return (s.chilled_water_f, s.cold_aisle_f, s.valve_target, s.pump_min) == (
        CHILLED_WATER_F, COLD_AISLE_F, VALVE_TARGET, PUMP_MIN)


def test_it_is_off_unless_switched_on():
    rig = Rig()
    log = rig.run(60)
    assert is_normal(rig) and not any(column(log, "CTRL.OPT_ACTIVE"))


@pytest.mark.parametrize("load", [80, 130, 170, 200])
def test_it_uses_less_electricity_in_total_and_stays_steady(load):
    """Including what the chips use. The last hour of four, against normal control."""
    def last_hour(on):
        rig = Rig(it_kw_a=load, it_kw_b=load)
        rig.control.optimizer.enabled = on
        return rig.run(240)[-3600:]

    normal, new = last_hour(False), last_hour(True)
    assert all(column(new, "CTRL.OPT_ACTIVE"))
    assert sum(sum(column(new, id)) for id in POWER) < sum(sum(column(normal, id)) for id in POWER)
    for id in ("CRAH-1.SAT", "CRAH-2.SAT"):
        assert all(abs(t - 65) < 1.5 for t in column(new, id))


@pytest.mark.parametrize("seed", [1, 2])
def test_a_whole_day_moves_slowly_and_raises_no_alarm(seed):
    rig, engine = Rig(outdoor_hold_f=None, seed=seed), AlarmEngine(load_rules())
    rig.control.optimizer.enabled = True
    rig.run(30)
    before, raised = rig.control.settings, set()
    for second in range(24 * 3600):
        rig.scan()
        now = rig.control.settings
        for name, value in vars(now).items():
            assert abs(value - getattr(before, name)) <= getattr(optimizer.RATE, name) / 60 + 1e-9
        before = now
        assert rig.control.optimizer.active
        assert max(rig.aisles) < optimizer.AISLE_MAX_F
        if second % 5 == 0:
            noisy = {id: v + random.gauss(0, NOISE[id]) if NOISE.get(id) else v for id, v in rig.truth.items()}
            samples = {id: Sample(v, GOOD, second) for id, v in (noisy | rig.commands | rig.result.status).items()}
            engine.scan(samples | {"SITE.RECORDING": Sample(True, GOOD, second)}, second)
            raised |= {a["rule"] for a in engine.message()["alarms"]}
    assert not raised


# --- Back to normal control


@pytest.mark.parametrize("quality", [STALE, BAD])
@pytest.mark.parametrize("lost", ["HALL.B_CAT", "CRAH-2.", "CH-1.", "CHWP-1.FLOW", "METERS.", "METERS.IT_A_KW"])
def test_lost_data_returns_to_normal_at_once_and_waits_before_coming_back(quality, lost):
    rig = optimizing(60)
    assert rig.control.optimizer.active and not is_normal(rig)
    rig.lost[lost] = quality
    rig.scan()
    assert is_normal(rig) and "lost" in rig.control.optimizer.why
    rig.lost.clear()
    rig.run(5)
    assert is_normal(rig)
    rig.run(10)
    assert rig.control.optimizer.active


def test_every_reading_it_uses_is_watched():
    rig = optimizing(60)
    asked = set()

    def read(id):
        asked.add(id)
        return rig.read(id)

    rig.control.optimizer.scan(read, False, 1.0)
    source = Path(optimizer.__file__).read_text()
    assert set(rig.control.optimizer.average) <= asked
    assert "simulator" not in "".join(re.findall(r"^(?:from|import) .*", source, re.M))  # it may not peek


@pytest.mark.parametrize("id,value,reason", [
    ("HALL.A_CAT", 79.0, "too warm"), ("HALL.B_CAT", 65.0, "too cold"), ("CRAH-1.SAT", 69.0, "supply air"),
    ("CHWP-1.FLOW", 46.0, "water flow"), ("CH-1.LOAD", 95.0, "chiller"),
])
def test_near_a_limit_it_returns_to_normal(id, value, reason):
    rig = optimizing(60)
    o = rig.control.optimizer
    normal_read = rig.read
    rig.read = lambda x: Sample(value, GOOD, 0) if x == id else normal_read(x)
    rig.run(0.25)
    assert not o.active and is_normal(rig) and reason in o.why


def test_an_operator_override_or_the_switch_returns_to_normal():
    rig = optimizing(60)
    rig.operator["CH-1.CHWS_SP"] = 50.0
    rig.scan()
    assert is_normal(rig) and "operator" in rig.control.optimizer.why
    rig = optimizing(60)
    rig.control.optimizer.enabled = False
    rig.scan()
    assert is_normal(rig)


@pytest.mark.parametrize("load", [80, 100])
def test_losing_a_crah_while_optimizing_still_holds_the_hall(load):
    """It starts with warmer water than normal control would, so check there
    is enough in reserve."""
    rig = optimizing(180, it_kw_a=load, it_kw_b=load)
    assert rig.control.optimizer.active
    rig.commands["CRAH-2.EN"] = False
    log = rig.run(60)
    assert is_normal(rig)
    peak = max(column(log, "HALL.A_CAT") + column(log, "HALL.B_CAT"))
    print("peak", load, peak)
    assert peak < 80.6


def test_a_load_step_to_full_does_not_trip_the_hall():
    rig = optimizing(180, it_kw_a=100, it_kw_b=100)
    rig.plant.it_kw_a = rig.plant.it_kw_b = 200
    log = rig.run(60)
    assert max(column(log, "HALL.A_CAT") + column(log, "HALL.B_CAT")) < 80.6
    assert min(column(log, "CHWP-1.FLOW")) > 45 and all(column(log, "CH-1.EN"))


def test_an_impossible_choice_is_refused():
    rig = optimizing(60)
    model = optimizer.Model(rig.control.optimizer.average, 65.0, optimizer.Catalog())
    assert model.cost_kw(64.95, 72.0) is None  # water as warm as the air it must cool
    assert model.cost_kw(58.0, 72.0) is not None
    assert math.isinf(optimizer.water_needed_gpm(1e5, 4e4, 90, 65, 65))
