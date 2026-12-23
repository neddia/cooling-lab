"""What the language model can look up: seven things about the plant, and the record
of past incidents if there is one. All of them only read.

Each returns plain text, one numbered fact per line (see ledger.py).
"""

from pathlib import Path

import numpy as np
import yaml

from services.common.points import UNITS, load
from services.common.sample import GOOD
from services.detector.judge import Model
from services.detector.window import FEATURES
from services.troubleshooter.ledger import Ledger
from services.troubleshooter.source import Source, Unavailable

_devices, _own = load()
POINTS = {p.id: p for d in _devices.values() for p in d.points} | {p.id: p for p in _own}
SITE = yaml.safe_load((Path(__file__).parents[2] / "contracts" / "equipment.yaml").read_text())
EQUIPMENT = SITE["equipment"]
DRIVERS = ["METERS.IT_A_KW", "METERS.IT_B_KW", "HALL.OAT"]  # what a healthy plant follows
NEAREST = 40  # healthy minutes to compare with
MAX_POINTS, MAX_HOURS, TREND_ROWS = 12, 24, 10


class BadRequest(Exception):
    """The model asked for something that doesn't exist. It is told what does."""


def _schema(**properties) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_POINTS = {"type": "array", "items": {"type": "string"}, "description": f"Point ids, such as CRAH-1.SAT. At most {MAX_POINTS}."}
_HOURS = {"type": "number", "description": f"How far back to look, in hours. At most {MAX_HOURS}."}
SPECS = [
    {"name": "live_values", "input_schema": _schema(equipment={"type": "array", "items": {"type": "string", "enum": list(EQUIPMENT)}}),
     "description": "Every reading and command of the equipment you name, right now, with its quality. Quality 'good' is fresh. 'stale' has stopped updating and 'bad' is faulty or missing: neither tells you the present state."},
    {"name": "trend", "input_schema": _schema(points=_POINTS, hours=_HOURS),
     "description": "How points moved over the last hours: average, lowest and highest in each of about ten equal periods, oldest first. On/off points are 1/0. Use it to see when something began to change."},
    {"name": "alarms", "input_schema": _schema(hours=_HOURS),
     "description": "The basic alarms active now, and those that came and went in the last hours."},
    {"name": "detector", "input_schema": _schema(hours=_HOURS),
     "description": "The vector-based alerts, which are separate from the basic alarms: their state now, and the alerts in the last hours. They compare each minute with thousands of healthy minutes and name the readings that fit least. They say something is strange, not why. There are false ones, about one every five days, and mild faults are missed."},
    {"name": "equipment", "input_schema": _schema(names={"type": "array", "items": {"type": "string", "enum": list(EQUIPMENT)}}),
     "description": "What the equipment is, what it is connected to, what controls it, and its design figures."},
    {"name": "control_logic", "input_schema": _schema(),
     "description": "Why the controller is sending each command: the loop's reading, setpoint and output, any interlock, safety action or operator override."},
    {"name": "usual_values", "input_schema": _schema(),
     "description": "Each sensor's average over the last 10 minutes, beside what it was in healthy running at a similar IT load and outdoor temperature. 'Spread' is how much healthy minutes differ among themselves, so a difference of several spreads is unusual. One cause can move many readings."},
]  # fmt: skip
PAST_INCIDENTS = {
    "name": "past_incidents",
    "input_schema": _schema(description={"type": "string", "description": "What is happening now, in one to three plain sentences: which readings are off and which way, and what still looks normal. Not your guess at the cause."}),
    "description": "Have we seen this before? The three past incidents most like your description, with what the technician found and what fixed it. Look at the plant first, then use this. A past incident shows what is possible, not what is happening now: check that its signs are here too, and never rest a cause on it alone. If you mention one, give its INC number and say that the record is made up for this lab, because it is.",
}  # fmt: skip


