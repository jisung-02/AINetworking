#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

SUDO=""
if [[ "${EUID}" -ne 0 ]] && command -v sudo >/dev/null 2>&1; then
  SUDO="sudo"
fi
BCC_REQUIRED=0

is_ubuntu_like() {
  [[ -f /etc/os-release ]] || return 1
  # shellcheck disable=SC1091
  . /etc/os-release
  [[ "${ID:-}" == "ubuntu" || "${ID_LIKE:-}" == *"debian"* || "${ID_LIKE:-}" == *"ubuntu"* ]]
}

install_apt_packages() {
  if [[ -z "$SUDO" && "${EUID}" -ne 0 ]]; then
    echo "Need root or sudo to install apt packages." >&2
    exit 1
  fi

  $SUDO apt-get update
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y \
    build-essential \
    clang \
    llvm \
    libbpf-dev \
    bpfcc-tools \
    python3-bpfcc \
    linux-headers-$(uname -r) \
    iperf3 \
    iproute2 \
    iputils-ping \
    jq \
    net-tools \
    python3-pip \
    python3-venv
}

install_python_packages() {
  python3 -m venv --system-site-packages .venv
  . .venv/bin/activate
  python -m pip install --upgrade pip
  python -m pip install -r requirements.lock
}

verify_python_packages() {
  . .venv/bin/activate
  python - <<'PY'
import fastapi
import joblib
import matplotlib
import pandas
import sklearn
import uvicorn
print("python dependencies ok")
PY
}

verify_bcc() {
  . .venv/bin/activate
  if [[ "${BCC_REQUIRED}" == "1" ]]; then
    python - <<'PY'
from bcc import BPF
print("bcc import ok")
PY
    return
  fi
  python - <<'PY'
try:
    from bcc import BPF
except Exception as exc:
    print(f"bcc import unavailable: {exc}")
else:
    print("bcc import ok")
PY
}

if is_ubuntu_like; then
  install_apt_packages
  BCC_REQUIRED=1
else
  echo "Skipping apt package installation on non-Ubuntu host."
  echo "On macOS, use this script for Python dependencies only; eBPF runtime still needs Ubuntu."
fi

install_python_packages
verify_python_packages
verify_bcc

echo "Dependency setup complete."
