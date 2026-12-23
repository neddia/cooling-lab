"""Loads contracts/points.yaml, the one list of points every service uses."""

from dataclasses import dataclass
from pathlib import Path

import yaml

POINTS_FILE = Path(__file__).parents[2] / "contracts" / "points.yaml"

# our name: (BACnet units name, symbol on screen, OPC UA unit code, full name)
# The OPC UA codes are the UNECE codes ("FAH", "P1", ...) packed into a number.
UNITS = {
    "degF": ("degrees-fahrenheit", "°F", "FAH", "degree Fahrenheit"),
    "percent": ("percent", "%", "P1", "percent"),
    "inH2O": ("inches-of-water", "inH2O", "F78", "inch of water"),
    "gpm": ("us-gallons-per-minute", "GPM", "G2", "US gallon per minute"),
    "kW": ("kilowatts", "kW", "KWT", "kilowatt"),
    "ms": ("milliseconds", "ms", "C26", "millisecond"),
}


@dataclass(frozen=True)
class Point:
    id: str
    description: str
    device: str | None = None  # None: made by the controller, not in BACnet
    object: str | None = None  # BACnet object, such as "analog-input,1"
    meter: int | None = None  # Modbus unit id
    register: int | None = None  # first Modbus input register
    units: str | None = None
    default: float | str | None = None
    flag: bool = False  # an on/off value made by the controller
    noise: float = 0.0
    cov: float = 0.2  # how much a value must change before BACnet reports it

    @property
    def is_binary(self) -> bool:
        return self.flag or bool(self.object and self.object.startswith("binary"))

    @property
    def is_output(self) -> bool:
        return bool(self.object and "-output" in self.object)


@dataclass(frozen=True)
class Device:
    name: str
    instance: int | None  # BACnet device instance. None for Modbus.
    description: str
    points: tuple[Point, ...]
    protocol: str = "bacnet"

    @property
    def is_bacnet(self) -> bool:
        return self.protocol == "bacnet"

    def source(self, p: Point) -> str:
        """Where a point comes from, in words, for the screen."""
        if self.is_bacnet:
            return f"BACnet device {self.instance}, {p.object}"
        return f"Modbus meter {p.meter}, input register {p.register}"


def load() -> tuple[dict[str, Device], list[Point]]:
    """Return ({device name: Device}, [controller points])."""
    raw = yaml.safe_load(POINTS_FILE.read_text())
    devices = {
        name: Device(
            name=name,
            instance=d.get("instance"),
            protocol=d.get("protocol", "bacnet"),
            description=d["description"],
            points=tuple(Point(device=name, **p) for p in d["points"]),
        )
        for name, d in raw["devices"].items()
    }
    return devices, [Point(**p) for p in raw["controller"]]
