#!/usr/bin/env python3
"""Checks the control logic on the running stack, through the real protocols.

    WEB_PORT=8080 python3 tools/control_test.py        (about 4 minutes: the chiller must wait 3 before it may restart)

It overrides commands over BACnet as an operator would, watches what the
controller does, and puts everything back.
"""

import json
import os
import subprocess
import time
import urllib.request

PORT = os.environ.get("WEB_PORT", "8080")
failed = False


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


def expect(what: str, check, within: float) -> None:
    global failed
    start = time.monotonic()
    while not (ok := check()) and time.monotonic() - start < within:
        time.sleep(0.5)
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'}  {what} ({time.monotonic() - start:.0f} s)", flush=True)


os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
expect("everything is running normally", lambda: value("CTRL.CRAH1_OK") and value("CTRL.CRAH2_OK")
       and value("CTRL.FLOW_OK") and value("CTRL.SAFE") is False and value("CH-1.EN"), 240)
try:
    before = value("CRAH-1.SF_CMD")
    override("CRAH-2.EN", "inactive")
    expect("CRAH-2 off: the controller fails over", lambda: value("CTRL.FAILOVER"), 15)
    expect("CRAH-1 speeds up", lambda: value("CRAH-1.SF_CMD") > before + 15, 15)
    expect("CRAH-2's valve is shut, at priority 5", lambda: level("CRAH-2.CHWV_CMD", 5) == 0, 10)
    override("CRAH-2.EN", "release")

    override("CHWP-1.SPD_CMD", "0")
    expect("no water flow: the chiller is stopped, at priority 5", lambda: level("CH-1.EN", 5) == 0, 60)
    override("CHWP-1.SPD_CMD", "release")

    expect("CRAH-2 is back and its valve is released", lambda: value("CTRL.FAILOVER") is False
           and level("CRAH-2.CHWV_CMD", 5) is None, 60)

    override("CRAH-1.SF_CMD", "85")
    expect("an override at 8 beats the controller at 14", lambda: value("CRAH-1.SF_CMD") == 85
           and level("CRAH-1.SF_CMD", 8) == 85 and level("CRAH-1.SF_CMD", 14) is not None, 10)
    time.sleep(5)
    override("CRAH-1.SF_CMD", "release")
    expect("released: level 8 is empty and the controller has it back", lambda: level("CRAH-1.SF_CMD", 8) is None, 10)
    jump = abs(value("CRAH-1.SF_CMD") - 85)
    expect(f"the fan command did not jump on release (moved {jump:.1f} points)", lambda: jump < 6, 0)
finally:
    for id in ("CRAH-2.EN", "CHWP-1.SPD_CMD", "CRAH-1.SF_CMD"):
        override(id, "release")
expect("the chiller restarts after its minimum time off", lambda: value("CH-1.EN") and value("CH-1.STS"), 200)
raise SystemExit(failed)
