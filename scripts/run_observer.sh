#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p logs

PYTHON="${PYTHON:-.venv/bin/python}"
INTERVAL="${INTERVAL:-1}"
OUTPUT_JSONL="${OUTPUT_JSONL:-logs/ebpf_metrics.jsonl}"

sudo -n env PYTHONPATH=src ip netns exec router "$PYTHON" -m routing_optimizer.observer \
  --iface-a r-a \
  --iface-b r-b \
  --interval "$INTERVAL" \
  --output-jsonl "$OUTPUT_JSONL"
