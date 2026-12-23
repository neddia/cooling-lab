"""The site server. Reads the controller over OPC UA once a second, checks the
alarms, saves history, and pushes everything to the screen over a WebSocket.

It has no connection to the simulator or to the BACnet network.
"""

import asyncio
import json
import logging
import math
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import asyncpg
from asyncua import Client, ua
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from services.common.points import UNITS, load
from services.common.sample import BAD, GOOD, NO_DATA, STALE, Sample
from services.incidents.search import IncidentSearch, current, situation
from services.site.alarms import AlarmEngine, describe, load_rules
from services.site.detect import LiveDetector
from services.site.history import History

log = logging.getLogger("site")
devices, own_points = load()
POINTS = [p for d in devices.values() for p in d.points] + own_points
WEB = Path(__file__).parents[2] / "web" / "dist"

latest: dict[str, Sample] = {p.id: NO_DATA for p in POINTS}
# The 16 priority levels behind each command, by point id
arrays: dict[str, Sample] = {p.id: NO_DATA for p in POINTS if p.is_output}
logic: Sample = NO_DATA  # why each output is what it is
link_up = False
engine = AlarmEngine(load_rules())
history = History(os.environ.get("DATABASE_URL", ""), engine)
detector = LiveDetector(history)
incidents = IncidentSearch(history)


def to_sample(dv: ua.DataValue) -> Sample:
    code = dv.StatusCode or ua.StatusCode(ua.StatusCodes.Good)
    # The top two bits of an OPC UA status say good, uncertain or bad
    quality = {0: GOOD, 1: STALE}.get(code.value >> 30, BAD)
    ts = dv.SourceTimestamp.timestamp() if dv.SourceTimestamp else 0.0
    return Sample(dv.Value.Value if dv.Value and ts else None, quality, ts)


def to_levels(dv: ua.DataValue) -> Sample:
    """The same for a priority array. NaN on the wire means an empty level."""
    s = to_sample(dv)
    levels = None if s.value is None else [None if math.isnan(v) else v for v in s.value]
    return Sample(levels, s.quality, s.ts)


async def read_controller() -> None:
    """Keep reading. If the link drops, old samples age into 'stale'."""
    global link_up, logic
    while True:
        try:
            async with Client(os.environ["OPCUA_URL"], timeout=3) as client:
                ids = list(latest) + [f"{id}.PriorityArray" for id in arrays] + ["CTRL.LOGIC"]
                nodes = [client.get_node(ua.NodeId(id, 2)) for id in ids]
                link_up = True
                log.info("connected to the controller")
                while True:
                    async with asyncio.timeout(4):
                        reply = await client.read_attributes(nodes)
                    for id, dv in zip(latest, reply):
                        latest[id] = to_sample(dv)
                    for id, dv in zip(arrays, reply[len(latest):]):
                        arrays[id] = to_levels(dv)
                    logic = to_sample(reply[-1])
                    await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # any failure here means "no link": say so, retry
            if link_up:
                log.warning("lost the controller: %r", err)
            link_up = False
        await asyncio.sleep(2)


async def check_and_record() -> None:
    """Runs even with no controller and no database: that is when it matters."""
    while True:
        now = time.time()
        samples = {id: s.aged(now) for id, s in latest.items()}
        history.recorder.add(samples)
        detector.add(samples, now)
        engine.scan(samples | {"SITE.RECORDING": Sample(history.up, GOOD, now)}, now)
        await asyncio.sleep(1)


def snapshot() -> dict:
    now = time.time()
    points = {}
    for id, sample in latest.items():
        s = sample.aged(now)
        points[id] = {"value": s.value, "quality": s.quality, "ts": s.ts or None}
    return {"type": "snapshot", "ts": now, "controller_link": link_up, "points": points}


def priority_arrays() -> dict:
    now = time.time()
    aged = {id: s.aged(now) for id, s in arrays.items()}
    return {
        "type": "priority_arrays",
        "ts": now,
        "arrays": {id: {"levels": s.value, "quality": s.quality, "ts": s.ts or None} for id, s in aged.items()},
    }


def logic_message() -> dict:
    s = logic.aged()
    outputs = json.loads(s.value) if s.value else {}
    return {"type": "logic", "ts": s.ts or None, "quality": s.quality, "outputs": outputs}


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(job()) for job in (read_controller, check_and_record, history.run, detector.run, incidents.run)]
        yield
        for task in tasks:
            task.cancel()
    if history.up:  # save the last second before we go
        try:
            async with asyncio.timeout(3):
                await history.flush()
        except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as err:
            log.warning("could not save the last readings: %r", err)


app = FastAPI(title="Cooling Lab site server", lifespan=lifespan)


