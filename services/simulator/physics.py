"""The physics of the whole plant. No networking in this file.

    outdoors <- chiller <- water loop <- CRAH coils <- air <- two zones of servers

Air heat:    BTU/hr = 1.08 x CFM x temperature change in F
Water heat:  BTU/hr = 500  x GPM x temperature change in F
"""

import math
from dataclasses import dataclass, field

from services.simulator.faults import (
    DRIFT_F, FREEZE_OFFSET_F, KINDS, LEAK_SHARE, PUMP_LOSS, Fault, Faults,
)
from services.simulator.world import World

BTU_PER_KWH = 3412.0

# --- Air side
FAN_MAX_CFM = 35_000.0
FAN_MAX_KW = 15.0
COIL_UA = 47_000.0  # BTU/hr per F: how easily heat passes from air to water. Sized for the
# design day: full load at about 280 GPM, with the water coming back about 10 F warmer.
SERVER_CFM_PER_KW = 158.0  # servers pull this much air, which warms it by 20 F
CHIP_EXTRA_PER_F = 0.0025  # chips use more electricity when they run hotter. Measured in two
# data centers: 0.35 to 0.5% per C, between 23 and 30 C (arxiv.org/abs/2509.26163).
CHIP_REFERENCE_F = 72.0  # the IT load pattern is what the servers use at this cold aisle temperature
LEAK_FRACTION = 0.03  # share of server air that always leaks hot-to-cold
OWN_ZONE_SHARE = 0.70  # of a CRAH's air. The rest crosses over to the other zone.

# A clean filter is a fifth of what the fan pushes against. Dust adds to it.
FILTER_SHARE = 0.20
FILTER_CLOGGED = 7.0  # extra resistance when fully clogged, in clean filters

# --- Water side
# Pump: with pressure falling as flow rises, flow works out as
#   speed / sqrt(PIPE_RESISTANCE + 1 / opening^2)
# where "opening" adds up every path the water can take. These numbers give
# 205 GPM with one valve wide open and 330 GPM with both.
VALVE_OPENING = 226.0
PIPE_RESISTANCE = 4.3e-6
BYPASS_OPENING = 70.0  # opens only as the valves shut, to keep water moving
PUMP_MAX_KW = 5.5
WATER_VALVE_RANGE = 30.0

# --- Chiller
CHILLER_KW = 527.5  # 150 tons, at 95 F outdoors
CHILLER_COP = 3.1  # heat moved per unit of electricity, at 95 F outdoors, 55 F water
CHILLER_FIXED_KW = 4.0  # controls and oil heater, whenever it runs
CHILLER_MIN_GPM = 40.0  # its own flow switch stops it below this
CHILLER_LAG_S = 60.0

# --- How much heat it takes to warm each part by 1 F
COLD_AISLE_BTU_PER_F = 1500.0  # air plus nearby metal
HOT_AISLE_BTU_PER_F = 1500.0
COIL_BTU_PER_F = 300.0
WATER_BTU_PER_F = 2500.0  # about 300 gallons, in the supply pipes and again in the return

# --- How fast equipment moves, percent per second
FAN_RAMP = 2.0
PUMP_RAMP = 2.0
VALVE_STROKE = 1.2  # about 85 s from shut to open


def valve_flow_fraction(position_pct: float) -> float:
    """Equal-percentage valve: opens gently at first, then quickly."""
    x = position_pct / 100.0
    return (WATER_VALVE_RANGE**x - 1.0) / (WATER_VALVE_RANGE - 1.0)


def coil_effectiveness(c_air: float, c_water: float) -> float:
    """Share of the best possible heat transfer a counterflow coil manages."""
    c_min, c_max = min(c_air, c_water), max(c_air, c_water)
    ntu, ratio = COIL_UA / c_min, c_min / c_max
    if ratio > 0.999:
        return ntu / (1.0 + ntu)
    e = math.exp(-ntu * (1.0 - ratio))
    return (1.0 - e) / (1.0 - ratio * e)


def chiller_capacity_kw(outdoor_f: float) -> float:
    """It can move less heat on a hot day."""
    return CHILLER_KW * (1.0 - 0.005 * (outdoor_f - 95.0))


def chiller_cop(outdoor_f: float, supply_f: float) -> float:
    """Better when it is cool outside, and when the water can be warmer.
    Below 50 F outdoors there is no further gain."""
    outdoor = 1.0 + 0.015 * (95.0 - max(outdoor_f, 50.0))
    water = 1.0 + 0.015 * (supply_f - 55.0)
    return CHILLER_COP * outdoor * water


