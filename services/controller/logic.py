"""Control logic. Pure calculations, no networking, so it is easy to test.

Once per scan, in this order:
    1. Which CRAHs are really running?           (Proof)
    2. Fans hold the cold aisles.                (failover happens here)
    3. Valves hold the supply air temperature.   Interlock: fan stopped, valve shut.
    4. The pump keeps the hungriest valve nearly open.
    5. The chiller runs while there is demand.   Interlock: no water flow, no chiller.

Lost data never steers anything. Each output has a safe value instead.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from services.common.sample import GOOD, Sample
from services.controller.optimizer import Optimizer, Settings

Read = Callable[[str], Sample]

COLD_AISLE_F = 72.0
SUPPLY_AIR_F = 65.0
CHILLED_WATER_F = 55.0

FAN_FAILED_AFTER_S = 10.0  # so a brief flicker is not a failure
FAN_BACK_AFTER_S = 30.0  # it must prove itself before we rely on it again

PUMP_MIN = 75.0  # gives about 52 GPM with every valve shut. The chiller needs 40.
VALVE_TARGET = 80.0  # how far open the pump tries to keep the hungriest valve

FLOW_TRIP_GPM = 42.0
FLOW_OK_GPM = 45.0
FLOW_LOST_AFTER_S = 5.0
FLOW_BACK_AFTER_S = 15.0
CHILLER_MIN_ON_S = 300.0  # stops and starts wear out a compressor
CHILLER_MIN_OFF_S = 180.0
DEMAND_ON, DEMAND_OFF = 10.0, 5.0  # valve position, percent
NO_DEMAND_FOR_S = 300.0


def value_of(sample: Sample):
    """The reading, or None if it can't be trusted."""
    return sample.value if sample.quality == GOOD else None


@dataclass
class PI:
    """Output rises when the measurement is above the setpoint (cooling).

    P reacts to how far off we are now. I slowly adds up what P can't fix.
    """

    setpoint: float
    kp: float  # percent output per unit of error
    ti: float  # seconds for I to repeat the action of P
    low: float  # output limits, percent
    high: float
    integral: float
    measurement: float = 0.0  # the last one used, for the logic view
    p: float = 0.0

    def update(self, measurement: float, dt: float) -> float:
        p = self._proportional(measurement)
        # Don't let the integral wind up while the output is against a limit
        self.integral = self._limit(self.integral + p * dt / self.ti)
        return self._limit(p + self.integral)

    def track(self, measurement: float, actual: float) -> float:
        """Someone else is driving the output. Follow them, so that nothing
        jumps when they let go."""
        p = self._proportional(measurement)
        self.integral = self._limit(actual - p)
        return self._limit(p + self.integral)

    def _proportional(self, measurement: float) -> float:
        self.measurement = measurement
        self.p = self.kp * (measurement - self.setpoint)
        return self.p

    def _limit(self, x: float) -> float:
        return max(self.low, min(self.high, x))


@dataclass
class Proof:
    """A yes/no that only changes after the evidence has lasted a while."""

    on_after: float
    off_after: float
    state: bool = True
    _timer: float = 0.0

    def update(self, evidence: bool, dt: float) -> bool:
        self._timer = self._timer + dt if evidence != self.state else 0.0
        if self._timer >= (self.on_after if evidence else self.off_after) and evidence != self.state:
            self.state, self._timer = evidence, 0.0
        return self.state


@dataclass(frozen=True)
class Output:
    value: float | bool
    why: str = ""  # empty: normal control. Otherwise the safety action, in words.
    data_lost: bool = False  # the safety action is because a reading is lost
    mode: str = "loop"  # loop, override, hold, fixed, optimizer or interlocks. A safety action is always "safety".

    @property
    def safety(self) -> bool:
        return bool(self.why)


@dataclass
class Result:
    outputs: dict[str, Output]
    status: dict[str, float | bool]  # the CTRL.* points
    explained: dict[str, dict]  # the reasons behind each output, for the logic view

    @property
    def data_lost(self) -> list[str]:
        return [id for id, out in self.outputs.items() if out.data_lost]


@dataclass
class Crah:
    name: str
    cold_aisle: str
    fan: PI = field(default_factory=lambda: PI(COLD_AISLE_F, kp=4.0, ti=180.0, low=30.0, high=100.0, integral=50.0))
    valve: PI = field(default_factory=lambda: PI(SUPPLY_AIR_F, kp=2.0, ti=60.0, low=0.0, high=100.0, integral=45.0))
    proof: Proof = field(default_factory=lambda: Proof(FAN_BACK_AFTER_S, FAN_FAILED_AFTER_S))
    running: bool = True
    covering: bool = False  # for the other CRAH, which has stopped
    fan_out: float = 50.0


