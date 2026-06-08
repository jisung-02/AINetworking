from pathlib import Path


def test_bootstrap_installs_required_packages():
    script = Path("scripts/setup_dependencies.sh").read_text()
    required = [
        "clang",
        "llvm",
        "libbpf-dev",
        "bpfcc-tools",
        "python3-bpfcc",
        "linux-headers-$(uname -r)",
        "iperf3",
        "iproute2",
        "python3-venv",
    ]
    for package in required:
        assert package in script


def test_bootstrap_points_to_general_dependency_script():
    script = Path("scripts/bootstrap_aws.sh").read_text()

    assert "setup_dependencies.sh" in script


def test_topology_script_defines_namespaces_and_links():
    script = Path("scripts/topology.sh").read_text()
    for name in ["client", "router", "mid_a", "mid_b", "server"]:
        assert name in script
    for iface in ["c-r", "r-c", "r-a", "a-r", "a-s", "s-a", "r-b", "b-r", "b-s", "s-b"]:
        assert iface in script


def test_topology_script_supports_impairment_and_route_controls():
    script = Path("scripts/topology.sh").read_text()
    for command in [
        "impair-a",
        "recover-a",
        "route-a",
        "route-b",
        "add-demo-route",
        "delete-demo-route",
        "start-iperf-server",
        "stop-iperf-server",
        "iperf-probe",
    ]:
        assert command in script
    assert "tc qdisc replace dev r-a root netem" in script
    assert "10.0.99.2/32 via 10.0.10.2 dev r-a" in script
    assert "10.0.99.2/32 via 10.0.20.2 dev r-b" in script
    assert "10.0.1.0/24 via 10.0.11.1 dev s-a" in script
    assert "10.0.1.0/24 via 10.0.21.1 dev s-b" in script
    assert "10.0.50.0/24 via 10.0.20.2 dev r-b" in script
    assert "ip route delete $DEMO_PREFIX 2>/dev/null || true" in script
    assert "iperf3 -s -D" in script
    assert "iperf3 -c 10.0.99.2" in script
    assert "seconds must be an integer from 1 to 60" in script
    assert 'kill "$(cat /tmp/ainet-iperf3.pid)"' in script
    assert "rm -f /tmp/ainet-iperf3.pid" in script
