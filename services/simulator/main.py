"""Runs the physics and serves the private "physics link" on port 9000.

Only the simulated devices may use this link. Docker enforces that: the
simulator sits on a network that only the devices join.
"""

import asyncio
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from services.simulator.faults import KINDS
from services.simulator.physics import Plant

plant = Plant()
STEP_S = 0.5
speed = 1.0  # simulated seconds per real second


async def run() -> None:
    last = time.monotonic()
    while True:
        await asyncio.sleep(STEP_S)
        now = time.monotonic()
        behind = min(now - last, 10.0) * speed  # after a long pause, don't race to catch up
        last = now
        while behind > 0:
            plant.step(min(behind, STEP_S))
            behind -= STEP_S


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(run())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)


@app.get("/sensors")
def sensors() -> dict:
    return plant.sensors()


@app.put("/actuators")
def actuators(commands: dict) -> dict:
    """What the devices are driving their equipment to."""
    plant.drive(commands)
    return {"ok": True}


HOLDS = {"load_a": ("it_kw_a", 0, 200), "load_b": ("it_kw_b", 0, 200), "outdoor": ("outdoor_hold_f", 0, 115)}


@app.put("/world")
def world(changes: dict) -> dict:
    """For experiments. Hold a zone's IT load (kW) or the outdoor temperature
    (F) at a number, or null to follow the daily pattern. Set the speed, 1 to 60."""
    global speed
    for name, (attribute, low, high) in HOLDS.items():
        if name in changes:
            value = changes[name]
            setattr(plant, attribute, None if value is None else max(low, min(high, float(value))))
    if changes.get("speed") is not None:
        speed = max(1.0, min(60.0, float(changes["speed"])))
    hour, minute = divmod(int(plant.clock_s // 60) % 1440, 60)
    return {"speed": speed, "simulated_time": f"{hour:02}:{minute:02}"} | {
        name: "daily pattern" if getattr(plant, a) is None else getattr(plant, a)
        for name, (a, _, _) in HOLDS.items()
    }


# --- Faults. Only the devices and the fault panel can reach these.


@app.get("/device/{name}")
def device(name: str) -> dict:
    """What is wrong with a device itself, not with what it measures."""
    return plant.faults.device(name, plant.clock_s)


class NewFault(BaseModel):
    kind: str
    target: str
    severity: float = Field(1.0, gt=0, le=1)
    over_min: float = Field(30.0, ge=0, le=1440)  # simulated minutes. Only slow faults use it.


@app.get("/faults")
def faults() -> dict:
    kinds = [{"kind": k} | vars(v) for k, v in KINDS.items()]
    return {"speed": speed, "kinds": kinds} | plant.faults.report(plant.clock_s)


@app.post("/faults")
def start_fault(new: NewFault) -> dict:
    if new.kind not in KINDS or new.target not in KINDS[new.kind].targets:
        raise HTTPException(422, "No such fault, or it can't happen to that target")
    plant.start_fault(new.kind, new.target, new.severity, new.over_min)
    return faults()


@app.delete("/faults")
def clear_faults(id: str | None = None) -> dict:
    """Clear one fault by id, or all of them."""
    found = [f for f in plant.faults.active.values() if id in (None, f.id)]
    if id and not found:
        raise HTTPException(404, "That fault is not active")
    for f in found:
        plant.faults.clear(f.kind, f.target)
    return faults()
