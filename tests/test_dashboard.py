from pathlib import Path
import json
import time

import pandas as pd
from fastapi.testclient import TestClient

from routing_optimizer.dashboard import create_app
from routing_optimizer.experiment import STRATEGIES
from routing_optimizer.live_metrics import RESULT_COLUMNS, parse_current_route
from routing_optimizer.scenarios import build_scenarios


class KernelRoutes:
    def __init__(self):
        self.commands = []
        self.forward = "a"
        self.reply = "a"

    def __call__(self, command):
        self.commands.append(command)
        if "replace" in command:
            if command[5] == "router":
                self.forward = command[-1][-1]
            else:
                self.reply = command[-1][-1]
        if "get" in command:
            if command[5] == "router":
                return "via 10.0.10.2 dev r-a" if self.forward == "a" else "via 10.0.20.2 dev r-b"
            return "via 10.0.11.1 dev s-a" if self.reply == "a" else "via 10.0.21.1 dev s-b"
        return "ok"


def complete_result_rows(first_row: dict[str, object] | None = None) -> list[dict[str, object]]:
    rows = []
    seen = set()
    if first_row is not None:
        rows.append(first_row)
        seen.add((first_row["scenario_name"], first_row["strategy"]))
    for scenario in build_scenarios():
        for strategy in STRATEGIES:
            key = (scenario.name, strategy)
            if key in seen:
                continue
            rows.append(
                {
                    "scenario_name": scenario.name,
                    "strategy": strategy,
                    "avg_rtt_ms": 55.0,
                    "loss_rate": 0.005,
                    "jitter_ms": 8.0,
                    "throughput_mbps": 25.0,
                    "route_flaps": 1,
                    "sla_violations": 0,
                }
            )
    return rows


def test_dashboard_status_endpoint_contains_paths_scenarios_and_strategies():
    client = TestClient(create_app(mode="live", command_runner=lambda command: "ok"))

    response = client.get("/api/status")

    assert response.status_code == 200
    data = response.json()
    assert data["service_ip"] == "10.0.99.2/32"
    assert set(data["paths"]) == {"path_a", "path_b"}
    assert set(data["strategies"]) == {"static", "rule", "ml"}
    assert "interactive_predictive_degradation" in data["scenarios"]


def test_dashboard_route_endpoints_build_safe_commands():
    kernel = KernelRoutes()
    client = TestClient(create_app(mode="live", command_runner=kernel))

    assert client.post("/api/route/force", json={"path": "path_b"}).status_code == 200
    assert client.post("/api/route/custom", json={"destination_cidr": "10.0.50.0/24", "path": "path_b"}).status_code == 200
    assert client.request("DELETE", "/api/route/custom", json={"destination_cidr": "10.0.50.0/24"}).status_code == 200

    commands = [cmd for cmd in kernel.commands if "get" not in cmd]
    assert kernel.forward == kernel.reply == "b"
    assert commands[0][:2] == ["sudo", "-n"]
    assert commands[0][-4:] == ["via", "10.0.20.2", "dev", "r-b"]
    assert commands[1][:2] == ["sudo", "-n"]
    assert commands[1][-4:] == ["via", "10.0.21.1", "dev", "s-b"]
    assert commands[2][:2] == ["sudo", "-n"]
    assert commands[2][-4:] == ["via", "10.0.20.2", "dev", "r-b"]
    assert commands[3][:2] == ["sudo", "-n"]
    delete_command = " ".join(commands[3])
    assert "ip route delete 10.0.50.0/24" in delete_command
    assert "|| true" in delete_command


def test_dashboard_custom_route_updates_reply_path_for_service_ip():
    kernel = KernelRoutes()
    client = TestClient(create_app(mode="live", command_runner=kernel))

    response = client.post("/api/route/custom", json={"destination_cidr": "10.0.99.2/32", "path": "path_b"})

    assert response.status_code == 200
    commands = [cmd for cmd in kernel.commands if "get" not in cmd]
    assert kernel.forward == kernel.reply == "b"
    assert commands[0][-4:] == ["via", "10.0.20.2", "dev", "r-b"]
    assert commands[1][-4:] == ["via", "10.0.21.1", "dev", "s-b"]


