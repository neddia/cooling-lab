"""The controller's OPC UA side: publishes every point for the site server,
UaExpert, and Ignition.

Layout:   Objects / CoolingLab / <equipment> / <point>
Node id:  ns=2;s=<point id>, such as ns=2;s=CRAH-1.SAT
"""

import json
import math
import time
from datetime import datetime, timezone

from asyncua import Server, ua

from services.common.points import UNITS, Point
from services.common.sample import BAD, GOOD, NO_DATA, STALE, Sample

NAMESPACE = "urn:cooling-lab:controller"
STATUS = {
    GOOD: ua.StatusCodes.Good,
    STALE: ua.StatusCodes.UncertainLastUsableValue,
    BAD: ua.StatusCodes.BadDeviceFailure,
}
EMPTY_TIME = datetime(1970, 1, 1, tzinfo=timezone.utc)


def unit_info(units: str) -> ua.EUInformation:
    _, symbol, code, name = UNITS[units]
    number = 0
    for letter in code:  # the standard packs the unit's letters into one number
        number = number << 8 | ord(letter)
    return ua.EUInformation(
        NamespaceUri="http://www.opcfoundation.org/UA/units/un/cefact",
        UnitId=number,
        DisplayName=ua.LocalizedText(symbol),
        Description=ua.LocalizedText(name),
    )


class OpcUaServer:
    def __init__(self, points: list[Point], port: int = 4840):
        self.points = points
        self.port = port
        self.server = Server()
        self.nodes = {}
        self.types = {}

    async def start(self) -> None:
        await self.server.init()
        self.server.set_endpoint(f"opc.tcp://0.0.0.0:{self.port}/cooling-lab")
        self.server.set_server_name("Cooling Lab Controller")
        # Read-only lab server on a private network, so no encryption or login
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        ns = await self.server.register_namespace(NAMESPACE)
        assert ns == 2

        lab = await self.server.nodes.objects.add_folder_with_id(
            ua.NodeId("CoolingLab", ns), ua.QualifiedName("CoolingLab", ns)
        )
        folders = {}
        for p in self.points:
            equipment, short = p.id.split(".")
            if equipment not in folders:
                folders[equipment] = await lab.add_folder_with_id(
                    ua.NodeId(equipment, ns), ua.QualifiedName(equipment, ns)
                )
            is_bool = p.is_binary
            kind = ua.VariantType.Boolean if is_bool else ua.VariantType.Double
            node = await folders[equipment].add_variable_with_id(
                ua.NodeId(p.id, ns),
                ua.QualifiedName(short, ns),
                ua.Variant(False if is_bool else 0.0, kind),
            )
            await node.write_attribute(
                ua.AttributeIds.Description,
                ua.DataValue(ua.Variant(ua.LocalizedText(p.description), ua.VariantType.LocalizedText)),
            )
            if p.units:
                await node.add_property_with_id(
                    ua.NodeId(p.id + ".EngineeringUnits", ns),
                    ua.QualifiedName("EngineeringUnits", 0),
                    ua.Variant.from_python(unit_info(p.units)),
                )
            self.nodes[p.id], self.types[p.id] = node, kind
            if p.is_output:
                array_id = p.id + ".PriorityArray"
                self.nodes[array_id] = await node.add_variable_with_id(
                    ua.NodeId(array_id, ns),
                    ua.QualifiedName("PriorityArray", ns),
                    ua.Variant([math.nan] * 16, ua.VariantType.Double),
                )
        self.nodes["CTRL.LOGIC"] = await folders["CTRL"].add_variable_with_id(
            ua.NodeId("CTRL.LOGIC", ns), ua.QualifiedName("LOGIC", ns), ua.Variant("{}", ua.VariantType.String)
        )
        # A new node starts as a good 0.0. Mark everything as "no data" before
        # anyone can connect, or a client would believe it until the first scan.
        for p in self.points:
            await self.publish(p.id, NO_DATA)
            if p.is_output:
                await self.publish_array(p.id, NO_DATA)
        await self._write("CTRL.LOGIC", ua.Variant("{}", ua.VariantType.String), NO_DATA)
        await self.server.start()

    async def publish_array(self, id: str, s: Sample) -> None:
        """All 16 priority levels of a command. An empty level is NaN, because
        an OPC UA array of numbers has no other way to say "nothing"."""
        levels = [math.nan if v is None else v for v in s.value or [None] * 16]
        await self._write(id + ".PriorityArray", ua.Variant(levels, ua.VariantType.Double), s)

    async def publish(self, id: str, s: Sample) -> None:
        kind = self.types[id]
        value = s.value
        if value is None:
            value = False if kind == ua.VariantType.Boolean else 0.0
        elif kind == ua.VariantType.Double:
            value = float(value)
        await self._write(id, ua.Variant(value, kind), s)

    async def publish_logic(self, explained: dict) -> None:
        """Why each output is what it is, as JSON text. See docs/CONTRACTS.md."""
        text = ua.Variant(json.dumps(explained), ua.VariantType.String)
        await self._write("CTRL.LOGIC", text, Sample(None, GOOD, time.time()))

    async def _write(self, id: str, value: ua.Variant, s: Sample) -> None:
        await self.server.write_attribute_value(
            self.nodes[id].nodeid,
            ua.DataValue(
                Value=value,
                StatusCode=ua.StatusCode(STATUS[s.quality]),
                SourceTimestamp=datetime.fromtimestamp(s.ts, timezone.utc) if s.ts else EMPTY_TIME,
                ServerTimestamp=datetime.now(timezone.utc),
            ),
        )
