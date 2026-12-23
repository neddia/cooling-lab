"""The Modbus TCP gateway with the power meters behind it.

    python -m services.devices.meters

Modbus is much simpler than BACnet: no names, no units, no discovery. A client
must already know that meter 1, input registers 0 and 1, hold chiller kW as a
32-bit float. That knowledge lives in contracts/points.yaml.
"""

import asyncio
import logging
import os

import httpx
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.constants import ExcCodes
from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

from services.common.points import Point, load
from services.devices.sensing import measure

log = logging.getLogger("meters")
FLOAT32 = AsyncModbusTcpClient.DATATYPE.FLOAT32


def build_server(points: tuple[Point, ...], latest: dict[str, float | None], port: int = 502, offline=lambda: False):
    """`latest` holds the current kW of each point. None: the meter can't measure."""

    def meter(unit: int) -> SimDevice:
        mine = [p for p in points if p.meter == unit]

        async def on_read(function, start, address, count, registers, set_values):
            while offline():
                await asyncio.sleep(1)  # no answer at all: the client gives up waiting
            for p in mine:
                if latest[p.id] is None:
                    return ExcCodes.DEVICE_FAILURE  # say so, don't repeat old numbers
                at = p.register - start
                registers[at : at + 2] = AsyncModbusTcpClient.convert_to_registers(latest[p.id], FLOAT32)

        return SimDevice(
            id=unit,
            simdata=[SimData(p.register, values=0.0, datatype=DataType.FLOAT32, readonly=True) for p in mine],
            action=on_read,
        )

    units = sorted({p.meter for p in points})
    return ModbusTcpServer([meter(u) for u in units], address=("0.0.0.0", port))


async def main() -> None:
    points = load()[0]["METERS"].points
    latest: dict[str, float | None] = {p.id: None for p in points}
    broken = {"offline": False}
    server = build_server(points, latest, offline=lambda: broken["offline"])
    await server.serve_forever(background=True)
    log.info("%d meters on Modbus TCP port 502", len(points))

    up = False
    async with httpx.AsyncClient(base_url=os.environ["PHYSICS_URL"], timeout=2) as link:
        while True:
            try:
                truth = (await link.get("/sensors")).raise_for_status().json()
                broken = (await link.get("/device/METERS")).raise_for_status().json()
                for p in points:
                    latest[p.id] = max(0.0, measure(p, truth[p.id]))
                if not up:
                    log.info("physics link up")
                up = True
            except httpx.HTTPError as err:
                latest.update(dict.fromkeys(latest))  # every value back to None
                if up:
                    log.warning("physics link lost: %r", err)
                up = False
            await asyncio.sleep(1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())