def test_dashboard_custom_delete_rejects_managed_service_route_without_running_command():
    commands = []
    client = TestClient(
        create_app(mode="live", command_runner=lambda command: commands.append(command) or "ok"),
        raise_server_exceptions=False,
    )

    response = client.request("DELETE", "/api/route/custom", json={"destination_cidr": "10.0.99.2/32"})

    assert response.status_code == 400
    assert "Managed service route" in response.json()["detail"]
    assert commands == []


def test_dashboard_route_validation_errors_return_json_400():
    client = TestClient(create_app(mode="live", command_runner=lambda command: "ok"), raise_server_exceptions=False)

    invalid_cidr = client.post("/api/route/custom", json={"destination_cidr": "not-a-cidr", "path": "path_b"})
    invalid_path = client.post("/api/route/force", json={"path": "path_c"})

    assert invalid_cidr.status_code == 400
    assert "Invalid CIDR" in invalid_cidr.json()["detail"]
    assert invalid_path.status_code == 400
    assert "Unknown path" in invalid_path.json()["detail"]


def test_dashboard_topology_controls_call_scripts():
    commands = []
    client = TestClient(create_app(mode="live", command_runner=lambda command: commands.append(command) or "ok"))

    assert client.post("/api/topology/impair-a").status_code == 200
    assert client.post("/api/topology/recover-a").status_code == 200

    assert commands == [
        ["sudo", "-n", "scripts/topology.sh", "impair-a"],
        ["sudo", "-n", "scripts/topology.sh", "recover-a"],
    ]


def test_dashboard_iperf_endpoints_start_stop_and_probe():
    commands = []

    def runner(command):
        commands.append(command)
        if "iperf3" in command and "-J" in command:
            return '{"end":{"sum_received":{"bits_per_second":42500000.0,"retransmits":2}}}'
        return "ok"

    client = TestClient(create_app(mode="live", command_runner=runner))

    assert client.post("/api/iperf/start").status_code == 200
    probe = client.post("/api/iperf/probe", json={"seconds": 3})
    assert probe.status_code == 200
    assert probe.json()["throughput_mbps"] == 42.5
    assert probe.json()["retransmits"] == 2
    assert client.post("/api/iperf/stop").status_code == 200

    assert commands[0][:2] == ["sudo", "-n"]
    assert "iperf3 -s -D" in " ".join(commands[0])
    assert "/tmp/ainet-iperf3.pid" in " ".join(commands[0])
    assert commands[1] == [
        "sudo",
        "-n",
        "ip",
        "netns",
        "exec",
        "client",
        "iperf3",
        "-c",
        "10.0.99.2",
        "-t",
        "3",
        "-J",
    ]
    assert commands[2][:2] == ["sudo", "-n"]
    assert "kill" in " ".join(commands[2])
    assert "/tmp/ainet-iperf3.pid" in " ".join(commands[2])


def test_dashboard_iperf_probe_rejects_invalid_duration_without_running_command():
    commands = []
    client = TestClient(create_app(mode="live", command_runner=lambda command: commands.append(command) or "ok"))

    response = client.post("/api/iperf/probe", json={"seconds": 0})

    assert response.status_code == 400
    assert "iperf probe seconds" in response.json()["detail"]
    assert commands == []


def test_dashboard_iperf_probe_rejects_non_integer_duration_without_running_command():
    commands = []
    client = TestClient(create_app(mode="live", command_runner=lambda command: commands.append(command) or "ok"))

    for payload in [{"seconds": True}, {"seconds": "3"}, {"seconds": 3.5}]:
        response = client.post("/api/iperf/probe", json=payload)

        assert response.status_code == 422
        assert commands == []


def test_dashboard_iperf_probe_returns_json_error_for_malformed_output():
    client = TestClient(create_app(mode="live", command_runner=lambda command: "not json"), raise_server_exceptions=False)

    response = client.post("/api/iperf/probe", json={"seconds": 3})

    assert response.status_code == 502
    assert "Could not parse iperf3 output" in response.json()["detail"]


def test_dashboard_iperf_probe_returns_json_error_for_iperf_error_payload():
    client = TestClient(
        create_app(mode="live", command_runner=lambda command: '{"error":"unable to connect to server"}'),
        raise_server_exceptions=False,
    )

    response = client.post("/api/iperf/probe", json={"seconds": 3})

    assert response.status_code == 502
    assert "iperf3 error" in response.json()["detail"]


