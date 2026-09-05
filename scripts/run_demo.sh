#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p data/experiments reports/figures logs
PYTHONPATH=src .venv/bin/python -m routing_optimizer.experiment --output data/experiments/strategy_comparison.csv
PYTHONPATH=src .venv/bin/python -m routing_optimizer.model --model models/routing_model.joblib
