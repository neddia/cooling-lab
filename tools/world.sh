#!/usr/bin/env bash
# Changes the world around the plant. With no arguments, shows it.
#   tools/world.sh load_a=180 load_b=180     hold each zone's IT load, 0 to 200 kW at a 72 F cold aisle
#   tools/world.sh outdoor=95                hold the outdoor temperature, in F
#   tools/world.sh load_a=auto outdoor=auto  go back to the daily pattern
#   tools/world.sh speed=60                  run time faster, 1 to 60
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose exec -T simulator python -c "
import httpx, sys
changes = {}
for arg in sys.argv[1:]:
    name, _, value = arg.partition('=')
    if name not in ('load_a', 'load_b', 'outdoor', 'speed'):
        sys.exit(f'unknown setting: {name}')
    changes[name] = None if value == 'auto' else float(value)
for name, value in httpx.put('http://127.0.0.1:9000/world', json=changes).raise_for_status().json().items():
    print(f'{name:15} {value}')" "$@"