def test_dashboard_iperf_probe_returns_json_error_for_invalid_numeric_payload():
    client = TestClient(
        create_app(mode="live", command_runner=lambda command: '{"end":{"sum_received":{"bits_per_second":"NaN","retransmits":0}}}'),
        raise_server_exceptions=False,
    )

    response = client.post("/api/iperf/probe", json={"seconds": 3})

    assert response.status_code == 502
    assert "Invalid iperf3" in response.json()["detail"]


def test_dashboard_command_failures_return_json_errors():
    def runner(command):
        raise RuntimeError("ip netns is not available")

    client = TestClient(create_app(mode="live", command_runner=runner), raise_server_exceptions=False)

    response = client.post("/api/iperf/probe", json={"seconds": 1})

    assert response.status_code == 502
    assert response.json()["detail"] == "ip netns is not available"


def test_dashboard_html_contains_visual_controls():
    html = Path("web/static/dashboard.html").read_text()

    for text in ["Route Status", "Path A", "Path B", "Scenario", "Strategy", "Custom Route"]:
        assert text in html


def test_dashboard_create_app_uses_project_static_assets_outside_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    client = TestClient(create_app(mode="live", command_runner=lambda command: "ok"))
    response = client.get("/")

    assert response.status_code == 200
    assert "Route Status" in response.text


def test_parse_current_route_from_linux_route_output():
    assert parse_current_route("10.0.99.2 via 10.0.20.2 dev r-b src 10.0.20.1") == "path_b"
    assert parse_current_route("10.0.99.2 via 10.0.10.2 dev r-a src 10.0.10.1") == "path_a"
    assert parse_current_route("unreachable 10.0.99.2") == "unknown"


def test_dashboard_metrics_endpoint_exposes_live_observability_shape():
    kernel = KernelRoutes()
    kernel.forward = kernel.reply = "b"
    commands = kernel.commands
    client = TestClient(
        create_app(mode="live",
            command_runner=kernel
        )
    )

    response = client.get("/api/metrics")

    assert response.status_code == 200
    assert commands[0][:2] == ["sudo", "-n"]
    data = response.json()
    assert data["current_route"] == "path_b"
    assert set(data["paths"]) == {"path_a", "path_b"}
    assert {"pps", "bps", "rtt_ms", "loss_rate", "jitter_ms", "throughput_mbps", "prediction"}.issubset(
        data["paths"]["path_a"]
    )
    assert data["paths"]["path_a"]["prediction"] is None


def test_dashboard_metrics_endpoint_merges_ebpf_telemetry_jsonl(tmp_path: Path):
    telemetry_path = tmp_path / "ebpf_metrics.jsonl"
    telemetry_path.write_text(
        json.dumps(
            {
                "timestamp": time.time(),
                "paths": {
                    "path_a": {"pps": 12.5, "bps": 1000.0, "avg_packet_size": 10.0},
                    "path_b": {"pps": 2.0, "bps": 250.0, "avg_packet_size": 15.0},
                },
            }
        )
        + "\n"
    )
    client = TestClient(
        create_app(mode="live",
            command_runner=lambda command: "10.0.99.2 via 10.0.10.2 dev r-a src 10.0.10.1",
            telemetry_path=telemetry_path,
        )
    )

    response = client.get("/api/metrics")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert paths["path_a"]["pps"] == 12.5
    assert paths["path_a"]["bps"] == 1000.0
    assert paths["path_b"]["pps"] == 2.0


