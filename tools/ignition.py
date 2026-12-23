#!/usr/bin/env python3
"""Starts the Ignition gateway and connects it to the controller.

    python3 tools/ignition.py up       start it (the plant too, if needed)
    python3 tools/ignition.py stop     stop only the gateway; nothing is lost

Ignition keeps its settings as files. This adds one: an OPC UA connection called
"Cooling Lab Controller", the same thing the gateway's own "Create OPC
Connection" form would save. The form is Connections > OPC > Connections.
"""

import json
import subprocess
import sys
import time

COMPOSE = ["docker", "compose", "-f", "compose.yaml", "-f", "compose.ignition.yaml"]
NAME = "Cooling Lab Controller"
URL = "opc.tcp://controller:4840/cooling-lab"
FOLDER = "/usr/local/bin/ignition/data/config/resources/core/ignition/opc-connection"
BUILT_IN = "Ignition OPC UA Server"  # the gateway's connection to itself


def compose(*args: str, text: str | None = None) -> str:
    done = subprocess.run([*COMPOSE, *args], input=text, text=True, capture_output=True)
    if done.returncode:
        sys.exit(done.stderr.strip())
    return done.stdout


def in_gateway(script: str, *args: str, text: str | None = None) -> str:
    return compose("exec", "-T", "ignition", "sh", "-c", script, "sh", *args, text=text)


def wait_until_running(seconds: int = 180) -> None:
    ping = "curl -s -m 3 http://localhost:8088/StatusPing || true"
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if '"RUNNING"' in in_gateway(ping):
            return
        time.sleep(2)
    sys.exit("The gateway did not start. Look at: docker compose logs ignition\n"
             "If it is waiting for the licence, see ACCEPT_IGNITION_EULA in .env.")


def controller_connection() -> dict:
    """A copy of the built-in connection, pointed at the controller. It is copied
    because it holds a password that each gateway encrypts for itself."""
    config = json.loads(in_gateway('cat "$1"', f"{FOLDER}/{BUILT_IN}/config.json"))
    config["profile"]["readOnly"] = True  # Ignition watches, the controller controls
    settings = config["settings"]
    settings["endpoint"] = {
        "discoveryUrl": URL, "endpointUrl": URL, "hostOverride": "",
        "securityMode": "None", "securityPolicy": "None",
    }
    settings["authentication"] = {"authenticationType": "ANONYMOUS"}
    # Notice a dead controller in seconds. The default takes up to 25.
    settings["keepAlive"] = {"failuresAllowed": 1, "interval": 2000, "timeout": 2000}
    return config


def up() -> None:
    print("Starting the gateway (about half a minute)...", flush=True)
    compose("up", "-d")
    wait_until_running()
    if NAME not in in_gateway(f'ls "{FOLDER}"').splitlines():
        about = {"scope": "A", "description": "The lab's software PLC, read only", "version": 1,
                 "restricted": False, "overridable": True, "files": ["config.json"], "attributes": {}}
        write = 'mkdir -p "$1" && cat > "$1/$2"'
        folder = f"{FOLDER}/{NAME}"
        in_gateway(write, folder, "config.json", text=json.dumps(controller_connection(), indent=2))
        in_gateway(write, folder, "resource.json", text=json.dumps(about, indent=2))
        print("Added the controller connection. Restarting to load it...", flush=True)
        compose("restart", "ignition")
        time.sleep(3)
        wait_until_running()
    port = compose("port", "ignition", "8088").strip()
    print(f"Ready: http://{port}   log in as admin with IGNITION_ADMIN_PASSWORD from .env")


if sys.argv[1:] == ["up"]:
    up()
elif sys.argv[1:] == ["stop"]:
    compose("stop", "ignition")
else:
    sys.exit(__doc__)
