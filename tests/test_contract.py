from services.common.points import UNITS, load
from services.simulator.physics import Plant


def test_points_are_unique_and_complete():
    devices, own = load()
    points = [p for d in devices.values() for p in d.points] + own
    assert len({p.id for p in points}) == len(points)
    bacnet = [d for d in devices.values() if d.is_bacnet]
    assert len({d.instance for d in bacnet}) == len(bacnet)
    for d in devices.values():
        addresses = {p.object if d.is_bacnet else (p.meter, p.register) for p in d.points}
        assert len(addresses) == len(d.points) and None not in addresses
        for p in d.points:
            assert p.id.startswith(d.name + ".")
            assert p.is_binary or p.units in UNITS


def test_simulator_feeds_every_sensor():
    devices, _ = load()
    sensors = {p.id for d in devices.values() for p in d.points if not p.is_output}
    assert sensors == set(Plant().sensors())


def test_simulator_accepts_every_command():
    devices, _ = load()
    Plant().drive({p.id: True if p.is_binary else 50.0 for d in devices.values() for p in d.points if p.is_output})