def test_dashboard_metrics_endpoint_ignores_invalid_ebpf_telemetry_values(tmp_path: Path):
    telemetry_path = tmp_path / "ebpf_metrics.jsonl"
    telemetry_path.write_text(
        json.dumps(
            {
                "timestamp": time.time(),
                "paths": {
                    "path_a": {
                        "pps": "bad",
                        "bps": 1000.0,
                        "avg_packet_size": "NaN",
                        "packets_total": -1,
                        "bytes_total": "Infinity",
                    },
                    "path_b": {"pps": -2, "bps": -250.0},
                },
            }
        )
        + "\n"
    )
    client = TestClient(
        create_app(mode="live",
            command_runner=lambda command: "10.0.99.2 via 10.0.10.2 dev r-a src 10.0.10.1",
            telemetry_path=telemetry_path,
        ),
        raise_server_exceptions=False,
    )

    response = client.get("/api/metrics")

    assert response.status_code == 200
    paths = response.json()["paths"]
    path_a = paths["path_a"]
    assert path_a["pps"] is None
    assert path_a["bps"] == 1000.0
    assert "avg_packet_size" not in path_a
    assert "packets_total" not in path_a
    assert "bytes_total" not in path_a
    assert paths["path_b"]["pps"] is None
    assert paths["path_b"]["bps"] is None


def test_dashboard_metrics_endpoint_ignores_unreadable_telemetry_path(tmp_path: Path):
    telemetry_path = tmp_path / "ebpf_metrics.jsonl"
    telemetry_path.mkdir()
    client = TestClient(
        create_app(mode="live",
            command_runner=lambda command: "10.0.99.2 via 10.0.10.2 dev r-a src 10.0.10.1",
            telemetry_path=telemetry_path,
        ),
        raise_server_exceptions=False,
    )

    response = client.get("/api/metrics")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert paths["path_a"]["pps"] is None
    assert paths["path_b"]["pps"] is None


def test_dashboard_metrics_endpoint_ignores_non_utf8_telemetry_file(tmp_path: Path):
    telemetry_path = tmp_path / "ebpf_metrics.jsonl"
    telemetry_path.write_bytes(b"\xff\xfe\x00")
    client = TestClient(
        create_app(mode="live",
            command_runner=lambda command: "10.0.99.2 via 10.0.10.2 dev r-a src 10.0.10.1",
            telemetry_path=telemetry_path,
        ),
        raise_server_exceptions=False,
    )

    response = client.get("/api/metrics")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert paths["path_a"]["pps"] is None
    assert paths["path_b"]["pps"] is None


def test_dashboard_results_endpoint_reads_strategy_csv(tmp_path: Path):
    results_path = tmp_path / "strategy_comparison.csv"
    required_row = {
        "scenario_name": "interactive_predictive_degradation",
        "strategy": "ml",
        "avg_rtt_ms": 55.0,
        "loss_rate": 0.005,
        "jitter_ms": 8.0,
        "throughput_mbps": 25.0,
        "route_flaps": 1,
        "sla_violations": 0,
    }
    pd.DataFrame(complete_result_rows(required_row)).to_csv(results_path, index=False)
    client = TestClient(create_app(mode="live", command_runner=lambda command: "ok", results_path=results_path))

    response = client.get("/api/results")

    assert response.status_code == 200
    assert response.json()["rows"][0]["strategy"] == "ml"


def test_dashboard_results_endpoint_generates_missing_strategy_csv(tmp_path: Path):
    results_path = tmp_path / "missing_strategy_comparison.csv"
    client = TestClient(create_app(mode="live", command_runner=lambda command: "ok", results_path=results_path))

    response = client.get("/api/results")

    assert response.status_code == 200
    assert results_path.exists()
    assert response.json()["rows"]


