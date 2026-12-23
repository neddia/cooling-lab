"""The whole plant with its controller, in one process and faster than real time.

Used to make the library of normal cases and to run the score. The physics,
faults, noise, control logic and alarm rules are the same code the live stack
runs. Only the networks between them are missing, so a lost device is played
back as stale readings.

Everything is scanned once per simulated second, as at 1x on the live stack.
"""

import math
import random
from collections.abc import Iterator

from services.common.points import load
from services.common.sample import GOOD, STALE, STALE_AFTER_S, Sample
from services.controller.logic import PlantControl
from services.devices.sensing import measure
from services.simulator.physics import Plant

DEVICES, OWN_POINTS = load()
SENSORS = [p for d in DEVICES.values() for p in d.points if not p.is_output]
COMMANDS = [p for d in DEVICES.values() for p in d.points if p.is_output]


class Conditions:
    """IT load and weather for one run. The seed picks how busy and how hot."""

    def __init__(self, seed: int):
        rng = random.Random(seed)
        self.load = {"A": rng.uniform(60, 185), "B": rng.uniform(60, 185)}  # kW, middle of the day
        self.outdoor = rng.uniform(40, 98)  # F, middle of the day
        self.start_s = rng.uniform(0, 86_400)

    def apply(self, plant: Plant) -> None:
        """The simulator's own daily pattern and wobble, moved to another level."""
        w, t = plant.world, plant.clock_s
        swing_a = w.it_load_kw("A", t) - 135.0
        swing_b = w.it_load_kw("B", t) - 120.0
        plant.it_kw_a = max(40.0, min(200.0, self.load["A"] + swing_a))
        plant.it_kw_b = max(40.0, min(200.0, self.load["B"] + swing_b))
        plant.outdoor_hold_f = self.outdoor + w.outdoor_f(t) - 78.0


class Bench:
    def __init__(self, seed: int):
        random.seed(seed)  # sensor noise
        self.conditions = Conditions(seed)
        self.plant = Plant(seed=seed, clock_s=self.conditions.start_s)
        self.control = PlantControl()
        self.commands = {p.id: p.default == "active" if p.is_binary else p.default for p in COMMANDS}
        self.now = 0.0  # simulated seconds since the run began
        self.samples: dict[str, Sample] = {}
        self.explained: dict[str, dict] = {}  # the reasons behind each command
        self._heartbeat = 0

    def scan(self) -> dict[str, Sample]:
        """One second of the plant. Returns what the site server would see."""
        self.now += 1.0
        self.conditions.apply(self.plant)
        self.plant.step(1.0)
        feels, clock = self.plant.sensors(), self.plant.clock_s
        state = {name: self.plant.faults.device(name, clock) for name in DEVICES}

        for p in SENSORS:
            if not state[p.device]["offline"]:
                value = feels[p.id]
                if not p.is_binary:
                    value = measure(p, value, state[p.device]["frozen"])
                    if p.meter:
                        value = max(0.0, value)
                self.samples[p.id] = Sample(value, GOOD, self.now)
        for p in COMMANDS:
            if not state[p.device]["offline"]:
                self.samples[p.id] = Sample(self.commands[p.id], GOOD, self.now)
        seen = {id: s if self.now - s.ts <= STALE_AFTER_S else Sample(s.value, STALE, s.ts)
                for id, s in self.samples.items()}  # fmt: skip

        result = self.control.scan(seen.__getitem__, {}, 1.0)
        self.explained = result.explained
        for id, out in result.outputs.items():
            if not state[id.split(".")[0]]["offline"]:  # it keeps its last command
                self.commands[id] = out.value
        self.plant.drive(self.commands)

        self._heartbeat += 1
        own = result.status | {"CTRL.HEARTBEAT": self._heartbeat, "CTRL.SCAN_MS": 1.0, "SITE.RECORDING": True}
        return seen | {id: Sample(v, GOOD, self.now) for id, v in own.items()}

    def run(self, hours: float) -> Iterator[dict[str, Sample]]:
        for _ in range(math.ceil(hours * 3600)):
            yield self.scan()
