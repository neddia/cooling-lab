#!/usr/bin/env python3
"""Normal controls, then the optimizer, on the running stack, through the real protocols.

    WEB_PORT=8080 python3 tools/optimizer_test.py [kW per zone]     (about 45 minutes)

Holds the IT load and the weather still, reads the power meters under normal
control, switches the optimizer on over BACnet, waits until it has finished
moving, and reads the meters again. Then it takes the power meters away, to see
normal control return. Most of the time goes on the optimizer's own speed limit.
"""

import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request

PORT = os.environ.get("WEB_PORT", "8080")
METERS = ["CH1_KW", "CRAH1_KW", "CRAH2_KW", "PUMP_KW", "IT_A_KW", "IT_B_KW"]
LOAD = sys.argv[1] if len(sys.argv) > 1 else "170"


def get(path: str) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/{path}", timeout=3) as r:
        return json.load(r)


def value(id: str):
    p = get("snapshot")["points"][id]
    return p["value"] if p["quality"] == "good" else None


def level(id: str, n: int):
    return (get("priority-arrays")["arrays"][id]["levels"] or [None] * 16)[n - 1]


def override(id: str, value: str) -> None:
    subprocess.run(["tools/override.sh", id, value], check=True, capture_output=True)


def average(seconds: int) -> dict:
    rows = []
    for _ in range(seconds):
        rows.append([value(f"METERS.{m}") for m in METERS])
        time.sleep(1)
    good = [r for r in rows if None not in r]
    assert len(good) > 0.8 * seconds, "too many readings lost"
    return dict(zip(METERS, map(statistics.mean, zip(*good))))


def wait(what: str, check, within: float) -> bool:
    start = time.monotonic()
    while not (ok := bool(check())) and time.monotonic() - start < within:
        time.sleep(1)
    print(f"{'PASS' if ok else 'FAIL'}  {what} ({time.monotonic() - start:.0f} s)", flush=True)
    return ok


def world(*settings: str) -> None:
    subprocess.run(["tools/world.sh", *settings], check=True, capture_output=True)


def steady() -> bool:
    """True once the setpoints have stopped moving for 90 seconds."""
    def now():
        return [value(f"CTRL.{p}") for p in ("CHWS_SP", "CAT_SP", "VALVE_SP")]
    was = now()
    time.sleep(90)
    return value("CTRL.OPT_ACTIVE") and was == now()


def main() -> bool:
    ok = wait("everything answers", lambda: value("CTRL.SAFE") is False and value("METERS.CH1_KW"), 120)
    override("CTRL.OPT_EN", "inactive")
    world(f"load_a={LOAD}", f"load_b={LOAD}", "outdoor=80", "speed=10")
    try:
        time.sleep(600)  # the pump is still slowing down after 300
        normal = average(120)
        override("CTRL.OPT_EN", "active")
        ok &= wait("the optimizer starts", lambda: value("CTRL.OPT_ACTIVE"), 660)
        ok &= wait("its setpoints settle", steady, 3000)
        time.sleep(240)
        new = average(120)
        print("setpoints:", {p: value(f"CTRL.{p}") for p in ("CHWS_SP", "CAT_SP", "VALVE_SP")})
        for m in METERS:
            print(f"      {m:9} {normal[m]:7.2f} -> {new[m]:7.2f} kW")
        saved = sum(normal.values()) - sum(new.values())
        cooling = sum(normal[m] for m in METERS[:4])
        print(f"      all meters: {saved:+.2f} kW saved, {100 * saved / cooling:+.1f}% of normal cooling power", flush=True)

        subprocess.run(["docker", "compose", "stop", "-t", "1", "power-meters"], check=True, capture_output=True)
        ok &= wait("meters lost: normal controls return", lambda: value("CTRL.OPT_ACTIVE") is False
                   and level("CH-1.CHWS_SP", 14) == 55, 15)
    finally:
        subprocess.run(["docker", "compose", "start", "power-meters"], capture_output=True)
        override("CTRL.OPT_EN", "release")
        world("load_a=auto", "load_b=auto", "outdoor=auto", "speed=1")
    return ok


if __name__ == "__main__":
    os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    get("snapshot")
    raise SystemExit(not main())