def test_dashboard_results_endpoint_regenerates_invalid_strategy_csv(tmp_path: Path, monkeypatch):
    required_row = {
        "scenario_name": "interactive_predictive_degradation",
        "strategy": "ml",
        "avg_rtt_ms": 55.0,
        "loss_rate": 0.005,
        "jitter_ms": 8.0,
        "throughput_mbps": 25.0,
        "route_flaps": 1,
        "sla_violations": 0,
    }

    def fake_run_simulated_comparison(output_csv):
        pd.DataFrame(complete_result_rows(required_row)).to_csv(output_csv, index=False)
        return []

    monkeypatch.setattr("routing_optimizer.simulation.run_simulated_comparison", fake_run_simulated_comparison)

    valid_row = "interactive_predictive_degradation,ml,55,0.005,8,25,1,0\n"
    for filename, content in {
        "empty.csv": "",
        "header_only.csv": ",".join(RESULT_COLUMNS) + "\n",
        "bad_values.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,bad,bad,bad,bad,bad,bad\n",
        "blank_values.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,,,,,,\n",
        "negative_values.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,-10,-0.5,-1,-2,-3,-1\n",
        "fractional_flaps.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,55,0.005,8,25,1.5,0\n",
        "unknown_strategy.csv": ",".join(RESULT_COLUMNS)
        + "\ninteractive_predictive_degradation,unknown,55,0.005,8,25,1,0\n",
        "unknown_scenario.csv": ",".join(RESULT_COLUMNS) + "\nnot_a_scenario,ml,55,0.005,8,25,1,0\n",
        "partial_matrix.csv": ",".join(RESULT_COLUMNS) + "\n" + valid_row,
        "duplicate_pair.csv": ",".join(RESULT_COLUMNS) + "\n" + valid_row + valid_row,
        "wrong_columns.csv": "not,a,valid,shape\n1,2,3,4\n",
    }.items():
        results_path = tmp_path / filename
        results_path.write_text(content)
        client = TestClient(create_app(mode="live", command_runner=lambda command: "ok", results_path=results_path))

        response = client.get("/api/results")

        assert response.status_code == 200
        rows = response.json()["rows"]
        pairs = {(row["scenario_name"], row["strategy"]) for row in rows}
        assert pairs == {(scenario.name, strategy) for scenario in build_scenarios() for strategy in STRATEGIES}
        assert rows[0]["strategy"] == "ml"
        assert rows[0]["avg_rtt_ms"] == 55.0
        assert rows[0]["route_flaps"] == 1
        assert "not" not in rows[0]


def test_dashboard_static_assets_poll_metrics_and_results():
    html = Path("web/static/dashboard.html").read_text()
    js = Path("web/static/dashboard.js").read_text()

    for element_id in [
        "metrics-grid",
        "results-table",
        "current-route",
        "path-a-pps",
        "path-b-pps",
        "iperf-throughput",
    ]:
        assert element_id in html
    assert "/api/metrics" in js
    assert "/api/results" in js
    assert "/api/iperf/probe" in js
    assert "setInterval" in js


def test_control_endpoint_reports_disabled_without_model():
    client = TestClient(create_app(command_runner=lambda command: "ok"))

    response = client.get("/api/control")

    assert response.status_code == 200
    assert response.json() == {"enabled": False}


def test_control_mutations_return_503_when_disabled():
    client = TestClient(create_app(command_runner=lambda command: "ok"))

    for path, body in [
        ("/api/control/strategy", {"strategy": "ml"}),
        ("/api/control/scenario", {"scenario": "bulk_throughput_tradeoff"}),
        ("/api/control/degrade", None),
        ("/api/control/recover", None),
    ]:
        response = client.post(path, json=body)
        assert response.status_code == 503


def test_simulation_never_calls_kernel_even_for_privileged_endpoints(tmp_path):
    commands = []
    client = TestClient(create_app(mode='simulation', command_runner=lambda cmd: commands.append(cmd)))
    assert client.get('/api/metrics').status_code == 200
    for endpoint, payload in [
        ('/api/route/force', {'path': 'path_b'}),
        ('/api/topology/impair-a', None),
        ('/api/iperf/start', None),
        ('/api/route/custom', {'destination_cidr': '10.0.50.0/24', 'path': 'path_a'}),
    ]:
        assert client.post(endpoint, json=payload).status_code in (409, 503)
    assert commands == []


def test_missing_and_stale_measurements_do_not_become_fake_predictions(tmp_path):
    from routing_optimizer.live_metrics import build_metrics_snapshot

    path = tmp_path / 'metrics.jsonl'
    missing = build_metrics_snapshot('', path)
    assert missing['paths']['path_a']['rtt_ms'] is None
    assert missing['paths']['path_a']['prediction'] is None
    path.write_text(json.dumps({'timestamp': 1, 'paths': {'path_a': {'pps': 12}}}) + '\n')
    stale = build_metrics_snapshot('', path)
    assert stale['telemetry_status'] == 'stale'
    assert stale['updated_at'] == 1
    assert stale['paths']['path_a']['pps'] is None
    path.write_text('[]\nnull\n{"paths":')
    assert build_metrics_snapshot('', path)['telemetry_status'] == 'missing'
