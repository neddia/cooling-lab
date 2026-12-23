"""A tiny BACnet client: write one command, then show its priority array.

    python -m services.devices.override CRAH-1.CHWV_CMD 10 [priority]
    python -m services.devices.override CRAH-1.CHWV_CMD release [priority]
"""

import asyncio
import os
import sys

from bacpypes3.primitivedata import Null, ObjectIdentifier

from services.common.bacnet import (
    FIELD_NETWORK, PRIORITY_NORMAL, PRIORITY_OPERATOR, PRIORITY_SAFETY,
    address_in, build_app, device_object, network_port,
)
from services.common.points import Device, load

USED_BY = {PRIORITY_SAFETY: "safety", PRIORITY_OPERATOR: "operator", PRIORITY_NORMAL: "normal logic"}


async def main(id: str, value: str, priority: str = str(PRIORITY_OPERATOR)) -> None:
    devices, own = load()
    controller = Device("CTRL", 1000, "The controller", tuple(own))
    device = (devices | {"CTRL": controller})[id.split(".")[0]]
    point = next(p for p in device.points if p.id == id and p.is_output)
    app = build_app(
        device_object("OVERRIDE-TOOL", 1999, "Command line tool"),
        network_port(address_in(os.environ["FIELD_NET"]), FIELD_NETWORK),
    )
    found = await app.who_is(device.instance, device.instance, timeout=3)
    if not found:
        sys.exit(f"{device.name} did not answer")
    address, object_id = found[0].pduSource, ObjectIdentifier(point.object)
    new = Null(()) if value == "release" else value if point.is_binary else float(value)
    error = await app.write_property(address, object_id, "present-value", new, priority=int(priority))
    if error:
        sys.exit(f"write refused: {error}")
    slots = await app.read_property(address, object_id, "priority-array")
    print(f"{id} is now", await app.read_property(address, object_id, "present-value"))
    for n, slot in enumerate(slots, 1):
        text = "empty" if slot.null is not None else getattr(slot, slot._choice)
        print(f"  {n:2} {text!s:>8}  {USED_BY.get(n, '')}")
    app.close()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
