"""The control logic, driving the simulated plant with no networking between."""

import random
import time

import pytest

from services.common.points import load
from services.common.sample import BAD, GOOD, STALE, Sample
from services.controller.logic import PlantControl
from services.simulator.physics import Plant

NOISE = {p.id: p.noise for d in load()[0].values() for p in d.points}
COMMANDS = {p.id: p.default for d in load()[0].values() for p in d.points if p.is_output}


class Rig:
    """A plant and its controller, scanning once a second. At 60x, a minute of
    the plant's time goes by between scans."""

    def __init__(self, speed=1, noise=True, **plant):
        random.seed(1)
        self.plant = Plant(**{"outdoor_hold_f": 80} | plant)
        self.control, self.speed, self.noise = PlantControl(), speed, noise
        self.lost: dict[str, str] = {}  # id prefix -> quality
        self.operator: dict[str, float | bool] = {}
        self.commands = {id: v == "active" if isinstance(v, str) else v for id, v in COMMANDS.items()}
        self.plant.step(1.0)

    def read(self, id: str) -> Sample:
        for prefix, quality in self.lost.items():
            if id.startswith(prefix):
                return Sample(None if quality == BAD else 40.0, quality, time.time())
        if id in self.commands:
            return Sample(self.commands[id], GOOD, time.time())
        value = self.truth[id]
        if self.noise and not isinstance(value, bool):
            value += random.gauss(0, NOISE[id])
        return Sample(value, GOOD, time.time())

    def scan(self):
        self.truth = self.plant.sensors()
        self.result = self.control.scan(self.read, self.operator, 1.0)
        outputs = {id: o.value for id, o in self.result.outputs.items()}
        safety = {id: o.value for id, o in self.result.outputs.items() if o.safety}
        self.commands |= outputs | self.operator | safety  # the priority array
        self.plant.drive(self.commands)
        for _ in range(self.speed):
            self.plant.step(1.0)

    def run(self, minutes: float) -> list[dict]:
        """Returns a record of every scan."""
        log = []
        for _ in range(int(minutes * 60 / self.speed)):
            self.scan()
            log.append(self.plant.sensors() | self.commands | self.result.status)
        return log

    @property
    def aisles(self):
        return self.plant.a.cold_f, self.plant.b.cold_f


def column(log, id):
    return [row[id] for row in log]


def spread(log, id):
    return max(column(log, id)) - min(column(log, id))


@pytest.mark.parametrize("load_a,load_b", [(110, 110), (150, 120), (170, 170), (200, 200), (180, 150)])
def test_loops_hold_their_setpoints_without_hunting(load_a, load_b):
    late = Rig(it_kw_a=load_a, it_kw_b=load_b).run(6 * 60)[-3600:]
    for id in ("HALL.A_CAT", "HALL.B_CAT"):
        assert all(abs(t - 72) < 1 for t in column(late, id))
    for id in ("CRAH-1.SAT", "CRAH-2.SAT"):
        assert all(abs(t - 65) < 1 for t in column(late, id))
    for id in ("CRAH-1.SF_CMD", "CRAH-2.SF_CMD", "CRAH-1.CHWV_CMD", "CRAH-2.CHWV_CMD", "CHWP-1.SPD_CMD"):
        assert spread(late, id) < 6, id
    assert all(column(late, "CH-1.EN"))


