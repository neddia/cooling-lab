"""Before the first real reading, nothing may look like a real reading."""

import asyncio
import socket

from asyncua import Client, ua

from services.common.points import load
from services.common.sample import GOOD
from services.controller.opcua_server import OpcUaServer
from services.site.main import to_levels, to_sample


def test_opcua_points_are_not_good_before_the_first_scan():
    async def run():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        devices, own = load()
        points = [p for d in devices.values() for p in d.points] + own
        opcua = OpcUaServer(points, port)
        await opcua.start()
        try:
            async with Client(f"opc.tcp://127.0.0.1:{port}/cooling-lab") as client:
                read = await client.read_attributes([client.get_node(ua.NodeId(p.id, 2)) for p in points])
                arrays = await client.read_attributes(
                    [client.get_node(ua.NodeId(p.id + ".PriorityArray", 2)) for p in points if p.is_output])
        finally:
            await opcua.server.stop()
        wrong = [(p.id, s) for p, s in zip(points, map(to_sample, read)) if s.quality == GOOD or s.value is not None]
        wrong += [s for s in map(to_levels, arrays) if s.quality == GOOD or s.value is not None]
        assert not wrong, wrong[:3]

    asyncio.run(run())
