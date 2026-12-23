#!/usr/bin/env python3
"""Breaks things on the running stack through the fault panel, and checks what
the basic alarms and the detector do about it.

    WEB_PORT=8080 FAULT_PORT=8090 python3 tools/fault_test.py     (about 45 minutes, at normal speed)

The plant must have been running normally for a while. Clears every fault afterward.
"""

import json
import os
import time
import urllib.request

SITE = f"http://127.0.0.1:{os.environ.get('WEB_PORT', '8080')}/api"
PANEL = f"http://127.0.0.1:{os.environ.get('FAULT_PORT', '8090')}/faults"
failed = False


def ask(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(url, data, {"content-type": "application/json"}, method=method)
    with urllib.request.urlopen(request, timeout=5) as r:
        return json.load(r)


def detector() -> dict:
    return ask(f"{SITE}/detector")


def alarms(after: float) -> list[str]:
    return [a["rule"] for a in ask(f"{SITE}/alarms")["alarms"] if a["raised_at"] > after and not a["cleared_at"]]


def expect(what: str, check, within: float):
    global failed
    start = time.monotonic()
    while not (found := check()) and time.monotonic() - start < within:
        time.sleep(1)
    failed |= not found
    print(f"{'PASS' if found else 'FAIL'}  {what} ({time.monotonic() - start:.0f} s)", flush=True)
    return found


def quiet() -> bool:
    return detector()["state"] == "normal" and not alarms(0)


ask(PANEL, "DELETE")
expect("no fault: the detector says normal and no alarm is active", quiet, 1500)  # settling after a start takes up to 20
try:
    began = time.time()
    ask(PANEL, "POST", {"kind": "device_offline", "target": "HALL"})
    expect("hall sensors off the network: the basic alarm notices", lambda: "HALL.LOST" in alarms(began), 25)
    expect("the detector says it is blind, and why", lambda: detector()["state"] == "blind" and "HALL" in detector()["why"], 5)
    ask(PANEL, "DELETE")
    expect("back on the network: everything is normal again", quiet, 600)

    began = time.time()
    ask(PANEL, "POST", {"kind": "hot_air_leak", "target": "HALL.A", "severity": 1.0})
    alert = expect("hot air leak: the detector raises an alert", lambda: detector()["alerts"], 600)
    if alert:
        print("      it says:", alert[0]["summary"])
        print("      looks most like:", ", ".join(f"{x['name']} {x['similarity']:.0%}" for x in alert[0]["looks_like"]))
        print("      basic alarms by then:", ", ".join(alarms(began)) or "none")
    ask(PANEL, "DELETE")
    expect("fault cleared: the alert clears", lambda: not detector()["alerts"], 2700)  # the loops overshoot: about 30 minutes
    past = ask(f"{SITE}/detector/history?start={began}")
    expect("the alert is in the history, with when it cleared", lambda: past and past[0]["cleared_at"], 1)
finally:
    ask(PANEL, "DELETE")
raise SystemExit(failed)
