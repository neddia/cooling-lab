"""Each fault must do what it says, heat must still balance, and clearing must undo it."""

import asyncio
import socket

import pytest

from services.common.points import load
from services.common.sample import GOOD, STALE
from services.controller.modbus_io import ModbusIO
from services.devices.meters import build_server
from services.devices.sensing import measure
from services.simulator.faults import KINDS
from services.simulator.physics import BTU_PER_KWH, Plant
from tests.test_physics import make, run

EVERY = [(kind, target) for kind, k in KINDS.items() for target in k.targets]


def pair(kind: str, target: str, hours=2.0, severity=1.0, **more) -> tuple[Plant, Plant]:
    """The same plant, healthy and broken."""
    healthy, broken = make(**more), make(**more)
    run(healthy, 1), run(broken, 1)
    broken.start_fault(kind, target, severity)
    return run(healthy, hours), run(broken, hours)


@pytest.mark.parametrize("kind,target", EVERY)
def test_heat_still_balances_and_clearing_undoes_it(kind, target):
    healthy, p = pair(kind, target, hours=6, severity=0.5)
    fans = p.crah1.fan_kw + p.crah2.fan_kw
    water = 500 * p.flow_gpm * (p.chwr_f - p.chws_f)
    assert water / BTU_PER_KWH == pytest.approx(p.a.it_kw + p.b.it_kw + fans + p.pump_kw, rel=0.02)
    p.faults.clear(kind, target)
    run(p, 6), run(healthy, 6)
    assert p.sensors() == pytest.approx(healthy.sensors(), abs=0.05)
    assert p.faults.device(target.split(".")[0], p.clock_s) == {"offline": False, "frozen": {}}


def test_fan_failure_stops_the_fan():
    _, p = pair("fan_fail", "CRAH-1")
    s = p.sensors()
    assert s["CRAH-1.SF_FBK"] == 0 and s["CRAH-1.SF_STS"] is False and s["CRAH-2.SF_STS"] is True


def test_stuck_valve_still_reports_its_command():
    _, p = pair("valve_stuck", "CRAH-1", severity=0.5)
    assert p.crah1.valve_pct == pytest.approx(30)
    assert p.sensors()["CRAH-1.CHWV_FBK"] == pytest.approx(60)
    p.drive({"CRAH-1.CHWV_CMD": 90.0})
    run(p, 0.1)
    assert p.crah1.valve_pct == pytest.approx(30)
    assert p.sensors()["CRAH-1.CHWV_FBK"] == pytest.approx(90)


def test_clogged_filter_moves_less_air_at_a_higher_pressure_drop():
    healthy, p = pair("filter_clog", "CRAH-2")
    assert p.crah2.airflow_cfm < 0.7 * healthy.crah2.airflow_cfm
    assert p.crah2.filter_dp() > 3 * healthy.crah2.filter_dp()
    assert p.crah2.fan_pct == healthy.crah2.fan_pct


def test_drifting_sensor_is_wrong_but_the_air_is_not():
    healthy, p = pair("sensor_drift", "CRAH-1")
    assert p.crah1.supply_f == pytest.approx(healthy.crah1.supply_f)
    assert p.sensors()["CRAH-1.SAT"] == pytest.approx(healthy.sensors()["CRAH-1.SAT"] - 8)


def test_frozen_sensor_repeats_one_number():
    _, p = pair("sensor_frozen", "HALL.A_CAT", severity=0.4)
    point = next(x for x in load()[0]["HALL"].points if x.id == "HALL.A_CAT")
    frozen = p.faults.device("HALL", p.clock_s)["frozen"]
    assert len({measure(point, feels, frozen) for feels in (60.0, 75.0, 90.0)}) == 1


def test_leak_warms_its_own_cold_aisle():
    healthy, p = pair("hot_air_leak", "HALL.B")
    assert p.b.cold_f > healthy.b.cold_f + 2


def test_worn_pump_moves_less_water_at_the_same_speed():
    healthy, p = pair("pump_wear", "CHWP-1")
    assert p.pump_pct == healthy.pump_pct
    assert p.flow_gpm == pytest.approx(0.4 * healthy.flow_gpm)


def test_slow_faults_grow_and_others_are_immediate():
    p = make()
    p.start_fault("filter_clog", "CRAH-1", 0.8, over_min=60)
    p.start_fault("hot_air_leak", "HALL.A", 0.8, over_min=60)
    run(p, 0.5)
    assert p.faults.amount("filter_clog", "CRAH-1", p.clock_s) == pytest.approx(0.4, abs=0.01)
    assert p.faults.amount("hot_air_leak", "HALL.A", p.clock_s) == 0.8
    run(p, 2)
    assert p.faults.amount("filter_clog", "CRAH-1", p.clock_s) == 0.8


def test_flaky_device_comes_and_goes():
    p = make()
    p.start_fault("device_offline", "HALL", 0.25)
    gone = []
    for _ in range(120):
        gone.append(p.faults.device("HALL", p.clock_s)["offline"])
        p.step(1.0)
    assert sum(gone) == 30 and gone[0] and not gone[59]


def test_offline_meter_gateway_gives_no_answer_at_all():
    async def go():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        device, state = load()[0]["METERS"], {"offline": False}
        server = build_server(device.points, {p.id: 1.0 for p in device.points}, port, lambda: state["offline"])
        await server.serve_forever(background=True)
        io = ModbusIO(device, "127.0.0.1", port)
        poll = asyncio.create_task(io.poll_forever())
        try:
            await asyncio.sleep(1)
            assert io.read("METERS.PUMP_KW").quality == GOOD
            state["offline"] = True
            await asyncio.sleep(7.5)
            assert io.read("METERS.PUMP_KW").quality == STALE
            state["offline"] = False
            await asyncio.sleep(4)
            assert io.read("METERS.PUMP_KW").quality == GOOD
        finally:
            poll.cancel()
            await server.shutdown()
            io.client.close()

    asyncio.run(go())
