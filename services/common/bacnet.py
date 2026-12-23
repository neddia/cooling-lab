"""Small helpers for building BACnet applications with bacpypes3."""

import socket

from bacpypes3.app import Application
from bacpypes3.basetypes import IPMode
from bacpypes3.local.device import DeviceObject
from bacpypes3.local.networkport import NetworkPortObject

VENDOR_ID = 999  # the id bacpypes3 uses for samples; a real product registers its own

# BACnet network numbers. The devices live on 100. Outside tools come in on 200.
FIELD_NETWORK = 100
ACCESS_NETWORK = 200

# Who writes at which priority (1 wins over 16)
PRIORITY_SAFETY = 5
PRIORITY_OPERATOR = 8
PRIORITY_NORMAL = 14


def address_in(net: str) -> str:
    """This container's own address on the network starting with `net`."""
    for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
        if info[4][0].startswith(net + "."):
            return info[4][0]
    # Containers on several networks may only list one, so ask the routing table
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((net + ".1", 9))
        address = s.getsockname()[0]
    if not address.startswith(net + "."):
        raise RuntimeError(f"no address on {net}.0/24")
    return address


def device_object(name: str, instance: int, description: str) -> DeviceObject:
    return DeviceObject(
        objectIdentifier=("device", instance),
        objectName=name,
        description=description,
        vendorIdentifier=VENDOR_ID,
        vendorName="Cooling Lab (simulated)",
        modelName="cooling-lab",
        firmwareRevision="1",
        applicationSoftwareVersion="1",
    )


def network_port(address: str, network: int, port_id: int = 1, bbmd: bool = False):
    port = NetworkPortObject(
        f"{address}/24",
        objectIdentifier=("network-port", port_id),
        objectName=f"NetworkPort-{port_id}",
        networkNumber=network,
        networkNumberQuality="configured",
    )
    if bbmd:  # accept outside tools that register as "foreign devices"
        port.bacnetIPMode = IPMode.bbmd
        port.bbmdAcceptFDRegistrations = True
        port.bbmdForeignDeviceTable = []
        port.bbmdBroadcastDistributionTable = []
    return port


def build_app(*objects) -> Application:
    return Application.from_object_list(list(objects))
