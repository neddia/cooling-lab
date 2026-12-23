"""The optimizer. It moves three setpoints to use the least electricity:

    chilled water temperature   warmer water: the chiller works less, the pump more
    cold aisle temperature      sets fan speed. Warmer: slower fans, but hotter chips
    valve target                sets pump speed. Valves more open: a slower pump

It never drives equipment. The normal loops in logic.py keep running and follow
these setpoints, so they still react within seconds. If a reading is lost, a
limit is near or an operator steps in, the setpoints go straight back to normal.

Every 15 minutes it asks: from what the meters say now, what would each choice
cost? The answer comes from the rough model in `Model`. It is built from
measurements and catalog numbers, and shares no code with the simulator.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from services.common.sample import GOOD, Sample

BTU_PER_KWH = 3412.0

DECIDE_EVERY_S = 900.0
AVERAGE_OVER_S = 300.0  # smooths sensor noise and short swings
WORTH_KW = 0.3  # a new choice must beat the current one by this much, so it doesn't chase noise
RETURN_AFTER_S = 600.0  # everything must be fine for this long before it (re)starts

# What it may choose from, F
WATER_F = [50 + 0.5 * i for i in range(27)]  # 50 to 63
AISLE_F = [68 + 0.5 * i for i in range(19)]  # 68 to 77
MAX_FAN_PCT, MAX_PUMP_PCT = 90.0, 90.0  # it must leave some cooling in reserve

# Limits. Close to one of these, normal control takes over.
AISLE_MAX_F = 78.5  # the "too warm" alarm is at 80.6
AISLE_MIN_F = 66.0  # the "too cold" alarm is at 64.4
SUPPLY_AIR_OFF_F = 3.0
FLOW_MIN_GPM = 48.0  # the low flow alarm is at 45, and the chiller is stopped at 42
FLOW_WANTED_GPM = 65.0  # the pump's minimum speed is only lowered while this much still flows
CHILLER_LOAD_MAX = 90.0
LIMIT_FOR_S = 10.0  # supply air, flow and load are noisy, so they must last this long


@dataclass(frozen=True)
class Catalog:
    """Numbers an engineer would take from data sheets and commissioning."""

    chiller_per_f: float = 0.015  # chiller power saved per F of warmer water
    chips_per_f: float = 0.0025  # chip power added per F of warmer cold aisle
    fan_cfm: float = 35_000.0  # each, at full speed
    pump_kw: float = 5.5  # at full speed
    coil_gpm: float = 116.0  # through each coil at full pump speed, with both valves at VALVE_TARGET


@dataclass(frozen=True)
class Settings:
    chilled_water_f: float
    cold_aisle_f: float
    valve_target: float
    pump_min: float


# The most each may move per minute while optimizing
RATE = Settings(chilled_water_f=0.1, cold_aisle_f=0.1, valve_target=1.0, pump_min=2.0)
VALVE_TARGET, PUMP_MIN = 85.0, 45.0

CRAHS = ("CRAH-1", "CRAH-2")
NEEDS = [
    *(f"{c}.{p}" for c in CRAHS for p in ("SAT", "RAT", "SF_FBK", "CHWV_FBK")),
    "HALL.A_CAT", "HALL.B_CAT", "CH-1.CHWS_T", "CH-1.CHWR_T", "CH-1.LOAD", "CHWP-1.FLOW",
    "CHWP-1.SPD_FBK", "METERS.CH1_KW", "METERS.CRAH1_KW", "METERS.CRAH2_KW", "METERS.PUMP_KW", "METERS.IT_A_KW", "METERS.IT_B_KW",
]
MUST_RUN = [f"{c}.{p}" for c in CRAHS for p in ("EN", "SF_STS")] + ["CH-1.STS"]


def solve(f: Callable[[float], bool], low: float, high: float) -> float:
    """The point between low and high where f turns from true to false."""
    for _ in range(25):
        middle = (low + high) / 2
        low, high = (middle, high) if f(middle) else (low, middle)
    return low


def water_needed_gpm(heat: float, coil: float, return_f: float, supply_f: float, water_f: float) -> float:
    """Water a coil needs to move `heat` BTU/hr. `coil` is BTU/hr per F of the
    average (log mean) temperature difference between air and water along it."""
    cold_end = supply_f - water_f
    if cold_end <= 0.1:
        return math.inf

    def enough(leaving_f: float) -> bool:
        hot_end = return_f - leaving_f
        close = abs(hot_end - cold_end) < 1e-6
        mean = hot_end if close else (hot_end - cold_end) / math.log(hot_end / cold_end)
        return coil * mean > heat

    leaving_f = solve(enough, water_f, return_f - 0.01)  # the warmest water that still works
    return heat / (500 * max(leaving_f - water_f, 0.01))


class Model:
    """What each choice would cost, starting from what the meters say now."""

    def __init__(self, now: dict[str, float], supply_f: float, catalog: Catalog):
        self.now, self.supply_f, self.catalog = now, supply_f, catalog
        self.it = now["METERS.IT_A_KW"] + now["METERS.IT_B_KW"]
        self.fans = now["METERS.CRAH1_KW"] + now["METERS.CRAH2_KW"]
        self.aisle = (now["HALL.A_CAT"] + now["HALL.B_CAT"]) / 2
        # Heat each coil moves: 1.08 x CFM x temperature change
        self.heat = {
            c: 1.08 * catalog.fan_cfm * now[f"{c}.SF_FBK"] / 100 * (now[f"{c}.RAT"] - now[f"{c}.SAT"]) for c in CRAHS
        }

        # How good are the coils today? Find the value that explains the flow we see.
        def too_much_water(coil: float) -> bool:
            return sum(
                water_needed_gpm(self.heat[c], coil, now[f"{c}.RAT"], now[f"{c}.SAT"], now["CH-1.CHWS_T"])
                for c in CRAHS
            ) > now["CHWP-1.FLOW"]

        self.coil = solve(too_much_water, 5_000, 200_000)

    def cost_kw(self, water_f: float, aisle_f: float) -> float | None:
        """Electricity that depends on our choice, in kW, once settled. None
        if the plant couldn't do it with some cooling in reserve."""
        now, cat, supply_f = self.now, self.catalog, self.supply_f
        warmer = aisle_f - self.aisle
        chips = self.it * cat.chips_per_f * warmer
        fans = pump_pct = 0.0
        for c, meter in zip(CRAHS, ("METERS.CRAH1_KW", "METERS.CRAH2_KW")):
            # Fan: the same heat with a bigger temperature change needs less air
            return_f = now[f"{c}.RAT"] + warmer
            slower = (now[f"{c}.RAT"] - now[f"{c}.SAT"]) / (return_f - supply_f)
            if now[f"{c}.SF_FBK"] * slower > MAX_FAN_PCT:
                return None
            fans += now[meter] * slower**3
            # Pump: it must satisfy the hungrier of the two coils
            heat = self.heat[c] * (1 + chips / self.it)
            gpm = water_needed_gpm(heat, self.coil, return_f, supply_f, water_f)
            pump_pct = max(pump_pct, PUMP_MIN, gpm / cat.coil_gpm * 100)
        if pump_pct > MAX_PUMP_PCT:
            return None
        pump = cat.pump_kw * (pump_pct / 100) ** 3
        # Chiller: scale today's meter reading by the heat and the water temperature
        heat = (self.it + chips + fans + pump) / (self.it + self.fans + now["METERS.PUMP_KW"])
        chiller = now["METERS.CH1_KW"] * heat * (1 - cat.chiller_per_f * (water_f - now["CH-1.CHWS_T"]))
        return chiller + fans + pump + chips