class Tools:
    def __init__(self, source: Source, ledger: Ledger):
        self.source, self.ledger = source, ledger
        self.specs = [*SPECS, PAST_INCIDENTS] if source.has_incidents else SPECS

    async def run(self, name: str, args: dict) -> str:
        spec = next((s for s in self.specs if s["name"] == name), None)
        if spec is None:
            raise BadRequest(f"There is no tool called {name}")
        if set(args) != set(spec["input_schema"]["required"]):
            raise BadRequest(f"{name} needs exactly: {', '.join(spec['input_schema']['required']) or 'nothing'}")
        return "\n".join(await getattr(self, name)(**args))

    # --- The tools

    async def live_values(self, equipment: list[str]) -> list[str]:
        _known(equipment, EQUIPMENT)
        now, points = self.source.now(), (await self.source.get("/api/snapshot"))["points"]
        lines = []
        for id, p in POINTS.items():
            if id.split(".")[0] not in equipment:
                continue
            s = points[id]
            if s["value"] is None:
                lines.append(self.ledger.add(f"{id} ({p.description}): no reading, quality {s['quality']}"))
                continue
            age = "" if s["quality"] == GOOD else f", quality {s['quality']}: last heard {_ago(now - s['ts'])}"
            lines.append(self.ledger.add(f"{id} ({p.description}): {_show(id, s['value'])}{age}", _number(s["value"])))
        return lines

    async def trend(self, points: list[str], hours: float) -> list[str]:
        _known(points, POINTS)
        end, rows_wanted = self.source.now(), TREND_ROWS
        start = end - 3600 * _hours(hours)
        if not 0 < len(points) <= MAX_POINTS:
            raise BadRequest(f"Ask for 1 to {MAX_POINTS} points")
        found = await self.source.get("/api/history", point=points, start=start, end=end, max_points=600)
        lines, width = [], (end - start) / rows_wanted
        for id in points:
            for i in range(rows_wanted):
                since = start + i * width
                rows = [r for r in found["points"][id] if since <= r[0] < since + width]
                good = [r for r in rows if r[1] is not None]
                when = f"{id}, {(end - since) / 60:.0f} to {(end - since - width) / 60:.0f} min ago"
                if not good:
                    if rows or i == rows_wanted - 1:
                        lines.append(self.ledger.add(f"{when}: no good readings"))
                    continue
                avg, low, high = sum(r[1] for r in good) / len(good), min(r[2] for r in good), max(r[3] for r in good)
                gap = ", with gaps" if len(good) < len(rows) else ""
                text = f"{when}: average {_show(id, avg, on_off=False)}, lowest {_round(id, low)}, highest {_round(id, high)}{gap}"
                lines.append(self.ledger.add(text, avg, low, high))
        return lines or ["Nothing was recorded in that period."]

    async def alarms(self, hours: float) -> list[str]:
        now = self.source.now()
        current = (await self.source.get("/api/alarms"))["alarms"]
        lines = [self._alarm(a, now) for a in current]
        try:
            past = await self.source.get("/api/alarms/history", start=now - 3600 * _hours(hours), end=now, limit=60)
        except Unavailable as err:
            return lines + [f"Earlier alarms can't be read: {err}"]
        listed = {a["id"] for a in current}
        lines += [self._alarm(a, now) for a in past if a["id"] not in listed]
        return lines or [self.ledger.add(f"No basic alarm is active, and none was in the last {hours:g} hours")]

    def _alarm(self, a: dict, now: float) -> str:
        state = "ACTIVE" if a["cleared_at"] is None else f"cleared {_ago(now - a['cleared_at'])}"
        held = ", held because its data is lost" if a.get("no_data") else ""
        value = f", value then {a['value']:.2f}" if a["value"] is not None and a["point"] else ""
        limit = f", limit {a['limit']:g}" if a["limit"] is not None else ""
        text = f"{a['severity']} alarm {a['rule']} ({a['description']}): {state}{held}, raised {_ago(now - a['raised_at'])}{value}{limit}"
        return self.ledger.add(text, a["value"], a["limit"])

    async def detector(self, hours: float) -> list[str]:
        """The detector also guesses which fault an alert looks like. That guess
        is left out on purpose: the troubleshooter must reach its own answer, or
        the score would only measure the detector again."""
        now, d = self.source.now(), await self.source.get("/api/detector")
        far = "" if d["distance"] is None else f", distance {d['distance']} with an alert limit of {d['limit']}"
        lines = [self.ledger.add(f"Vector-based alerts, state: {d['state']}{' (' + d['why'] + ')' if d['why'] else ''}{far}", d["distance"], d["limit"])]
        try:
            alerts = await self.source.get("/api/detector/history", start=now - 3600 * _hours(hours), end=now, limit=20)
        except Unavailable as err:
            return lines + [f"Earlier alerts can't be read: {err}"]
        known = {a["id"] for a in alerts}
        for a in [a for a in d["alerts"] if a["id"] not in known] + alerts:
            state = "ACTIVE" if a["cleared_at"] is None else f"cleared {_ago(now - a['cleared_at'])}"
            parts = [f"{r['point']} was {_round(r['point'], r['value'])}, similar healthy minutes {_round(r['point'], r['normal'])}" for r in a["readings"]]
            numbers = [x for r in a["readings"] for x in (r["value"], r["normal"], r["difference"])]
            lines.append(self.ledger.add(f"Vector-based alert, {state}, raised {_ago(now - a['raised_at'])}. When it was raised: " + "; ".join(parts), *numbers))
        if not alerts and not d["alerts"]:
            lines.append(self.ledger.add(f"No vector-based alert was raised in the last {hours:g} hours"))
        return lines

    async def equipment(self, names: list[str]) -> list[str]:
        _known(names, EQUIPMENT)
        lines = []
        for name in names:
            e = EQUIPMENT[name]
            for what, facts in (("is", [e["is"]]), ("gets", e["gets"]), ("feeds", e["feeds"]),
                                ("control", e["controlled_by"]), ("design", e["design"])):  # fmt: skip
                lines += [self.ledger.add(f"{name} {what}: {f}") for f in facts]
        return lines

    async def control_logic(self) -> list[str]:
        logic = await self.source.get("/api/logic")
        lines = [] if logic["quality"] == GOOD else ["This is old: the controller is not answering."]
        for id, o in logic["outputs"].items():
            text, numbers = f"{id} is asked to be {_show(id, o['value'])}, mode {o['mode']}", [_number(o["value"])]
            if o["why"]:
                text += f" ({o['why']})"
            if o["loop"] and o["mode"] in ("loop", "override"):
                loop = o["loop"]
                text += f". It holds {' and '.join(loop['inputs'])}, now {loop['measurement']:.1f}, at {loop['setpoint']:.1f}. Output limits {loop['low']:g} to {loop['high']:g}"
                numbers += [loop["measurement"], loop["setpoint"], loop["low"], loop["high"]]
            if waiting := [c["name"] for c in o["conditions"] if not c["ok"]] if id != "CH-1.CHWS_SP" else []:
                text += ". Not met: " + ", ".join(waiting)
            lines.append(self.ledger.add(text, *numbers))
        return lines

    async def past_incidents(self, description: str) -> list[str]:
        if not 3 <= len(description) <= 500:
            raise BadRequest("description must have 3 to 500 characters")
        found = await self.source.get("/api/incidents/search", text=description, limit=3)
        lines = [] if found["seen_before"] else ["Nothing in the record is much like that. The nearest, for what they are worth:"]
        for i in found["incidents"]:
            alarms = ", ".join(i["alarms"]) or "none"
            text = (f"Past incident {i['id']} (made up for this lab), {i['when']}, {i['where']}: {i['title']}. Alarms: {alarms}. "
                    f"Seen: {i['saw']} Found: {i['notes']} Fix: {i['fix']}")  # fmt: skip
            lines.append(self.ledger.add(text, past=True))
        return lines

    async def usual_values(self) -> list[str]:
        now = self.source.now()
        found = {}
        for i in range(0, len(FEATURES), MAX_POINTS):
            ids = FEATURES[i : i + MAX_POINTS]
            reply = await self.source.get("/api/history", point=ids, start=now - 600, end=now, max_points=600)
            found |= reply["points"]
        recent = {id: [r[1] for r in rows if r[1] is not None] for id, rows in found.items()}
        average = {id: sum(v) / len(v) for id, v in recent.items() if v}
        if missing := [id for id in DRIVERS if id not in average]:
            return [self.ledger.add(f"Can't compare: no good readings from {', '.join(missing)} in the last 10 minutes, and IT load and outdoor temperature decide what is usual")]
        usual, spread, gap = healthy({id: average[id] for id in DRIVERS})
        lines = [
            f"Compared with the {NEAREST} healthy minutes closest in IT load and outdoor temperature. "
            f"They lie on average {gap[0]:.0f} kW (A), {gap[1]:.0f} kW (B) and {gap[2]:.0f} °F away."
        ]
        for i, id in enumerate(FEATURES):
            if id in DRIVERS:
                continue
            if id not in average:
                lines.append(self.ledger.add(f"{id}: no good readings in the last 10 minutes. Usual {_show(id, usual[i])}", usual[i]))
                continue
            off = average[id] - usual[i]
            text = f"{id}: {_show(id, average[id])}, usual {_round(id, usual[i])}, difference {'+' if off > 0 else ''}{_round(id, off)}, spread {spread[i]:.3g}"
            lines.append(self.ledger.add(text, average[id], usual[i], off, spread[i]))
        return lines


