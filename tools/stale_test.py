#!/usr/bin/env python3
"""Stops one service at a time and checks that the right values say so.

    python3 tools/stale_test.py        (the stack must be running)
"""

import json
import os
import subprocess
import time
import urllib.request

PORT = os.environ.get("WEB_PORT", "8080")
ALL = {"CRAH-1.", "CRAH-2.", "CH-1.", "CHWP-1.", "HALL.", "METERS.", "CTRL."}
CASES = [
    # (service to stop, points that must stop being good, points that must stay good)
    ("crah-1", ["CRAH-1."], ALL - {"CRAH-1."}),
    ("crah-2", ["CRAH-2."], ALL - {"CRAH-2."}),
    ("chiller", ["CH-1."], ALL - {"CH-1."}),
    ("pump", ["CHWP-1."], ALL - {"CHWP-1."}),
    ("hall-sensors", ["HALL."], ALL - {"HALL."}),
    ("power-meters", ["METERS."], ALL - {"METERS."}),
    ("simulator", sorted(ALL - {"CTRL."}), {"CTRL."}),
    ("controller", sorted(ALL), set()),
]


def qualities() -> dict[str, str]:
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/snapshot", timeout=3) as r:
        return {id: p["quality"] for id, p in json.load(r)["points"].items()}


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], check=True, capture_output=True)


def wait_for(check, seconds: float) -> float | None:
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if check(qualities()):
            return time.monotonic() - start
        time.sleep(0.3)
    return None


def all_good(q):
    return all(v == "good" for v in q.values())


failed = False
assert wait_for(all_good, 30) is not None, "the stack must be healthy first"
for service, lost, kept in CASES:
    compose("stop", "-t", "1", service)
    took = wait_for(
        lambda q: all(v != "good" for id, v in q.items() if id.startswith(tuple(lost))), 15
    )
    q = qualities()
    how = sorted({q[id] for id in q if id.startswith(tuple(lost))})
    kept_ok = all(v == "good" for id, v in q.items() if kept and id.startswith(tuple(kept)))
    compose("start", service)
    back = wait_for(all_good, 40)
    ok = took is not None and kept_ok and back is not None
    failed |= not ok
    fmt = lambda t: "never" if t is None else f"{t:.1f} s"
    print(
        f"{'PASS' if ok else 'FAIL'}  stop {service:13} -> {', '.join(lost)} {'/'.join(how)}"
        f" after {fmt(took)}; others good: {kept_ok}; all good again after {fmt(back)}",
        flush=True,
    )
raise SystemExit(failed)
