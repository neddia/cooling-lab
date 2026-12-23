"""What the simulated BACnet devices let an outsider change."""

import asyncio

import pytest
from bacpypes3.basetypes import BinaryPV
from bacpypes3.errors import PropertyError
from bacpypes3.primitivedata import Real

from services.common.points import load
from services.devices.main import make_object

POINTS = [p for d in load()[0].values() if d.is_bacnet for p in d.points]


@pytest.mark.parametrize("point", [p for p in POINTS if not p.is_output], ids=lambda p: p.id)
def test_sensors_refuse_outside_writes_but_the_device_can_update_them(point):
    async def check():
        sensor = make_object(point)
        new = BinaryPV("active") if point.is_binary else Real(99.0)
        for name, value in [("presentValue", new), ("outOfService", True), ("statusFlags", [0, 1, 0, 0])]:
            before = getattr(sensor, name)
            with pytest.raises(PropertyError) as refused:
                await sensor.write_property(name, value)
            assert refused.value.errorCode == "writeAccessDenied"
            assert getattr(sensor, name) == before
        sensor.presentValue = new
        assert sensor.presentValue == new

    asyncio.run(check())


@pytest.mark.parametrize("point", [p for p in POINTS if p.is_output], ids=lambda p: p.id)
def test_commands_still_accept_an_operator(point):
    async def check():
        output = make_object(point)
        new = BinaryPV("inactive") if point.is_binary else Real(12.0)
        await output.write_property("presentValue", new, None, 8)
        await asyncio.sleep(0)
        assert output.presentValue == new

    asyncio.run(check())
