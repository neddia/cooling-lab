"""The controller's BACnet side: finds devices, polls them, writes commands.

Each device has its own polling task, so a dead device can't hold up the
control scan or the other devices.
"""

import asyncio
import logging
import time

from bacpypes3.apdu import ErrorRejectAbortNack
from bacpypes3.primitivedata import Null, ObjectIdentifier

from services.common.bacnet import PRIORITY_NORMAL, PRIORITY_SAFETY
from services.common.points import Device
from services.common.sample import BAD, GOOD, NO_DATA, Sample

log = logging.getLogger("bacnet")
POLL_S = 1.0
FAULT_BIT = 1  # status-flags: in-alarm, fault, overridden, out-of-service


def level_value(slot) -> float | None:
    """One level of a priority array, as a number (on/off is 1/0)."""
    return None if slot.null is not None else float(getattr(slot, slot._choice))


class BacnetIO:
    def __init__(self, app, devices: dict[str, Device]):
        self.app = app
        self.devices = devices
        self.addresses = {}
        # The input image: the latest reading of every point
        self.image: dict[str, Sample] = {
            p.id: NO_DATA for d in devices.values() for p in d.points
        }
        # The 16 priority levels behind each command. None is an empty level.
        self.arrays: dict[str, Sample] = {
            p.id: NO_DATA for d in devices.values() for p in d.points if p.is_output
        }
        self._written: dict[tuple[str, int], tuple[float | bool | None, float]] = {}

    def read(self, id: str) -> Sample:
        return self.image[id].aged()

    def overrides(self) -> dict[str, float]:
        """Commands that someone stronger than our normal logic is driving.
        Our own safety actions don't count."""
        found = {}
        for id, array in self.arrays.items():
            array = array.aged()
            if array.quality != GOOD:
                continue
            for level, value in enumerate(array.value[: PRIORITY_NORMAL - 1], 1):
                if value is not None and level != PRIORITY_SAFETY:
                    found[id] = value
                    break
        return found

    async def poll_forever(self, device: Device) -> None:
        failures = 0
        while True:
            started = time.monotonic()
            try:
                await asyncio.wait_for(self._poll(device), timeout=4)
                if failures:
                    log.info("%s is answering again", device.name)
                failures = 0
            except (asyncio.TimeoutError, ErrorRejectAbortNack, OSError, RuntimeError) as err:
                failures += 1
                if failures == 1:
                    log.warning("%s: no answer (%r)", device.name, err)
                if failures % 3 == 0:  # it may be back at a new address
                    self.addresses.pop(device.name, None)
            await asyncio.sleep(max(0.1, POLL_S - (time.monotonic() - started)))

    async def _poll(self, device: Device) -> None:
        if device.name not in self.addresses:
            found = await self.app.who_is(device.instance, device.instance, timeout=2)
            if not found:
                raise RuntimeError("Who-Is got no I-Am")
            self.addresses[device.name] = found[0].pduSource
            log.info("found %s at %s", device.name, found[0].pduSource)

        # One ReadPropertyMultiple request fetches every point of the device
        wanted = [
            (
                ObjectIdentifier(p.object),
                ["present-value", "status-flags"] + (["priority-array"] if p.is_output else []),
            )
            for p in device.points
        ]
        reply = await self.app.read_property_multiple(self.addresses[device.name], wanted)
        if reply is None:
            raise RuntimeError("bad reply")
        if isinstance(reply, ErrorRejectAbortNack):
            raise reply
        now = time.time()

        values: dict[str, dict[str, object]] = {}
        for object_id, prop, _, value in reply:
            values.setdefault(str(object_id), {})[str(prop)] = value
        for p in device.points:
            got = values.get(str(ObjectIdentifier(p.object)), {})
            try:
                raw, flags = got["present-value"], got["status-flags"]
                value = bool(int(raw)) if p.is_binary else float(raw)
                quality = BAD if flags[FAULT_BIT] else GOOD
                self.image[p.id] = Sample(value, quality, now)
                if p.is_output:
                    levels = [level_value(slot) for slot in got["priority-array"]]
                    self.arrays[p.id] = Sample(levels, GOOD, now)
            except (KeyError, TypeError, ValueError, IndexError):
                self.image[p.id] = Sample(None, BAD, now)
                if p.is_output:
                    self.arrays[p.id] = Sample(None, BAD, now)

    async def write(self, id: str, value: float | bool | None, priority: int) -> None:
        """Write a command at a priority. None releases that priority.

        Skips writes that change nothing, but repeats each one every 10
        seconds in case the device restarted and lost it.
        """
        device = self.devices[id.split(".")[0]]
        address = self.addresses.get(device.name)
        if address is None:
            return
        last, at = self._written.get((id, priority), ("never", 0.0))
        same = last == value or (
            isinstance(last, float) and isinstance(value, float) and abs(last - value) < 0.5
        )
        if same and time.monotonic() - at < 10:
            return
        point = next(p for p in device.points if p.id == id)
        if value is None:
            encoded = Null(())
        elif point.is_binary:
            encoded = "active" if value else "inactive"
        else:
            encoded = value
        try:
            error = await asyncio.wait_for(
                self.app.write_property(
                    address,
                    ObjectIdentifier(point.object),
                    "present-value",
                    encoded,
                    priority=priority,
                ),
                timeout=2,
            )
            if error:
                raise error
            self._written[(id, priority)] = (value, time.monotonic())
        except (asyncio.TimeoutError, ErrorRejectAbortNack) as err:
            self._written.pop((id, priority), None)
            log.warning("write %s failed: %r", id, err)
