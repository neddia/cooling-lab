#!/usr/bin/env bash
# Writes a command over BACnet as an operator, then shows all 16 priorities.
#   tools/override.sh CRAH-1.CHWV_CMD 10
#   tools/override.sh CRAH-1.CHWV_CMD release
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose --profile tools run --rm --quiet-pull override python -m services.devices.override "$@"
