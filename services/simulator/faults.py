"""The eight faults. Each one changes the physics, or the device that measures it.

Nothing here reaches the controller, the alarms or the detector. They only see
what a real site would see: readings that have changed.
"""

import time
import uuid
from dataclasses import asdict, dataclass, field

CRAHS = ("CRAH-1", "CRAH-2")


@dataclass(frozen=True)
class Kind:
    name: str
    description: str
    severity_means: str  # what 100% is
    targets: tuple[str, ...]
    slow: bool = False  # grows from nothing to its severity over `over_min`


KINDS = {
    "fan_fail": Kind(
        "CRAH fan failure", "The fan loses speed, whatever its command says.",
        "Share of the fan's speed that is lost. 100% stops it.", CRAHS),
    "valve_stuck": Kind(
        "Water valve stuck", "The valve jams, but its position feedback still follows the command.",
        "How much further shut it jams than where it is now. 100% is fully shut.", CRAHS),
    "filter_clog": Kind(
        "Filter clogging", "Dust builds up, so the same fan speed moves less air.",
        "100% is eight times the resistance of a clean filter.", CRAHS, slow=True),
    "sensor_drift": Kind(
        "Supply air sensor drifting", "The sensor slowly starts to read colder than the air really is.",
        "100% reads 8 °F too cold.", CRAHS, slow=True),
    "sensor_frozen": Kind(
        "Sensor frozen", "The sensor keeps repeating one number.",
        "How far below the true value it freezes. 100% is 5 °F.",
        ("CRAH-1.SAT", "CRAH-2.SAT", "HALL.A_CAT", "HALL.B_CAT")),
    "hot_air_leak": Kind(
        "Hot air leaking into the cold aisle", "Hot air finds a way around the racks, as when a blanking panel is missing.",
        "100% adds hot air equal to 40% of what the servers breathe.", ("HALL.A", "HALL.B")),
    "pump_wear": Kind(
        "Pump losing flow", "The impeller wears, so the same pump speed moves less water.",
        "100% loses 60% of the flow.", ("CHWP-1",), slow=True),
    "device_offline": Kind(
        "Device off the network", "The device stops answering. It keeps doing what it was last told.",
        "Share of the time it is gone, in 60 second cycles. 100% never answers.",
        ("CRAH-1", "CRAH-2", "CH-1", "CHWP-1", "HALL", "METERS")),
}  # fmt: skip

DRIFT_F = 8.0
FREEZE_OFFSET_F = 5.0
LEAK_SHARE = 0.40
PUMP_LOSS = 0.60
OFFLINE_CYCLE_S = 60.0


@dataclass
class Fault:
    kind: str
    target: str
    severity: float  # above 0, up to 1
    over_min: float  # simulated minutes to grow to full severity. 0 is at once.
    began_s: float  # on the simulation's clock
    held: float | None = None  # where a stuck valve or a frozen sensor stays
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    started_at: float = field(default_factory=time.time)  # Unix seconds, for the timeline
    cleared_at: float | None = None

    def amount(self, clock_s: float) -> float:
        """How bad it is by now, 0 to `severity`."""
        if self.over_min <= 0:
            return self.severity
        return self.severity * min(1.0, (clock_s - self.began_s) / (60.0 * self.over_min))


class Faults:
    """What is broken right now, and what was broken before."""

    def __init__(self):
        self.active: dict[tuple[str, str], Fault] = {}
        self.past: list[Fault] = []

    def start(self, fault: Fault) -> None:
        self.clear(fault.kind, fault.target)  # one of each kind per target
        self.active[fault.kind, fault.target] = fault

    def clear(self, kind: str, target: str) -> None:
        if old := self.active.pop((kind, target), None):
            old.cleared_at = time.time()
            self.past = [old, *self.past][:50]

    def amount(self, kind: str, target: str, clock_s: float) -> float:
        fault = self.active.get((kind, target))
        return fault.amount(clock_s) if fault else 0.0

    def held(self, kind: str, target: str) -> float | None:
        fault = self.active.get((kind, target))
        return fault.held if fault else None

    def device(self, name: str, clock_s: float) -> dict:
        """What is wrong with a device's own electronics."""
        frozen = {t: f.held for (kind, t), f in self.active.items()
                  if kind == "sensor_frozen" and t.startswith(name + ".")}  # fmt: skip
        gone = self.active.get(("device_offline", name))
        into_cycle = (clock_s - gone.began_s) % OFFLINE_CYCLE_S if gone else 0.0
        return {"offline": bool(gone) and into_cycle < gone.severity * OFFLINE_CYCLE_S, "frozen": frozen}

    def report(self, clock_s: float) -> dict:
        def show(f: Fault) -> dict:
            row = asdict(f)
            row.pop("began_s"), row.pop("held")
            return row | {"name": KINDS[f.kind].name}

        return {
            "active": [show(f) | {"amount": round(f.amount(clock_s), 3)} for f in self.active.values()],
            "past": [show(f) for f in self.past],
        }
