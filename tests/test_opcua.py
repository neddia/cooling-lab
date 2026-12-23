"""Value, quality and time must survive the trip through a real OPC UA server."""

import asyncio
import socket
import time

from asyncua import Client, ua

from services.common.points import load
from services.common.sample import BAD, GOOD, STALE, Sample
from services.controller.opcua_server import OpcUaServer
from services.site.main import to_levels, to_sample


def test_samples_survive_opcua():
    async def run():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        devices, own = load()
        opcua = OpcUaServer([p for d in devices.values() for p in d.points] + own, port)
        await opcua.start()
        now = time.time()
        sent = {
            "CRAH-1.SAT": Sample(65.5, GOOD, now),
            "CRAH-1.RAT": Sample(90.0, STALE, now - 9),
            "CRAH-1.SF_STS": Sample(None, BAD, now),  # OPC UA carries no value with a bad status
        }
        try:
            for id, sample in sent.items():
                await opcua.publish(id, sample)
            levels = [None] * 7 + [80.0] + [None] * 5 + [50.5, None, None]
            await opcua.publish_array("CRAH-1.SF_CMD", Sample(levels, GOOD, now))
            async with Client(f"opc.tcp://127.0.0.1:{port}/cooling-lab") as client:
                nodes = [client.get_node(ua.NodeId(id, 2)) for id in sent]
                got = [to_sample(dv) for dv in await client.read_attributes(nodes)]
                array = client.get_node(ua.NodeId("CRAH-1.SF_CMD.PriorityArray", 2))
                got_levels = to_levels((await client.read_attributes([array]))[0])
                units = await client.get_node(ua.NodeId("CRAH-1.SAT.EngineeringUnits", 2)).read_value()
        finally:
            await opcua.server.stop()
        for a, b in zip(sent.values(), got):
            assert (a.value, a.quality) == (b.value, b.quality)
            assert abs(a.ts - b.ts) < 0.001
        assert (got_levels.value, got_levels.quality) == (levels, GOOD)
        assert units.DisplayName.Text == "°F"

    asyncio.run(run())