_model: Model | None = None


def healthy(drivers: dict[str, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """What each sensor read in the detector's healthy library at this load and
    weather: a straight line fitted to the closest minutes. Also how far the
    minutes scatter around that line, and how far away they are."""
    global _model
    _model = _model or Model.load()
    rows = _model.library * _model.scale + _model.centre
    columns = [FEATURES.index(id) for id in DRIVERS]
    here = np.array([drivers[id] for id in DRIVERS])
    away = rows[:, columns] - here
    closest = np.argsort(((away / rows[:, columns].std(axis=0)) ** 2).sum(axis=1))[:NEAREST]
    x = np.column_stack([np.ones(NEAREST), away[closest]])
    fit, *_ = np.linalg.lstsq(x, rows[closest], rcond=None)
    left_over = rows[closest] - x @ fit
    return fit[0], left_over.std(axis=0), np.abs(away[closest]).mean(axis=0)


# --- Small helpers


def _known(names: list[str], known: dict) -> None:
    if unknown := [n for n in names if n not in known]:
        raise BadRequest(f"No such name: {', '.join(map(str, unknown))}. There are: {', '.join(known)}")


def _hours(hours: float) -> float:
    if not 0 < hours <= MAX_HOURS:
        raise BadRequest(f"hours must be above 0 and at most {MAX_HOURS}")
    return hours


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _round(id: str, value: float) -> str:
    digits = 2 if POINTS[id].units == "inH2O" else 1
    return f"{round(value, digits) + 0.0:.{digits}f}"  # + 0.0 turns -0.0 into 0.0


def _show(id: str, value, on_off: bool = True) -> str:
    p = POINTS[id]
    if p.is_binary and on_off:
        return "on" if value else "off"
    units = UNITS[p.units][1] if p.units else ""
    return f"{_round(id, value)}{'' if units == '%' else ' '}{units}".rstrip()


def _ago(seconds: float) -> str:
    return f"{seconds:.0f} s ago" if seconds < 90 else f"{seconds / 60:.0f} min ago"
