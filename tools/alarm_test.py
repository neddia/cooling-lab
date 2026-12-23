#!/usr/bin/env python3
"""Overheats the hall, then breaks things, and checks alarms and history cope.

    python3 tools/alarm_test.py        (the stack must be running; takes about 2 minutes)

It stops both fans with operator overrides and runs time at 10x, so don't run
it while you are watching something else. It puts everything back afterward.
"""

import json
import os
import subprocess
import time
import urllib.error
import urllib.request

BASE = f"http://127.0.0.1:{os.environ.get('WEB_PORT', '8080')}"
RULE = "HALL.A_CAT_HI"
failed = False


def get(path: str, method: str = "GET"):
    with urllib.request.urlopen(urllib.request.Request(BASE + path, method=method), timeout=5) as r:
        return json.load(r)


def alarms() -> dict[str, dict]:
    return {a["rule"]: a for a in get("/api/alarms")["alarms"]}


def state(rule: str) -> str:
    """Of this run's alarm. One left over from earlier doesn't count."""
    a = alarms().get(rule)
    return a["state"] if a and a["raised_at"] > began else "normal"


def active(rule: str) -> bool:
    return state(rule) in ("unacked", "acked")


def run(*args: str) -> None:
    subprocess.run(args, check=True, capture_output=True)


def compose(*args: str) -> None:
    run("docker", "compose", *args)


def wait(check, seconds: float) -> float | None:
    begin = time.monotonic()
    while time.monotonic() - begin < seconds:
        try:
            if check():
                return time.monotonic() - begin
        except (OSError, urllib.error.URLError):
            pass  # the site server is restarting
        time.sleep(0.5)
    return None


def report(what: str, ok: bool, detail: str = "") -> None:
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'}  {what}{': ' + detail if detail else ''}", flush=True)


def timed(what: str, check, seconds: float) -> None:
    took = wait(check, seconds)
    report(what, took is not None, "never" if took is None else f"after {took:.0f} s")


assert get("/api/snapshot")["controller_link"], "the stack must be healthy first"
began = time.time()
try:
    run("tools/world.sh", "speed=10", "load_a=200", "load_b=200")
    run("tools/override.sh", "CRAH-1.SF_CMD", "0")
    run("tools/override.sh", "CRAH-2.SF_CMD", "0")
    timed("both fans stopped: high temperature alarm raised", lambda: active(RULE), 90)
    first = alarms()[RULE]
    timed("critical alarm raised too", lambda: active("HALL.A_CAT_HIHI"), 30)
    run("tools/world.sh", "speed=1", "load_a=0", "load_b=0")  # no heat, no air: it stays hot
    get(f"/api/alarms/{first['id']}/ack", "POST")
    report("acknowledge", state(RULE) == "acked")

    compose("stop", "-t", "1", "hall-sensors")
    lost_at = time.time()
    timed("hall sensors stopped: lost data alarm raised", lambda: active("HALL.LOST"), 20)
    now = alarms()[RULE]
    report("high temperature alarm is held, not cleared", now["state"] == "acked" and now["no_data"])

    compose("restart", "-t", "5", "site")
    timed("site server restarted: same alarm, still acknowledged",
          lambda: (a := alarms().get(RULE)) and a["id"] == first["id"] and a["state"] == "acked", 30)  # fmt: skip
    compose("start", "hall-sensors")
    timed("sensors back: lost data alarm cleared", lambda: not active("HALL.LOST"), 30)
    found_at = time.time()

    compose("stop", "db")
    db_stopped = time.time()
    run("tools/override.sh", "CRAH-1.SF_CMD", "100")
    run("tools/override.sh", "CRAH-2.SF_CMD", "100")
    run("tools/world.sh", "speed=5")
    timed("database stopped: 'not recording' alarm raised", lambda: active("SITE.NOT_RECORDING"), 60)
    timed("hall cooled while the database was away: alarm over", lambda: not active(RULE), 120)
    compose("start", "db")
    timed("database back: 'not recording' cleared", lambda: not active("SITE.NOT_RECORDING"), 60)
    db_back = time.time()

    past = {a["id"]: a for a in get(f"/api/alarms/history?start={began}")}
    saved = past[first["id"]]
    report("saved history shows when it was raised, acknowledged and cleared",
           abs(saved["raised_at"] - first["raised_at"]) < 0.001 and saved["acked_at"]
           and (saved["cleared_at"] or 0) > db_stopped)  # fmt: skip

    def gaps(start: float, end: float) -> int:
        rows = get(f"/api/history?point=HALL.A_CAT&start={start}&end={end}&max_points=5000")["points"]["HALL.A_CAT"]
        return sum(row[1] is None for row in rows)

    report("the trend shows a gap where the sensors were off", gaps(lost_at - 5, found_at) > 0)
    report("the trend has no gap where the database was off", gaps(db_stopped - 2, db_back) == 0,
           f"{db_back - db_stopped:.0f} s were kept in memory")  # fmt: skip
finally:
    compose("start", "db", "hall-sensors", "site")
    for crah in ("CRAH-1", "CRAH-2"):
        run("tools/override.sh", f"{crah}.SF_CMD", "release")
    run("tools/world.sh", "speed=1", "load_a=auto", "load_b=auto")
for a in alarms().values():  # leave no unacknowledged leftovers from this test
    if a["state"] == "cleared" and a["raised_at"] > began:
        get(f"/api/alarms/{a['id']}/ack", "POST")
raise SystemExit(failed)
