"""The basic alarms. Pure logic: no network, no database, no clock of its own.

An alarm goes through these states:

    normal --(problem lasts for `delay`)--> unacked --(operator)--> acked
                                               |                      |
                                       (back to normal)       (back to normal)
                                               v                      v
                                            cleared --(operator)--> normal

"cleared" means it went away before anyone acknowledged it, so it stays listed.
"""

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from services.common.sample import GOOD, NO_DATA, Sample

RULES_FILE = Path(__file__).parents[2] / "contracts" / "alarms.yaml"
CONTROLLER_ALIVE = "CTRL.HEARTBEAT"
STARTUP_S = 30.0  # how long data may take to arrive the first time after a start


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    severity: str  # "critical" or "warning"
    check: str
    point: str
    delay: float
    limit: float | None = None
    deadband: float = 0.0
    other: str | None = None
    value: bool | None = None
    when: dict = field(default_factory=dict)

    @property
    def equipment(self) -> str:
        return self.id.split(".")[0]

    def problem(self, samples: dict[str, Sample], active: bool, before: float | None = None) -> bool | None:
        """Is the problem there? None means the data can't tell us.
        `before` is the last good value of the point, for the frozen check."""
        if self.check == "lost":
            # With no controller, we know nothing about the devices behind it
            behind_controller = not self.point.startswith("CTRL.")
            if behind_controller and samples.get(CONTROLLER_ALIVE, NO_DATA).quality != GOOD:
                return None
            return any(s.quality != GOOD for id, s in samples.items() if id.startswith(self.point))

        needed = [self.point, *self.when] + ([self.other] if self.other else [])
        if any(samples.get(id, NO_DATA).quality != GOOD for id in needed):
            return None
        for id, need in self.when.items():
            v = samples[id].value
            if not (v == need if isinstance(need, bool) else v > need):
                return False

        v = samples[self.point].value
        if self.check == "frozen":
            return None if before is None else v == before
        if self.check == "is":
            return v == self.value
        slack = self.deadband if active else 0.0
        if self.check == "high":
            return v > self.limit - slack
        if self.check == "low":
            return v < self.limit + slack
        return abs(v - samples[self.other].value) > self.limit - slack  # mismatch


def load_rules(file: Path = RULES_FILE) -> list[Rule]:
    def fill(x, name: str):
        if isinstance(x, str):
            return x.replace("{}", name)
        if isinstance(x, dict):
            return {fill(k, name): fill(v, name) for k, v in x.items()}
        return x

    rules = []
    for raw in yaml.safe_load(file.read_text())["rules"]:
        for name in raw.pop("for_each", [""]):
            rules.append(Rule(**fill(raw, name)))
    return rules


@dataclass
class Alarm:
    """One occurrence of a rule being broken. Times are Unix seconds."""

    rule: str
    raised_at: float
    value: float | None  # the reading when it was raised. On/off is 1/0.
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    acked_at: float | None = None
    cleared_at: float | None = None

    @property
    def active(self) -> bool:
        return self.cleared_at is None

    @property
    def state(self) -> str:
        if self.acked_at is None:
            return "unacked" if self.active else "cleared"
        return "acked" if self.active else "normal"


class AlarmEngine:
    def __init__(self, rules: list[Rule]):
        self.rules = {r.id: r for r in rules}
        self.current: dict[str, Alarm] = {}  # rule id: alarm that isn't normal
        self.no_data: set[str] = set()  # alarms that can't be checked right now
        self.changed: dict[str, Alarm] = {}  # alarm id: alarm still to be saved
        self.version = 0  # goes up on every change, so the screen knows to redraw
        self._arrived: set[str] = set()  # `lost` rules whose data has been good once
        self._lasted = dict.fromkeys(self.rules, 0.0)
        self._last_scan: float | None = None
        self._before: dict[str, float | bool] = {}  # last good value of each point

    def scan(self, samples: dict[str, Sample], now: float) -> None:
        dt = max(0.0, now - self._last_scan) if self._last_scan is not None else 0.0
        self._last_scan = now
        blind = set()
        for rule in self.rules.values():
            alarm = self.current.get(rule.id)
            active = alarm is not None and alarm.active
            problem = rule.problem(samples, active, self._before.get(rule.point))
            if problem is None:  # lost data: don't raise, don't clear, don't count
                if active:
                    blind.add(rule.id)
            elif not problem:
                self._lasted[rule.id] = 0.0
                self._arrived.add(rule.id)
                if active:
                    alarm.cleared_at = now
                    self._save(alarm)
            elif not active:
                self._lasted[rule.id] += dt
                starting = rule.check == "lost" and rule.id not in self._arrived
                if self._lasted[rule.id] >= (STARTUP_S if starting else rule.delay):
                    value = None if rule.check == "lost" else float(samples[rule.point].value)
                    self._lasted[rule.id] = 0.0
                    self._save(Alarm(rule.id, now, value))
        self._before |= {id: s.value for id, s in samples.items() if s.quality == GOOD}
        if blind != self.no_data:
            self.no_data = blind
            self.version += 1

    def acknowledge(self, alarm_id: str, now: float) -> bool:
        """False if there is no such alarm waiting for an acknowledge."""
        for alarm in self.current.values():
            if alarm.id == alarm_id and alarm.acked_at is None:
                alarm.acked_at = now
                self._save(alarm)
                return True
        return False

    def restore(self, saved: list[Alarm]) -> None:
        """Carry on with alarms from before a restart. `saved` is the latest
        one of each rule. We may have raised the same alarm again already,
        while the database was still starting: then keep the older one."""
        for old in saved:
            if old.state == "normal" or old.rule not in self.rules:
                continue
            new = self.current.get(old.rule)
            if new is not None:
                if new.id == old.id or not old.active:
                    continue
                old.acked_at = old.acked_at or new.acked_at
                old.cleared_at = new.cleared_at
                self.changed.pop(new.id, None)
            self._save(old)

    def _save(self, alarm: Alarm) -> None:
        if alarm.state == "normal":
            self.current.pop(alarm.rule, None)
        else:
            self.current[alarm.rule] = alarm
        self.changed[alarm.id] = alarm
        self.version += 1

    def message(self) -> dict:
        """What the screen gets. Most urgent first."""
        order = {"unacked": 0, "acked": 1, "cleared": 2}
        alarms = sorted(
            self.current.values(),
            key=lambda a: (order[a.state], self.rules[a.rule].severity != "critical", -a.raised_at),
        )
        return {
            "type": "alarms",
            "ts": time.time(),
            "alarms": [describe(a, self.rules[a.rule]) | {"no_data": a.rule in self.no_data} for a in alarms],
        }


def describe(a: Alarm, rule: Rule) -> dict:
    return {
        "id": a.id,
        "rule": a.rule,
        "equipment": rule.equipment,
        "check": rule.check,
        "point": None if rule.check == "lost" else rule.point,
        "severity": rule.severity,
        "description": rule.description,
        "state": a.state,
        "raised_at": a.raised_at,
        "acked_at": a.acked_at,
        "cleared_at": a.cleared_at,
        "value": a.value,
        "limit": rule.limit,
    }
