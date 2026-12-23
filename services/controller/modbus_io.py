"""The controller's Modbus side: polls the power meters. Read-only."""

import asyncio
import logging
import time

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

from services.common.points import Device
from services.common.sample import BAD, GOOD, NO_DATA, Sample

log = logging.getLogger("modbus")
POLL_S = 1.0


class ModbusIO:
    def __init__(self, device: Device, host: str, port: int = 502):
        self.device = device
        self.client = AsyncModbusTcpClient(host, port=port, timeout=1, retries=0, reconnect_delay=0)
        self.image: dict[str, Sample] = {p.id: NO_DATA for p in device.points}

    def read(self, id: str) -> Sample:
        return self.image[id].aged()

    async def poll_forever(self) -> None:
        up = None
        while True:
            started = time.monotonic()
            try:
                await asyncio.wait_for(self.poll(), timeout=4)
                if not up:
                    log.info("%s answering", self.device.name)
                up = True
            except (asyncio.TimeoutError, ModbusException, OSError) as err:
                # No answer: keep the last samples and let them age into stale
                self.client.close()
                if up is not False:
                    log.warning("%s: no answer (%r)", self.device.name, err)
                up = False
            await asyncio.sleep(max(0.1, POLL_S - (time.monotonic() - started)))

    async def poll(self) -> None:
        if not self.client.connected and not await self.client.connect():
            raise ConnectionError("can't connect")
        for p in self.device.points:
            reply = await self.client.read_input_registers(p.register, count=2, device_id=p.meter)
            if reply.isError():  # the meter answered, but says it can't measure
                self.image[p.id] = Sample(None, BAD, time.time())
            else:
                kw = self.client.convert_from_registers(reply.registers, self.client.DATATYPE.FLOAT32)
                self.image[p.id] = Sample(kw, GOOD, time.time())
