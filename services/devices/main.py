"""One simulated BACnet device. Run one container per device:

    python -m services.devices.main CRAH-1

Every second it reads its sensors over the physics link, and drives its
actuators with whatever value is winning in each priority array.
"""

import asyncio
import logging
import os
import sys

import httpx
from bacpypes3.errors import PropertyError
from bacpypes3.local.analog import AnalogInputObject, AnalogOutputObject
from bacpypes3.local.binary import BinaryInputObject, BinaryOutputObject

from services.common.bacnet import (
    FIELD_NETWORK,
    address_in,
    build_app,
    device_object,
    network_port,
)
from services.common.points import UNITS, Point, load
from services.devices.sensing import measure

log = logging.getLogger("device")


class ReadOnly:
    """Refuses every write that arrives over BACnet. The device's own code sets
    attributes directly, which doesn't come through here."""

    async def write_property(self, attr, value, index=None, priority=None):
        raise PropertyError(errorCode="writeAccessDenied")


class AnalogSensor(ReadOnly, AnalogInputObject):
    pass


class BinarySensor(ReadOnly, BinaryInputObject):
    pass


CLASSES = {
    "analog-input": AnalogSensor,
    "analog-output": AnalogOutputObject,
    "binary-input": BinarySensor,
    "binary-output": BinaryOutputObject,
}
OK_FLAGS, FAULT_FLAGS = [0, 0, 0, 0], [0, 1, 0, 0]  # in-alarm, fault, overridden, out-of-service


def make_object(point: Point):
    kind, instance = point.object.split(",")
    args = dict(
        objectIdentifier=(kind, int(instance)),
        objectName=point.id,
        description=point.description,
        statusFlags=OK_FLAGS,
        eventState="normal",
        outOfService=False,
        reliability="no-fault-detected",
    )
    if point.is_binary:
        args["presentValue"] = point.default or "inactive"
        args["polarity"] = "normal"
    else:
        args["presentValue"] = float(point.default or 0.0)
        args["units"] = UNITS[point.units][0]
        args["covIncrement"] = point.cov
    if point.is_output:
        args["relinquishDefault"] = args["presentValue"]
    return CLASSES[kind](**args)


def unplug_when(app, offline) -> None:
    """While offline() is true, the device neither hears nor sends anything."""
    hear, send = app.indication, app.request

    async def indication(apdu):
        if not offline():
            await hear(apdu)

    def request(apdu):
        if not offline():
            return send(apdu)
        nothing = asyncio.get_running_loop().create_future()
        nothing.set_result(None)
        return nothing

    app.indication, app.request = indication, request


def set_fault(objects: dict, faulty: bool) -> None:
    """A device that can't read its sensors must say so, not repeat old numbers."""
    for obj in objects.values():
        obj.statusFlags = FAULT_FLAGS if faulty else OK_FLAGS
        obj.reliability = "communication-failure" if faulty else "no-fault-detected"


async def main(name: str) -> None:
    device = load()[0][name]
    points = {p.id: p for p in device.points}
    objects = {p.id: make_object(p) for p in device.points}
    set_fault(objects, True)  # until the first real reading arrives

    address = address_in(os.environ["FIELD_NET"])
    app = build_app(
        device_object(name, device.instance, device.description),
        network_port(address, FIELD_NETWORK),
        *objects.values(),
    )
    app.i_am()  # announce ourselves, as a real device does at power-up
    log.info("%s is BACnet device %d at %s", name, device.instance, address)

    broken = {"offline": False, "frozen": {}}
    unplug_when(app, lambda: broken["offline"])
    faulty = True
    async with httpx.AsyncClient(base_url=os.environ["PHYSICS_URL"], timeout=2) as link:
        while True:
            try:
                commands = {
                    id: (obj.presentValue == 1 if points[id].is_binary else float(obj.presentValue))
                    for id, obj in objects.items()
                    if points[id].is_output
                }
                if commands:
                    (await link.put("/actuators", json=commands)).raise_for_status()
                truth = (await link.get("/sensors")).raise_for_status().json()
                broken = (await link.get(f"/device/{name}")).raise_for_status().json()
                for id, obj in objects.items():
                    if points[id].is_output:
                        continue
                    if points[id].is_binary:
                        obj.presentValue = "active" if truth[id] else "inactive"
                    else:
                        obj.presentValue = measure(points[id], truth[id], broken["frozen"])
                if faulty:
                    faulty = False
                    set_fault(objects, False)
                    log.info("physics link up")
            except httpx.HTTPError as err:
                if not faulty:
                    faulty = True
                    set_fault(objects, True)
                    log.warning("physics link lost: %r", err)
            await asyncio.sleep(1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main(sys.argv[1]))