@dataclass
class Optimizer:
    normal: Settings
    supply_air_f: float
    catalog: Catalog = field(default_factory=Catalog)
    enabled: bool = False
    active: bool = False
    why: str = "switched off"  # why it is not optimizing
    conditions: list[tuple[str, bool]] = field(default_factory=list)

    def __post_init__(self):
        self.now = self.target = self.normal
        self.average: dict[str, float] = {}
        self.fine_for = self.near_for = self.since_decision = 0.0

    def scan(self, read: Callable[[str], Sample], overridden: bool, dt: float) -> Settings:
        seen = {id: read(id) for id in NEEDS + MUST_RUN}
        lost = [id for id, s in seen.items() if s.quality != GOOD]
        values = {id: s.value for id, s in seen.items()}
        stopped = [] if lost else [id for id in MUST_RUN if not values[id]]
        near = "" if lost or stopped else self._near_limit(values, dt)
        self.conditions = [
            ("Optimizer is switched on", self.enabled),
            ("All its readings are good", not lost),
            ("Both CRAHs and the chiller run", not lost and not stopped),
            ("No limit is near", not lost and not near),
            ("No operator override", not overridden),
        ]
        self.why = (
            "switched off" if not self.enabled
            else f"reading lost: {lost[0]}" if lost
            else f"not running: {stopped[0].split('.')[0]}" if stopped
            else f"limit near: {near}" if near
            else "an operator is overriding" if overridden
            else ""
        )
        if self.why:
            self._reset()
            return self.now
        self._smooth(values, dt)
        self.fine_for += dt
        if self.fine_for < RETURN_AFTER_S:
            self.why = "waiting to be sure all is well"
            return self.now
        self.since_decision += dt
        if not self.active or self.since_decision >= DECIDE_EVERY_S:
            self.active, self.since_decision = True, 0.0
            self.target = self._best()
        self.now = Settings(**{
            name: value + max(-step, min(step, getattr(self.target, name) - value))
            for name, value in vars(self.now).items()
            for step in [getattr(RATE, name) * dt / 60]
        })
        return self.now

    @property
    def wait_s(self) -> float:
        return max(0.0, RETURN_AFTER_S - self.fine_for)

    def _reset(self) -> None:
        self.active, self.now, self.target = False, self.normal, self.normal
        self.fine_for = self.since_decision = 0.0
        self.average = {}

    def _smooth(self, values: dict, dt: float) -> None:
        share = min(1.0, dt / AVERAGE_OVER_S)
        for id in NEEDS:
            old = self.average.get(id, values[id])
            self.average[id] = old + share * (values[id] - old)

    def _near_limit(self, v: dict, dt: float) -> str:
        aisles = v["HALL.A_CAT"], v["HALL.B_CAT"]
        if max(aisles) > AISLE_MAX_F:
            return "cold aisle too warm"
        if min(aisles) < AISLE_MIN_F:
            return "cold aisle too cold"
        slow = (
            "supply air off its setpoint"
            if max(abs(v[f"{c}.SAT"] - self.supply_air_f) for c in CRAHS) > SUPPLY_AIR_OFF_F
            else "low water flow" if v["CHWP-1.FLOW"] < FLOW_MIN_GPM
            else "chiller nearly full" if v["CH-1.LOAD"] > CHILLER_LOAD_MAX
            else ""
        )
        self.near_for = self.near_for + dt if slow else 0.0
        return slow if self.near_for >= LIMIT_FOR_S else ""

    def _best(self) -> Settings:
        """Try every combination. If none is possible, aim for normal."""
        model = Model(self.average, self.supply_air_f, self.catalog)
        tried = [
            (kw, water, aisle) for water in WATER_F for aisle in AISLE_F
            if (kw := model.cost_kw(water, aisle)) is not None
        ]
        if not tried:
            return self.normal
        best, water, aisle = min(tried)
        for kw, w, a in tried:
            if (w, a) == (self.target.chilled_water_f, self.target.cold_aisle_f) and kw < best + WORTH_KW:
                water, aisle = w, a
        enough = FLOW_WANTED_GPM * self.average["CHWP-1.SPD_FBK"] / self.average["CHWP-1.FLOW"]
        return Settings(water, aisle, VALVE_TARGET, max(PUMP_MIN, min(self.normal.pump_min, enough)))
