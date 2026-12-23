import pytest

from services.simulator.physics import BTU_PER_KWH, Crah, Plant


def run(plant: Plant, hours: float) -> Plant:
    for _ in range(int(hours * 3600)):
        plant.step(1.0)
    return plant


def make(load_a=120.0, load_b=120.0, fan=60.0, valve=60.0, outdoor=80.0, **more) -> Plant:
    """A plant with every input held still."""
    return Plant(
        it_kw_a=load_a, it_kw_b=load_b, outdoor_hold_f=outdoor,
        crah1=Crah(fan_cmd=fan, valve_cmd=valve), crah2=Crah(fan_cmd=fan, valve_cmd=valve), **more,
    )


def settle(hours=6, **settings) -> Plant:
    return run(make(**settings), hours)


CASES = [
    dict(),
    dict(load_a=200, load_b=200, fan=100, valve=80, pump_cmd=100, outdoor=95),
    dict(load_a=60, load_b=60, fan=40, valve=40),
    dict(load_a=180, load_b=60, fan=80, valve=70),
    dict(pump_cmd=50, outdoor=40),
]


@pytest.mark.parametrize("case", CASES)
def test_heat_in_matches_heat_out(case):
    p = settle(**case)
    fans = p.crah1.fan_kw + p.crah2.fan_kw
    it = p.a.it_kw + p.b.it_kw
    # Air side: what the coils take out is what the servers and fans put in
    coils = sum(500 * c.water_gpm * (c.water_return_f - p.chws_f) for c in (p.crah1, p.crah2))
    assert coils / BTU_PER_KWH == pytest.approx(it + fans, rel=0.02)
    # Whole plant: what the chiller moves outdoors is all of that plus the pump
    water = 500 * p.flow_gpm * (p.chwr_f - p.chws_f)
    assert water / BTU_PER_KWH == pytest.approx(it + fans + p.pump_kw, rel=0.02)
    assert p.chiller_heat_kw == pytest.approx(it + fans + p.pump_kw, rel=0.02)


def test_more_fan_speed_gives_more_airflow_and_power():
    slow, fast = settle(0.1, fan=50), settle(0.1, fan=100)
    assert fast.crah1.airflow_cfm == pytest.approx(2 * slow.crah1.airflow_cfm)
    assert fast.crah1.fan_kw == pytest.approx(8 * slow.crah1.fan_kw)  # speed cubed


def test_more_pump_speed_gives_more_flow_and_power():
    slow, fast = settle(0.1, pump_cmd=50), settle(0.1, pump_cmd=100)
    assert fast.flow_gpm == pytest.approx(2 * slow.flow_gpm)
    assert fast.pump_kw == pytest.approx(8 * slow.pump_kw)


def test_design_day_matches_the_design_figures():
    """Full load: about 280 GPM, about 10 F water rise, within one chiller."""
    p = settle(load_a=200, load_b=200, fan=100, valve=93, pump_cmd=100, outdoor=95)
    assert 260 < p.flow_gpm < 300
    assert 63 < p.chwr_f < 67
    assert p.chws_f == pytest.approx(55, abs=0.3)
    assert p.sensors()["CH-1.LOAD"] < 90
    assert max(p.a.cold_f, p.b.cold_f) < 80.6


def lose_crah_2(load_per_zone: float) -> Plant:
    p = settle(load_a=load_per_zone, load_b=load_per_zone, fan=100, valve=100, pump_cmd=100)
    p.crah2.enabled = False
    p.crah2.valve_cmd = 0
    return run(p, 3)


def test_one_crah_carries_half_load_but_not_full_load():
    half, full = lose_crah_2(100), lose_crah_2(200)
    assert max(half.a.cold_f, half.b.cold_f) < 80.6  # the warning limit
    assert full.b.cold_f > 89.6  # past the critical limit


def test_each_crah_mostly_serves_its_own_zone_but_affects_the_other():
    before = settle(load_a=150, load_b=150)
    p = settle(load_a=150, load_b=150)
    p.crah1.fan_cmd = 40
    run(p, 1)
    rise_a, rise_b = p.a.cold_f - before.a.cold_f, p.b.cold_f - before.b.cold_f
    assert rise_a > rise_b > 0.5


def test_opening_a_valve_cools_that_crah_and_takes_water_from_the_other():
    p = settle()
    supply, other_gpm = p.crah1.supply_f, p.crah2.water_gpm
    p.crah1.valve_cmd = 100
    run(p, 1)
    assert p.crah1.supply_f < supply - 1
    assert p.crah2.water_gpm < other_gpm


def test_chiller_works_harder_on_a_hot_day():
    cool, hot = settle(outdoor=60), settle(outdoor=100)
    assert cool.chiller_heat_kw == pytest.approx(hot.chiller_heat_kw, rel=0.02)
    assert hot.chiller_kw > 1.3 * cool.chiller_kw


def test_no_water_flow_stops_the_chiller_and_the_cooling():
    p = settle()
    p.pump_cmd = 0
    before = p.a.cold_f
    run(p, 0.5)
    assert p.flow_gpm == 0 and not p.chiller_running and p.chiller_kw == 0
    assert p.a.cold_f > before + 5


def test_zones_change_gradually():
    p = settle()
    before = p.a.cold_f
    p.it_kw_a = 200
    p.step(1.0)
    assert abs(p.a.cold_f - before) < 0.5


def test_same_seed_gives_the_same_day():
    def day(seed):
        w = Plant(seed=seed).world
        return [(w.it_load_kw("A", t), w.it_load_kw("B", t), w.outdoor_f(t)) for t in range(0, 86400, 600)]

    assert day(1) == day(1) != day(2)
    for load_a, load_b, outdoor in day(1) + day(2):
        assert 60 < load_b < 200 and 60 < load_a < 200 and 60 < outdoor < 95