class PlantControl:
    def __init__(self):
        self.crahs = [Crah("CRAH-1", "HALL.A_CAT"), Crah("CRAH-2", "HALL.B_CAT")]
        self.pump = PI(VALVE_TARGET, kp=0.3, ti=120.0, low=PUMP_MIN, high=100.0, integral=100.0)
        self.flow = Proof(FLOW_BACK_AFTER_S, FLOW_LOST_AFTER_S)
        self.demand = Proof(0.0, NO_DEMAND_FOR_S)
        self.chiller_on = True
        self.chiller_timer = CHILLER_MIN_ON_S  # seconds since it last changed
        self.optimizer = Optimizer(Settings(CHILLED_WATER_F, COLD_AISLE_F, VALVE_TARGET, PUMP_MIN), SUPPLY_AIR_F)
        self.settings = self.optimizer.normal

    def scan(self, read: Read, overrides: dict[str, float], dt: float) -> Result:
        """`overrides` holds commands that someone else is driving, by point id."""
        out: dict[str, Output] = {}
        self._prove_crahs(read, dt)
        self._setpoints(read, overrides, dt)
        for crah in self.crahs:
            self._fan(crah, read, overrides, dt, out)
            self._valve(crah, read, overrides, dt, out)
        self._pump(read, overrides, dt, out)
        self._chiller(read, dt, out)

        one, two = self.crahs
        status = {
            "CTRL.CAT_SP": self.settings.cold_aisle_f,
            "CTRL.SAT_SP": SUPPLY_AIR_F,
            "CTRL.CRAH1_SF_OUT": out["CRAH-1.SF_CMD"].value,
            "CTRL.CRAH1_CHWV_OUT": out["CRAH-1.CHWV_CMD"].value,
            "CTRL.CRAH2_SF_OUT": out["CRAH-2.SF_CMD"].value,
            "CTRL.CRAH2_CHWV_OUT": out["CRAH-2.CHWV_CMD"].value,
            "CTRL.CHWS_SP": self.settings.chilled_water_f,
            "CTRL.VALVE_SP": self.settings.valve_target,
            "CTRL.OPT_ACTIVE": self.optimizer.active,
            "CTRL.PUMP_OUT": out["CHWP-1.SPD_CMD"].value,
            "CTRL.CRAH1_OK": one.running,
            "CTRL.CRAH2_OK": two.running,
            "CTRL.FAILOVER": one.running != two.running,
            "CTRL.FLOW_OK": self.flow.state,
            "CTRL.DEMAND": self.demand.state,
            "CTRL.CHILLER_OUT": out["CH-1.EN"].value,
            "CTRL.SAFE": any(o.data_lost for o in out.values()) or value_of(read("CHWP-1.FLOW")) is None,
        }
        return Result(out, status, self._explain(out, read))

    def _setpoints(self, read: Read, overrides: dict, dt: float) -> None:
        """Normal setpoints, unless the optimizer is on and all is well."""
        s = self.settings = self.optimizer.scan(read, bool(overrides), dt)
        for crah in self.crahs:
            crah.fan.setpoint = s.cold_aisle_f
        self.pump.setpoint, self.pump.low = s.valve_target, s.pump_min

    def _prove_crahs(self, read: Read, dt: float) -> None:
        """A CRAH counts as running only if its fan says so. No answer counts
        as stopped, because we can't rely on cooling that we can't see."""
        for crah in self.crahs:
            if value_of(read(f"{crah.name}.EN")) is False:  # switched off: no need to wait
                crah.proof.state = False
            crah.running = crah.proof.update(value_of(read(f"{crah.name}.SF_STS")) is True, dt)

    # --- Fans hold the cold aisles

    def _fan(self, crah: Crah, read: Read, overrides: dict, dt: float, out: dict) -> None:
        id = f"{crah.name}.SF_CMD"
        other = next(c for c in self.crahs if c is not crah)
        just_took_over = crah.running and not other.running and not crah.covering
        crah.covering = crah.running and not other.running
        aisles = [value_of(read(crah.cold_aisle))]
        if crah.covering:  # look after both zones: control on the warmer one
            aisles.append(value_of(read(other.cold_aisle)))
        if None in aisles:
            out[id] = Output(crah.fan.high, "cold aisle reading lost: full airflow", data_lost=True)
            return
        if not crah.running:
            # Hold the last command, so it can come back, and freeze the loop
            out[id] = Output(crah.fan_out, mode="hold")
            return
        if just_took_over:
            # Take over the airflow the hall has just lost. The loop trims from there.
            crah.fan.integral = min(crah.fan.high, crah.fan.integral + other.fan_out)
        if id in overrides:
            crah.fan_out = crah.fan.track(max(aisles), overrides[id])
        else:
            crah.fan_out = crah.fan.update(max(aisles), dt)
        out[id] = Output(crah.fan_out, mode="override" if id in overrides else "loop")

    # --- Valves hold the supply air temperature

    def _valve(self, crah: Crah, read: Read, overrides: dict, dt: float, out: dict) -> None:
        id = f"{crah.name}.CHWV_CMD"
        supply = value_of(read(f"{crah.name}.SAT"))
        if not crah.running:
            # Interlock. Water through a coil with no air does no cooling, and
            # takes flow from the CRAH that is still working.
            out[id] = Output(0.0, "fan not running: valve shut")
        elif supply is None:
            out[id] = Output(crah.valve.high, "supply air reading lost: valve open", data_lost=True)
        elif id in overrides:
            out[id] = Output(crah.valve.track(supply, overrides[id]), mode="override")
        else:
            out[id] = Output(crah.valve.update(supply, dt))

    # --- The pump and chiller follow the demand

    def _valve_positions(self, read: Read) -> list[float | None]:
        return [value_of(read(f"{c.name}.CHWV_FBK")) for c in self.crahs]

    def _pump(self, read: Read, overrides: dict, dt: float, out: dict) -> None:
        """If the hungriest valve is nearly wide open, it wants more water. If
        every valve is half shut, the pump is wasting power pushing against them."""
        id = "CHWP-1.SPD_CMD"
        positions = self._valve_positions(read)
        if None in positions:
            out[id] = Output(100.0, "valve position lost: full water flow", data_lost=True)
        elif id in overrides:
            out[id] = Output(self.pump.track(max(positions), overrides[id]), mode="override")
        else:
            out[id] = Output(self.pump.update(max(positions), dt))

    def _chiller(self, read: Read, dt: float, out: dict) -> None:
        self.chiller_timer += dt
        flow = value_of(read("CHWP-1.FLOW"))
        if flow is not None:
            self.flow.update(flow > (FLOW_TRIP_GPM if self.flow.state else FLOW_OK_GPM), dt)
        # Lost flow reading: keep the last answer. Stopping the only chiller
        # because a sensor went quiet would heat the hall, and the chiller has
        # its own flow switch to protect it.

        positions = self._valve_positions(read)
        wanted = None in positions or max(positions) > (DEMAND_OFF if self.demand.state else DEMAND_ON)
        self.demand.update(wanted, dt)

        if not self.flow.state:
            on = False
        elif self.chiller_timer < (CHILLER_MIN_ON_S if self.chiller_on else CHILLER_MIN_OFF_S):
            on = self.chiller_on  # too soon to change again
        else:
            on = self.demand.state
        if on != self.chiller_on:
            self.chiller_on, self.chiller_timer = on, 0.0
        why = "" if self.flow.state else "no water flow: chiller off"
        out["CH-1.EN"] = Output(on, why, mode="interlocks")
        out["CH-1.CHWS_SP"] = Output(
            self.settings.chilled_water_f, mode="optimizer" if self.optimizer.active else "fixed")

    # --- For the logic view: the numbers behind each decision

    def _explain(self, out: dict[str, Output], read: Read) -> dict[str, dict]:
        explained = {
            id: {"value": o.value, "mode": "safety" if o.safety else o.mode, "why": o.why, "loop": None, "conditions": []}
            for id, o in out.items()
        }

        def loop(id: str, pi: PI, inputs: list[str]) -> None:
            explained[id]["loop"] = {
                "inputs": inputs, "measurement": pi.measurement, "setpoint": pi.setpoint,
                "p": pi.p, "i": pi.integral, "low": pi.low, "high": pi.high,
            }

        def condition(id: str, name: str, ok: bool, wait_s: float = 0.0) -> None:
            explained[id]["conditions"].append({"name": name, "ok": ok, "wait_s": round(max(0.0, wait_s))})

        for crah in self.crahs:
            fan, valve = f"{crah.name}.SF_CMD", f"{crah.name}.CHWV_CMD"
            aisles = [c.cold_aisle for c in self.crahs if c is crah or crah.covering]
            loop(fan, crah.fan, aisles)
            loop(valve, crah.valve, [f"{crah.name}.SAT"])
            aisles_ok = all(value_of(read(id)) is not None for id in aisles)
            condition(fan, "Cold aisle reading is good", aisles_ok)
            for id in (fan, valve):
                condition(id, "Fan is proven running", crah.running)
            condition(valve, "Supply air reading is good", value_of(read(f"{crah.name}.SAT")) is not None)

        loop("CHWP-1.SPD_CMD", self.pump, [f"{c.name}.CHWV_FBK" for c in self.crahs])
        condition("CHWP-1.SPD_CMD", "Valve positions are good", None not in self._valve_positions(read))

        for name, ok in self.optimizer.conditions:
            condition("CH-1.CHWS_SP", name, ok)
        condition("CH-1.CHWS_SP", "All has been well for 10 minutes", self.optimizer.wait_s <= 0, self.optimizer.wait_s)

        wait = (CHILLER_MIN_ON_S if self.chiller_on else CHILLER_MIN_OFF_S) - self.chiller_timer
        condition("CH-1.EN", "Water flow is proven", self.flow.state)
        condition("CH-1.EN", "A CRAH wants chilled water", self.demand.state)
        condition("CH-1.EN", f"Minimum time {'on' if self.chiller_on else 'off'} has passed", wait <= 0, wait)
        return explained