@app.get("/api/points")
def points() -> list[dict]:
    """What each point is and where it comes from. The screen loads this once."""
    return [
        {
            "id": p.id,
            "description": p.description,
            "units": UNITS[p.units][1] if p.units else None,
            "device": p.device,
            "device_instance": devices[p.device].instance if p.device else None,
            "bacnet_object": p.object,
            "protocol": devices[p.device].protocol if p.device else None,
            "source": devices[p.device].source(p) if p.device else "made by the controller",
            "default": (p.default == "active" if p.is_binary else p.default) if p.is_output else None,
            "opcua_node": f"ns=2;s={p.id}",
        }
        for p in POINTS
    ]


@app.get("/api/config")
def config() -> dict:
    """Where the browser finds the fault buttons, which this server can't reach
    itself, and the troubleshooter."""
    return {"fault_panel_port": int(os.environ.get("FAULT_PORT", "8090")), "ask_port": int(os.environ.get("ASK_PORT", "8070"))}


@app.get("/api/snapshot")
def one_snapshot() -> dict:
    return snapshot()


async def from_database(query):
    if not history.up:
        query.close()
        raise HTTPException(503, "The database is unreachable")
    try:
        return await query
    except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as err:
        raise HTTPException(503, "The database is unreachable") from err


def period(start: float | None, end: float | None, default_s: float) -> tuple[float, float]:
    end = time.time() if end is None else end
    start = end - default_s if start is None else start
    if not 0 <= start < end < 1e11:
        raise HTTPException(422, "start and end are Unix seconds, and start must come first")
    return start, end


@app.get("/api/history")
async def trends(
    point: Annotated[list[str], Query(max_length=12)],
    start: float | None = None,
    end: float | None = None,
    max_points: Annotated[int, Query(ge=10, le=5000)] = 600,
) -> dict:
    """Trends for one or more points. The default is the last 30 minutes."""
    if unknown := [id for id in point if id not in latest]:
        raise HTTPException(404, f"No such point: {', '.join(unknown)}")
    start, end = period(start, end, 1800)
    found = {id: await from_database(history.trend(id, start, end, max_points)) for id in point}
    return {
        "start": start,
        "end": end,
        "bucket_s": found[point[0]]["bucket_s"],
        "points": {id: t["rows"] for id, t in found.items()},
    }


@app.get("/api/alarms")
def alarms_now() -> dict:
    return engine.message()


@app.get("/api/alarms/rules")
def alarm_rules() -> list[dict]:
    return [vars(r) | {"equipment": r.equipment} for r in engine.rules.values()]


@app.get("/api/alarms/history")
async def alarms_past(
    start: float | None = None,
    end: float | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[dict]:
    """Every alarm that was active in the period. The default is the last day."""
    start, end = period(start, end, 86_400)
    past = await from_database(history.past_alarms(start, end, limit))
    # A rule that has since been removed can no longer be described
    return [describe(a, engine.rules[a.rule]) for a in past if a.rule in engine.rules]


@app.post("/api/alarms/{alarm_id}/ack")
def acknowledge(alarm_id: str) -> dict:
    if not engine.acknowledge(alarm_id, time.time()):
        raise HTTPException(404, "No such alarm is waiting to be acknowledged")
    return engine.message()


@app.get("/api/detector")
def one_detector() -> dict:
    return detector.message()


@app.get("/api/detector/history")
async def alerts_past(
    start: float | None = None,
    end: float | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[dict]:
    """Every detector alert that was active in the period. The default is the last day."""
    start, end = period(start, end, 86_400)
    return await from_database(detector.past_alerts(start, end, limit))


async def past_incidents(text: str, alarms: list[dict], limit: int) -> dict:
    if not incidents.ready:
        raise HTTPException(503, "The record of past incidents isn't loaded")
    return await from_database(incidents.find(text, alarms, limit))


@app.get("/api/incidents/search")
async def search_incidents(
    text: Annotated[str, Query(min_length=3, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=10)] = 3,
) -> dict:
    """The past incidents most like a description. The record is made up."""
    return await past_incidents(text, [], limit)


@app.get("/api/incidents/now")
async def incidents_like_now(limit: Annotated[int, Query(ge=1, le=10)] = 3) -> dict:
    """The same for the alarms and the detector's alert of this moment."""
    alarms = current(engine.message()["alarms"], time.time())
    text = situation(alarms, detector.message()["alerts"])
    if not text:
        return {"text": "", "made_up": True, "seen_before": False, "incidents": []}
    return await past_incidents(text, alarms, limit)


@app.get("/api/priority-arrays")
def one_priority_arrays() -> dict:
    return priority_arrays()


@app.get("/api/logic")
def one_logic() -> dict:
    return logic_message()


@app.websocket("/ws")
async def ws(socket: WebSocket) -> None:
    await socket.accept()
    seen = None
    try:
        while True:
            if seen != engine.version:
                seen = engine.version
                await socket.send_json(engine.message())
            await socket.send_json(snapshot())
            await socket.send_json(priority_arrays())
            await socket.send_json(logic_message())
            await socket.send_json(detector.message())
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError):
        pass


if WEB.exists():
    app.mount("/", StaticFiles(directory=WEB, html=True))
