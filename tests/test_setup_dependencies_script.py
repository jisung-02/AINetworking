from pathlib import Path


def test_setup_dependencies_script_installs_system_and_python_dependencies():
    script = Path("scripts/setup_dependencies.sh").read_text()

    for package in [
        "clang",
        "llvm",
        "libbpf-dev",
        "bpfcc-tools",
        "python3-bpfcc",
        "linux-headers-$(uname -r)",
        "iperf3",
        "iproute2",
        "python3-venv",
    ]:
        assert package in script

    assert "python3 -m venv --system-site-packages .venv" in script
    assert "python -m pip install -r requirements.lock" in script
    assert "from bcc import BPF" in script


def test_setup_dependencies_preserves_noninteractive_apt_env_under_sudo():
    script = Path("scripts/setup_dependencies.sh").read_text()

    assert "$SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y" in script


def test_setup_dependencies_script_handles_non_ubuntu_hosts():
    script = Path("scripts/setup_dependencies.sh").read_text()

    assert "ID_LIKE" in script
    assert "Skipping apt package installation" in script
    assert "macOS" in script
    assert "set -euo pipefail" in script


def test_setup_dependencies_requires_bcc_import_on_ubuntu():
    script = Path("scripts/setup_dependencies.sh").read_text()

    assert "BCC_REQUIRED=0" in script
    assert "BCC_REQUIRED=1" in script
    assert 'if [[ "${BCC_REQUIRED}" == "1" ]]' in script
    assert "python - <<'PY'\nfrom bcc import BPF\nprint(\"bcc import ok\")\nPY" in script
