#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p data/experiments logs
sudo scripts/topology.sh setup
sudo scripts/topology.sh route-a

echo "Baseline path A:"
sudo ip netns exec client ping -c 5 10.0.99.2 | tee logs/baseline_ping.txt

echo "Impair path A:"
sudo scripts/topology.sh impair-a
sudo ip netns exec client ping -c 5 10.0.99.2 | tee logs/impaired_ping_path_a.txt

echo "Switch to path B:"
sudo scripts/topology.sh route-b
sudo ip netns exec client ping -c 5 10.0.99.2 | tee logs/optimized_ping_path_b.txt
