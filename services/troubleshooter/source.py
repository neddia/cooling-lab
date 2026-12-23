"""Where the troubleshooter reads from: the site server, with GET, from a short
list of addresses. It has no way to send a command, acknowledge an alarm or
reach the fault panel. replay.py answers the same addresses from a recording.
"""

import time
from typing import Protocol

import httpx

ALLOWED = {
    "/api/snapshot", "/api/history", "/api/alarms", "/api/alarms/history",
    "/api/detector", "/api/detector/history", "/api/logic",
    "/api/incidents/search",
}  # fmt: skip


class Unavailable(Exception):
    """The answer can't be had right now. The model is told so."""


class Source(Protocol):
    has_incidents: bool  # is there a record of past incidents to search?

    def now(self) -> float: ...
    async def get(self, path: str, **params): ...


class LiveSite:
    has_incidents = True

    def __init__(self, url: str):
        self.http = httpx.AsyncClient(base_url=url, timeout=20)

    def now(self) -> float:
        return time.time()

    async def get(self, path: str, **params):
        if path not in ALLOWED:
            raise PermissionError(f"The troubleshooter may not read {path}")
        try:
            reply = await self.http.get(path, params=params)
            reply.raise_for_status()
        except httpx.HTTPStatusError as err:
            raise Unavailable(f"The site server answered {err.response.status_code}: {err.response.text[:200]}") from err
        except httpx.HTTPError as err:
            raise Unavailable("The site server is not answering") from err
        return reply.json()
