"""The BACnet router: the single way in for tools outside Docker.

Broadcasts can't cross from Windows into Docker, and Windows can't reach the
containers' own addresses. So this container does two real BACnet jobs:

- BBMD: an outside tool registers here as a "foreign device" with ordinary
  one-to-one messages, and this container broadcasts on its behalf.
- Router: it joins network 200 (outside tools) to network 100 (the devices).
  The tool only ever talks to this one address, and the router passes on each
  message to the right device.
"""

import asyncio
import logging
import os

from services.common.bacnet import (
    ACCESS_NETWORK,
    FIELD_NETWORK,
    address_in,
    build_app,
    device_object,
    network_port,
)


async def main() -> None:
    access = address_in(os.environ["ACCESS_NET"])
    field = address_in(os.environ["FIELD_NET"])
    app = build_app(
        device_object("ROUTER", 1900, "BACnet router and BBMD"),
        network_port(access, ACCESS_NETWORK, port_id=1, bbmd=True),
        network_port(field, FIELD_NETWORK, port_id=2),
    )
    logging.info("routing network %d (%s) to %d (%s)", ACCESS_NETWORK, access, FIELD_NETWORK, field)
    await app.nse.i_am_router_to_network()
    await asyncio.Future()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s router: %(message)s")
    asyncio.run(main())
