"""Meter readings must survive the trip through a real Modbus TCP server."""

import asyncio
import socket

import pytest

from services.common.points import load
from services.common.sample import BAD, GOOD, STALE
from services.controller.modbus_io import ModbusIO
from services.devices.meters import build_server


def test_meter_readings_survive_modbus():
    async def run():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        device = load()[0]["METERS"]
        latest = {p.id: 100.5 + p.meter for p in device.points}
        server = build_server(device.points, latest, port)
        await server.serve_forever(background=True)
        io = ModbusIO(device, "127.0.0.1", port)
        try:
            await io.poll()
            for p in device.points:
                assert io.read(p.id).quality == GOOD
                assert io.read(p.id).value == pytest.approx(100.5 + p.meter)
            # A meter that can't measure says so. The others carry on.
            latest["METERS.CH1_KW"] = None
            await io.poll()
            assert io.read("METERS.CH1_KW").quality == BAD
            assert io.read("METERS.CH1_KW").value is None
            assert io.read("METERS.PUMP_KW").quality == GOOD
        finally:
            await server.shutdown()
            io.client.close()
        old = io.image["METERS.PUMP_KW"]
        assert old.aged(old.ts + 6).quality == STALE

    asyncio.run(run())