def _limit(x: float, low: float, high: float) -> float:
    return max(low, min(high, x))


def _move_toward(current: float, target: float, max_step: float) -> float:
    return current + _limit(target - current, -max_step, max_step)


@dataclass
class Crah:
    # What the device commands
    fan_cmd: float = 50.0
    valve_cmd: float = 50.0
    enabled: bool = True
    # State
    fan_pct: float = 50.0
    valve_pct: float = 50.0
    supply_f: float = 65.0
    valve_shown_pct: float = 50.0  # the position its feedback claims
    # Worked out on every step
    return_f: float = 92.0
    airflow_cfm: float = 0.0
    fan_kw: float = 0.0
    filter_resistance: float = 1.0  # 1 is clean
    water_gpm: float = 0.0
    water_return_f: float = 55.0

    def filter_dp(self) -> float:
        """Pressure drop. A clean filter: 0.5 inH2O at full airflow."""
        return 0.5 * self.filter_resistance * (self.airflow_cfm / FAN_MAX_CFM) ** 2


@dataclass
class Zone:
    it_kw: float = 120.0
    cold_f: float = 72.0
    hot_f: float = 92.0


@dataclass
class Plant:
    seed: int = 1
    clock_s: float = 9 * 3600.0  # simulated seconds since midnight

    # None means "follow the daily pattern". A number holds it there. IT load is
    # at a 72 F cold aisle: warmer chips add a little.
    it_kw_a: float | None = None
    it_kw_b: float | None = None
    outdoor_hold_f: float | None = None

    crah1: Crah = field(default_factory=Crah)
    crah2: Crah = field(default_factory=Crah)
    a: Zone = field(default_factory=Zone)
    b: Zone = field(default_factory=Zone)

    # What the chiller and pump devices command
    pump_cmd: float = 100.0
    chiller_on: bool = True
    chws_sp_f: float = 55.0

    # State of the water side
    pump_pct: float = 100.0
    chws_f: float = 55.0
    chwr_f: float = 63.0
    chiller_heat_kw: float = 260.0

    # Worked out on every step
    outdoor_f: float = 78.0
    flow_gpm: float = 0.0
    pump_kw: float = 0.0
    chiller_running: bool = True
    chiller_kw: float = 0.0

    def __post_init__(self):
        self.world = World(self.seed)
        self.faults = Faults()
        for c in (self.crah1, self.crah2):
            c.valve_shown_pct = c.valve_pct

    def start_fault(self, kind: str, target: str, severity: float, over_min: float = 0.0) -> Fault:
        """Break something. See faults.py for the kinds."""
        if target not in KINDS[kind].targets:
            raise ValueError(f"{kind} can't happen to {target}")
        fault = Fault(kind, target, severity, over_min if KINDS[kind].slow else 0.0, self.clock_s)
        if kind == "valve_stuck":
            crah = self.crah1 if target == "CRAH-1" else self.crah2
            fault.held = crah.valve_pct * (1.0 - severity)
        elif kind == "sensor_frozen":
            fault.held = self.sensors()[target] - FREEZE_OFFSET_F * severity
        self.faults.start(fault)
        return fault

    def _broken(self, kind: str, target: str) -> float:
        return self.faults.amount(kind, target, self.clock_s)

    def step(self, dt: float) -> None:
        """Move the plant forward by dt seconds. Keep dt at 1 or less."""
        self.clock_s += dt
        self._outside()
        self._move_equipment(dt)
        self._share_water()
        coil_heat = [self._coil(c, near, far, dt) for c, near, far in (
            (self.crah1, self.a, self.b), (self.crah2, self.b, self.a))]
        self._air(self.a, self.crah1, self.crah2, self._broken("hot_air_leak", "HALL.A"), dt)
        self._air(self.b, self.crah2, self.crah1, self._broken("hot_air_leak", "HALL.B"), dt)
        self._water_loop(sum(coil_heat), dt)

    def _outside(self) -> None:
        w, t = self.world, self.clock_s
        self.a.it_kw = w.it_load_kw("A", t) if self.it_kw_a is None else self.it_kw_a
        self.b.it_kw = w.it_load_kw("B", t) if self.it_kw_b is None else self.it_kw_b
        for z in (self.a, self.b):
            z.it_kw *= 1.0 + CHIP_EXTRA_PER_F * (z.cold_f - CHIP_REFERENCE_F)
        self.outdoor_f = w.outdoor_f(t) if self.outdoor_hold_f is None else self.outdoor_hold_f

    def _move_equipment(self, dt: float) -> None:
        """Everything moves toward its command at a limited rate. Airflow
        follows speed. Power follows speed cubed."""
        for name, c in (("CRAH-1", self.crah1), ("CRAH-2", self.crah2)):
            fan_target = c.fan_cmd * (1.0 - self._broken("fan_fail", name)) if c.enabled else 0.0
            c.fan_pct = _move_toward(c.fan_pct, fan_target, FAN_RAMP * dt)
            stuck_at = self.faults.held("valve_stuck", name)
            c.valve_pct = _move_toward(c.valve_pct, c.valve_cmd if stuck_at is None else stuck_at, VALVE_STROKE * dt)
            c.valve_shown_pct = (
                c.valve_pct if stuck_at is None
                else _move_toward(c.valve_shown_pct, c.valve_cmd, VALVE_STROKE * dt)
            )  # fmt: skip
            # Pushing against more resistance, the same fan speed moves less air
            c.filter_resistance = 1.0 + FILTER_CLOGGED * self._broken("filter_clog", name)
            against = 1.0 + FILTER_SHARE * (c.filter_resistance - 1.0)
            c.airflow_cfm = FAN_MAX_CFM * c.fan_pct / 100.0 / math.sqrt(against)
            c.fan_kw = FAN_MAX_KW * (c.fan_pct / 100.0) ** 3
        self.pump_pct = _move_toward(self.pump_pct, self.pump_cmd, PUMP_RAMP * dt)
        self.pump_kw = PUMP_MAX_KW * (self.pump_pct / 100.0) ** 3

    def _share_water(self) -> None:
        """Total flow depends on pump speed and how far the valves are open.
        Each path then gets its share. Opening one valve takes a little water
        from the other CRAH, as on a real loop."""
        units = (self.crah1, self.crah2)
        openings = [VALVE_OPENING * valve_flow_fraction(c.valve_pct) for c in units]
        bypass = max(BYPASS_OPENING - sum(openings), 0.0)
        total = sum(openings) + bypass
        worn = 1.0 - PUMP_LOSS * self._broken("pump_wear", "CHWP-1")
        self.flow_gpm = worn * self.pump_pct / 100.0 / math.sqrt(PIPE_RESISTANCE + 1.0 / total**2)
        for c, opening in zip(units, openings):
            c.water_gpm = self.flow_gpm * opening / total

    def _coil(self, c: Crah, near: Zone, far: Zone, dt: float) -> float:
        """Heat moves from the return air into the water. Returns BTU/hr.
        Stopped air or stopped water means no heat moves."""
        c.return_f = OWN_ZONE_SHARE * near.hot_f + (1.0 - OWN_ZONE_SHARE) * far.hot_f
        c_air, c_water = 1.08 * c.airflow_cfm, 500.0 * c.water_gpm
        heat = 0.0
        if c_air > 1.0 and c_water > 1.0:
            best = min(c_air, c_water) * (c.return_f - self.chws_f)
            heat = coil_effectiveness(c_air, c_water) * best
            c.water_return_f = self.chws_f + heat / c_water
        else:
            c.water_return_f = self.chws_f
        gain = c_air * (c.return_f - c.supply_f) + c.fan_kw * BTU_PER_KWH - heat
        c.supply_f += gain / COIL_BTU_PER_F * dt / 3600.0
        return heat

    @staticmethod
    def _air(z: Zone, near: Crah, far: Crah, leak: float, dt: float) -> None:
        """Servers pull the air they need from the cold aisle. If the CRAHs
        send less than that, hot air is drawn back to fill the gap. If they
        send more, the extra spills over into the hot aisle."""
        from_near = OWN_ZONE_SHARE * near.airflow_cfm
        from_far = (1.0 - OWN_ZONE_SHARE) * far.airflow_cfm
        server_cfm = SERVER_CFM_PER_KW * z.it_kw
        delivered = from_near + from_far
        recirc = max(server_cfm - delivered, 0.0) + (LEAK_FRACTION + LEAK_SHARE * leak) * server_cfm

        cold_gain = 1.08 * (
            from_near * (near.supply_f - z.cold_f)
            + from_far * (far.supply_f - z.cold_f)
            + recirc * (z.hot_f - z.cold_f)
        )
        # Everything entering the cold aisle leaves it for the hot aisle
        hot_gain = 1.08 * (delivered + recirc) * (z.cold_f - z.hot_f) + z.it_kw * BTU_PER_KWH
        z.cold_f += cold_gain / COLD_AISLE_BTU_PER_F * dt / 3600.0
        z.hot_f += hot_gain / HOT_AISLE_BTU_PER_F * dt / 3600.0

    def _water_loop(self, coil_heat: float, dt: float) -> None:
        """The coils and the pump warm the water. The chiller cools it."""
        c_water = 500.0 * self.flow_gpm
        carried = c_water * (self.chwr_f - self.chws_f)  # heat arriving at the chiller
        self.chiller_running = self.chiller_on and self.flow_gpm >= CHILLER_MIN_GPM
        if self.chiller_running:
            # The chiller's own controls: match the load, and trim to setpoint
            trim = WATER_BTU_PER_F / (4 * CHILLER_LAG_S / 3600.0) * (self.chws_f - self.chws_sp_f)
            want = _limit((carried + trim) / BTU_PER_KWH, 0.0, chiller_capacity_kw(self.outdoor_f))
            self.chiller_heat_kw += (want - self.chiller_heat_kw) * dt / CHILLER_LAG_S
            cop = chiller_cop(self.outdoor_f, self.chws_f)
            self.chiller_kw = self.chiller_heat_kw / cop + CHILLER_FIXED_KW
        else:
            self.chiller_heat_kw = self.chiller_kw = 0.0
        heat_in = coil_heat + self.pump_kw * BTU_PER_KWH
        self.chwr_f += (heat_in - carried) / WATER_BTU_PER_F * dt / 3600.0
        self.chws_f += (carried - self.chiller_heat_kw * BTU_PER_KWH) / WATER_BTU_PER_F * dt / 3600.0

    # --- The private physics link: what devices sense, and what they drive

    def sensors(self) -> dict[str, float | bool]:
        """What each sensor feels. Devices add their own noise."""
        out = {}
        for name, c in (("CRAH-1", self.crah1), ("CRAH-2", self.crah2)):
            out[f"{name}.SAT"] = c.supply_f - DRIFT_F * self._broken("sensor_drift", name)
            out[f"{name}.RAT"] = c.return_f
            out[f"{name}.SF_FBK"] = c.fan_pct
            out[f"{name}.CHWV_FBK"] = c.valve_shown_pct
            out[f"{name}.FLT_DP"] = c.filter_dp()
            out[f"{name}.SF_STS"] = c.fan_pct > 5.0
        return out | {
            "CH-1.CHWS_T": self.chws_f,
            "CH-1.CHWR_T": self.chwr_f,
            "CH-1.LOAD": 100.0 * self.chiller_heat_kw / chiller_capacity_kw(self.outdoor_f),
            "CH-1.STS": self.chiller_running,
            "CHWP-1.SPD_FBK": self.pump_pct,
            "CHWP-1.FLOW": self.flow_gpm,
            "CHWP-1.STS": self.pump_pct > 5.0,
            "HALL.A_CAT": self.a.cold_f,
            "HALL.A_HAT": self.a.hot_f,
            "HALL.B_CAT": self.b.cold_f,
            "HALL.B_HAT": self.b.hot_f,
            "HALL.OAT": self.outdoor_f,
            "METERS.CH1_KW": self.chiller_kw,
            "METERS.CRAH1_KW": self.crah1.fan_kw,
            "METERS.CRAH2_KW": self.crah2.fan_kw,
            "METERS.PUMP_KW": self.pump_kw,
            "METERS.IT_A_KW": self.a.it_kw,
            "METERS.IT_B_KW": self.b.it_kw,
        }

    def drive(self, commands: dict[str, float | bool]) -> None:
        """Apply what the devices are driving their equipment to."""
        for id, value in commands.items():
            name, point = id.split(".")
            crah = {"CRAH-1": self.crah1, "CRAH-2": self.crah2}.get(name)
            if point == "SF_CMD":
                crah.fan_cmd = _limit(value, 0.0, 100.0)
            elif point == "CHWV_CMD":
                crah.valve_cmd = _limit(value, 0.0, 100.0)
            elif crah and point == "EN":
                crah.enabled = bool(value)
            elif id == "CH-1.EN":
                self.chiller_on = bool(value)
            elif id == "CH-1.CHWS_SP":
                self.chws_sp_f = _limit(value, 42.0, 70.0)
            elif id == "CHWP-1.SPD_CMD":
                self.pump_cmd = _limit(value, 0.0, 100.0)
            else:
                raise KeyError(id)
