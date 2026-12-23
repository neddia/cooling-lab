"""The software PLC. Once a second, on a fixed beat:

    1. read the input image (BACnet polling keeps it fresh)
    2. run the logic
    3. write the outputs over BACnet
    4. publish everything over OPC UA
"""

import asyncio
import logging
import os
import time

from services.common.bacnet import (
    FIELD_NETWORK,
    PRIORITY_NORMAL,
    PRIORITY_SAFETY,
    address_in,
    build_app,
    device_object,
    network_port,
)
from services.devices.main import make_object
from services.common.points import load
from services.common.sample import GOOD, Sample
from services.controller.bacnet_io import BacnetIO, level_value
from services.controller.logic import Output, PlantControl, Result
from services.controller.modbus_io import ModbusIO
from services.controller.opcua_server import OpcUaServer

log = logging.getLogger("controller")
SCAN_S = 1.0


def report_changes(was: dict, result: Result) -> None:
    """Log every safety action and status change once, as it happens."""
    now = {id: o.why for id, o in result.outputs.items()}
    now |= {id: v for id, v in result.status.items() if isinstance(v, bool)}
    for id, value in now.items():
        if was and was[id] != value:
            log.info("%s: %s", id, "normal control" if value == "" else value)
    was.update(now)


def report_optimizer(was: str | None, now: str) -> str:
    if was != now:
        log.info("optimizer: %s", now or "choosing the setpoints")
    return now


async def main() -> None:
    devices, own_points = load()
    # The optimizer's switch is a BACnet object of our own, so an operator can
    # turn it on like any other command. It is off after a restart.
    switch = make_object(next(p for p in own_points if p.id == "CTRL.OPT_EN"))
    app = build_app(
        device_object("CONTROLLER", 1000, "Cooling controller (software PLC)"),
        network_port(address_in(os.environ["FIELD_NET"]), FIELD_NETWORK),
        switch,
    )
    io = BacnetIO(app, {n: d for n, d in devices.items() if d.is_bacnet})
    meters = ModbusIO(devices["METERS"], os.environ["METERS_HOST"])
    opcua = OpcUaServer([p for d in devices.values() for p in d.points] + own_points)
    await opcua.start()

    control = PlantControl()
    heartbeat, scan_ms, was, optimizer_was = 0, 0.0, {}, None

    async def write_outputs(outputs: dict[str, Output]) -> None:
        # A safety action writes at a stronger priority and releases it after.
        # Normal logic stays underneath, and an operator at 8 sits between.
        for id, out in outputs.items():
            await io.write(id, out.value if out.safety else None, PRIORITY_SAFETY)
            if not out.safety:
                await io.write(id, out.value, PRIORITY_NORMAL)

    writers: dict[str, asyncio.Task] = {}
    async with asyncio.TaskGroup() as tasks:
        for d in io.devices.values():
            tasks.create_task(io.poll_forever(d))
        tasks.create_task(meters.poll_forever())

        next_scan = time.monotonic() + 3  # give the first poll a moment
        while True:
            await asyncio.sleep(max(0.0, next_scan - time.monotonic()))
            next_scan = max(next_scan + SCAN_S, time.monotonic())
            started = time.monotonic()

            def read(id: str) -> Sample:
                return (meters if id in meters.image else io).read(id)

            control.optimizer.enabled = switch.presentValue == 1
            result = control.scan(read, io.overrides(), SCAN_S)
            report_changes(was, result)
            optimizer_was = report_optimizer(optimizer_was, control.optimizer.why)
            # Writing must never delay the scan, so it runs on the side. Each
            # device has its own writer, so a dead one can't hold up the others.
            for name in io.devices:
                mine = {id: o for id, o in result.outputs.items() if id.startswith(name + ".")}
                if mine and (name not in writers or writers[name].done()):
                    writers[name] = tasks.create_task(write_outputs(mine))

            for id in io.image:
                await opcua.publish(id, io.read(id))
            for id, array in io.arrays.items():
                await opcua.publish_array(id, array.aged())
            for id in meters.image:
                await opcua.publish(id, meters.read(id))
            await opcua.publish_logic(result.explained)
            heartbeat += 1
            levels = [level_value(slot) for slot in switch.priorityArray]
            await opcua.publish_array("CTRL.OPT_EN", Sample(levels, GOOD, time.time()))
            own = result.status | {"CTRL.OPT_EN": control.optimizer.enabled, "CTRL.HEARTBEAT": heartbeat, "CTRL.SCAN_MS": scan_ms}
            for id, value in own.items():
                await opcua.publish(id, Sample(value, GOOD, time.time()))
            scan_ms = (time.monotonic() - started) * 1000


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    asyncio.run(main())
