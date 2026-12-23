"""The way in for the fault buttons, and for nothing else.

The browser calls this service directly. The site server, with its alarms and
its detector, is not on this network and is never told what was broken.
Sensor values are not passed on, so the screen can't take a shortcut.
"""

import os

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

SCREEN_PORTS = [os.environ.get("WEB_PORT", "8080"), "5173"]  # 5173: `npm run dev`

app = FastAPI(title="Fault panel")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in SCREEN_PORTS],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["content-type"],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


async def ask_simulator(method: str, **args) -> dict:
    try:
        async with httpx.AsyncClient(base_url=os.environ["PHYSICS_URL"], timeout=3) as link:
            reply = await link.request(method, "/faults", **args)
    except httpx.HTTPError as err:
        raise HTTPException(503, "The simulator is not answering") from err
    if reply.is_error:
        raise HTTPException(reply.status_code, reply.json()["detail"])
    return reply.json()


@app.get("/faults")
async def faults() -> dict:
    return await ask_simulator("GET")


@app.post("/faults")
async def start(new: dict) -> dict:
    return await ask_simulator("POST", json=new)


@app.delete("/faults")
async def clear(id: str | None = None) -> dict:
    return await ask_simulator("DELETE", params={"id": id} if id else {})