@pytest.mark.parametrize("speed", [1, 10, 60])
def test_a_whole_day_stays_in_limits_at_every_speed(speed):
    log = Rig(speed, outdoor_hold_f=None).run(24 * 60)[3600 // speed:]
    assert max(column(log, "HALL.A_CAT") + column(log, "HALL.B_CAT")) < 80.6
    assert all(column(log, "CH-1.EN"))
    assert min(column(log, "CHWP-1.FLOW")) > 45


def test_pump_slows_down_at_light_load_and_saves_power():
    light, heavy = Rig(it_kw_a=80, it_kw_b=80), Rig(it_kw_a=200, it_kw_b=200)
    light.run(120), heavy.run(120)
    assert light.plant.pump_kw < 0.5 * heavy.plant.pump_kw


# --- Failover


@pytest.mark.parametrize("load", [80, 100])
def test_other_crah_takes_over_and_holds_the_hall_at_half_load(load):
    rig = Rig(it_kw_a=load, it_kw_b=load)
    rig.run(120)
    before = rig.commands["CRAH-1.SF_CMD"]
    rig.commands["CRAH-2.EN"] = False
    log = rig.run(60)
    assert log[20]["CTRL.FAILOVER"] and log[20]["CRAH-1.SF_CMD"] > before + 15  # within 20 s
    assert log[20]["CRAH-2.CHWV_CMD"] == 0
    assert max(column(log, "HALL.A_CAT") + column(log, "HALL.B_CAT")) < 80.6
    # And back again
    rig.commands["CRAH-2.EN"] = True
    log = rig.run(60)
    assert not log[-1]["CTRL.FAILOVER"]
    assert all(abs(t - 72) < 3 for t in rig.aisles)
    assert max(column(log, "HALL.A_CAT") + column(log, "HALL.B_CAT")) < 80.6


def test_one_crah_cannot_hold_full_load_even_with_failover():
    rig = Rig(it_kw_a=200, it_kw_b=200)
    rig.run(120)
    rig.commands["CRAH-2.EN"] = False
    rig.run(60)
    assert rig.commands["CRAH-1.SF_CMD"] == 100 and rig.plant.b.cold_f > 89.6


def test_a_crah_that_stops_answering_counts_as_failed():
    rig = Rig(it_kw_a=100, it_kw_b=100)
    rig.run(60)
    rig.lost["CRAH-2."] = STALE
    log = rig.run(1)
    assert not log[5]["CTRL.FAILOVER"] and log[-1]["CTRL.FAILOVER"]
    assert rig.result.outputs["CHWP-1.SPD_CMD"].value == 100  # its valve position is unknown


# --- Interlocks


def test_stopped_fan_shuts_its_valve_at_safety_priority():
    rig = Rig()
    rig.run(30)
    rig.operator["CRAH-1.CHWV_CMD"] = 90.0  # not even an operator gets past it
    rig.commands["CRAH-1.EN"] = False
    rig.run(3)
    assert rig.result.outputs["CRAH-1.CHWV_CMD"].safety and rig.plant.crah1.valve_pct == 0


def test_no_water_flow_stops_the_chiller_and_it_waits_before_restarting():
    rig = Rig()
    rig.run(30)
    rig.operator["CHWP-1.SPD_CMD"] = 0.0
    log = rig.run(2)
    assert log[-1]["CH-1.EN"] is False and rig.result.outputs["CH-1.EN"].safety
    del rig.operator["CHWP-1.SPD_CMD"]
    log = rig.run(6)
    off = column(log, "CH-1.EN").index(True)
    assert 60 < off < 180  # 180 s off in all, part of it already served
    assert all(column(log, "CH-1.EN")[off:])


def test_chiller_does_not_cycle_when_flow_flickers():
    rig = Rig()
    rig.run(30)
    on = []
    for second in range(1800):
        rig.operator = {"CHWP-1.SPD_CMD": 0.0} if second % 90 < 40 else {}
        rig.scan()
        on.append(rig.commands["CH-1.EN"])
    stops = [i for i in range(1, 1800) if on[i - 1] and not on[i]]
    starts = [i for i in range(1, 1800) if on[i] and not on[i - 1]]
    assert stops and starts
    assert all(start - stop >= 180 for stop, start in zip(stops, starts))


# --- Lost data


@pytest.mark.parametrize("quality", [STALE, BAD])
@pytest.mark.parametrize("lost,output", [
    ("HALL.A_CAT", "CRAH-1.SF_CMD"), ("CRAH-1.SAT", "CRAH-1.CHWV_CMD"), ("CRAH-1.CHWV_FBK", "CHWP-1.SPD_CMD"),
])
def test_lost_sensor_goes_to_full_cooling_and_never_uses_the_old_number(quality, lost, output):
    rig = Rig()
    rig.run(30)
    rig.lost[lost] = quality
    rig.scan()
    forced = {id: o.value for id, o in rig.result.outputs.items() if o.safety}
    assert forced == {output: 100}  # that output only: the other loops still have their sensors
    assert rig.result.status["CTRL.SAFE"]
    before = rig.control.crahs[0].fan.integral, rig.control.crahs[0].valve.integral, rig.control.pump.integral
    rig.lost.clear()
    rig.scan()
    after = rig.control.crahs[0].fan.integral, rig.control.crahs[0].valve.integral, rig.control.pump.integral
    assert not rig.result.status["CTRL.SAFE"]
    assert all(abs(a - b) < 1 for a, b in zip(before, after))  # carries on where it left off


def test_lost_flow_reading_does_not_stop_a_healthy_chiller():
    rig = Rig()
    rig.run(30)
    rig.lost["CHWP-1."] = STALE
    log = rig.run(5)
    assert all(column(log, "CH-1.EN")) and log[-1]["CTRL.SAFE"]


# --- Windup and overrides


def test_no_windup_at_a_limit():
    rig = Rig(noise=False, it_kw_a=200, it_kw_b=200)
    rig.commands["CRAH-2.EN"] = False
    rig.run(180)  # far too hot, fan flat out for hours
    assert rig.control.crahs[0].fan.integral <= 100


def test_releasing_an_override_does_not_make_the_output_jump():
    rig = Rig()
    rig.run(60)
    rig.operator["CRAH-1.SF_CMD"] = 70.0
    rig.run(30)
    rig.operator.clear()
    rig.scan()
    assert abs(rig.commands["CRAH-1.SF_CMD"] - 70) < 3
    rig.run(120)
    assert abs(rig.aisles[0] - 72) < 1


def test_logic_view_numbers_add_up_to_the_output():
    rig = Rig()
    rig.run(30)
    explained = rig.result.explained
    assert set(explained) == set(rig.result.outputs)
    for id, e in explained.items():
        assert e["value"] == rig.commands[id]
        if e["loop"] and e["mode"] == "loop":
            total = e["loop"]["p"] + e["loop"]["i"]
            assert e["value"] == pytest.approx(max(e["loop"]["low"], min(e["loop"]["high"], total)))
    rig.commands["CRAH-2.EN"] = False
    rig.run(3)
    e = rig.result.explained
    assert e["CRAH-1.SF_CMD"]["loop"]["inputs"] == ["HALL.A_CAT", "HALL.B_CAT"]
    assert e["CRAH-2.CHWV_CMD"]["mode"] == "safety" and "fan" in e["CRAH-2.CHWV_CMD"]["why"]


def test_samples_go_stale_but_bad_stays_bad():
    assert Sample(1, GOOD, 100).aged(now=104).quality == GOOD
    assert Sample(1, GOOD, 100).aged(now=106).quality == STALE
    assert Sample(1, BAD, 100).aged(now=106).quality == BAD
