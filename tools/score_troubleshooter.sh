#!/bin/sh
# Scores the AI troubleshooter with your Claude plan. Options: see services/troubleshooter/score.py
# The plant stack need not be running. The Ask tab can't be used meanwhile.
set -e
cd "$(dirname "$0")/.."
port=$(sed -n 's/^ASK_PORT=//p' .env)
docker compose stop troubleshooter 2>/dev/null
ASK_PORT=${port:=8070} ASK_AT_ONCE=3 python3 tools/claude_worker.py &
worker=$!
trap 'kill $worker 2>/dev/null' EXIT INT TERM
docker compose run --rm --no-deps -T -u "$(id -u)" -v "$PWD:/app" -p "127.0.0.1:$port:8000" troubleshooter \
  python -m services.troubleshooter.score "$@"
