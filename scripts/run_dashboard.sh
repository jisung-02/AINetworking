#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# The dashboard exposes unauthenticated endpoints that change kernel routes and
# run privileged topology commands, so it binds to loopback by default. Reach it
# from AWS via SSH port forwarding (see README). Override only on a trusted,
# isolated network: HOST=0.0.0.0 scripts/run_dashboard.sh
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

PYTHONPATH=src .venv/bin/uvicorn routing_optimizer.dashboard:app --host "${HOST}" --port "${PORT}"
