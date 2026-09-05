import json

import pytest

from routing_optimizer.measure import (
    build_iperf_client_command,
    build_iperf_server_command,
    build_iperf_stop_command,
    parse_iperf_summary,
    parse_ping_summary,
    ping_from_namespace,
)


PING_OUTPUT = """
5 packets transmitted, 4 received, 20% packet loss, time 4008ms
rtt min/avg/max/mdev = 25.000/31.250/40.000/6.100 ms
"""


def test_parse_ping_summary_includes_loss_avg_rtt_and_jitter():
    result = parse_ping_summary(PING_OUTPUT)

    assert result.transmitted == 5
    assert result.received == 4
    assert result.loss_rate == 0.20
    assert result.avg_rtt_ms == 31.250
    assert result.jitter_ms == 6.100


def test_parse_ping_summary_accepts_error_count_in_packet_line():
    output = "5 packets transmitted, 0 received, +5 errors, 100% packet loss, time 4095ms\n"

    result = parse_ping_summary(output)

    assert result.transmitted == 5
    assert result.received == 0
    assert result.loss_rate == 1.0
    assert result.avg_rtt_ms == 9999.0


def test_parse_ping_summary_rejects_missing_rtt_when_packets_were_received():
    output = "5 packets transmitted, 4 received, 20% packet loss, time 4095ms\n"

    with pytest.raises(ValueError, match="RTT summary"):
        parse_ping_summary(output)


def test_parse_ping_summary_accepts_bsd_round_trip_output():
    output = """
5 packets transmitted, 5 packets received, 0% packet loss
round-trip min/avg/max/stddev = 1.0/2.0/3.0/0.5 ms
"""

    result = parse_ping_summary(output)

    assert result.transmitted == 5
    assert result.received == 5
    assert result.loss_rate == 0.0
    assert result.avg_rtt_ms == 2.0
    assert result.jitter_ms == 0.5


def test_parse_ping_summary_rejects_impossible_packet_metrics():
    invalid_outputs = [
        "5 packets transmitted, 6 received, 0% packet loss, time 4008ms\n"
        "rtt min/avg/max/mdev = 1.0/2.0/3.0/0.5 ms\n",
        "5 packets transmitted, 0 received, 0% packet loss, time 4008ms\n",
        "5 packets transmitted, 0 received, 120% packet loss, time 4008ms\n",
        "0 packets transmitted, 0 received, 0% packet loss, time 0ms\n",
    ]

    for output in invalid_outputs:
        with pytest.raises(ValueError, match="Invalid ping packet summary"):
            parse_ping_summary(output)


def test_parse_iperf_summary_uses_sum_received_throughput():
    output = json.dumps(
        {
            "end": {
                "sum_received": {
                    "bits_per_second": 42_500_000.0,
                    "retransmits": 3,
                }
            }
        }
    )

    result = parse_iperf_summary(output)

    assert result.throughput_mbps == 42.5
    assert result.retransmits == 3


def test_parse_iperf_summary_rejects_iperf_error_payload():
    with pytest.raises(ValueError, match="iperf3 error"):
        parse_iperf_summary(json.dumps({"error": "unable to connect to server"}))


def test_parse_iperf_summary_rejects_missing_throughput_summary():
    with pytest.raises(ValueError, match="Could not find iperf3 throughput summary"):
        parse_iperf_summary(json.dumps({"end": {}}))


def test_parse_iperf_summary_rejects_unexpected_json_shapes():
    invalid_payloads = [
        [],
        "ok",
        {"end": []},
        {"end": {"sum_received": []}},
        {"end": {"sum_received": {"bits_per_second": 1000}, "sum_sent": []}},
    ]

    for payload in invalid_payloads:
        with pytest.raises(ValueError, match="iperf3 output shape"):
            parse_iperf_summary(json.dumps(payload))


def test_parse_iperf_summary_rejects_invalid_numeric_values():
    invalid_payloads = [
        {"end": {"sum_received": {"bits_per_second": "NaN", "retransmits": 0}}},
        {"end": {"sum_received": {"bits_per_second": "Infinity", "retransmits": 0}}},
        {"end": {"sum_received": {"bits_per_second": -1, "retransmits": 0}}},
        {"end": {"sum_received": {"bits_per_second": 1000, "retransmits": -1}}},
        {"end": {"sum_received": {"bits_per_second": 1000, "retransmits": 1.5}}},
    ]

    for payload in invalid_payloads:
        with pytest.raises(ValueError, match="Invalid iperf3"):
            parse_iperf_summary(json.dumps(payload))


def test_build_iperf_client_command_runs_json_probe_in_namespace():
    assert build_iperf_client_command("client", "10.0.99.2", seconds=3) == [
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


def test_build_iperf_client_command_rejects_unsafe_durations():
    for seconds in [0, -1, 61]:
        with pytest.raises(ValueError, match="iperf probe seconds"):
            build_iperf_client_command("client", "10.0.99.2", seconds=seconds)


def test_build_iperf_client_command_rejects_non_integer_durations():
    for seconds in [True, 3.5, "3", float("nan"), float("inf")]:
        with pytest.raises(ValueError, match="iperf probe seconds"):
            build_iperf_client_command("client", "10.0.99.2", seconds=seconds)


def test_build_iperf_server_and_stop_commands_run_in_server_namespace():
    server_command = build_iperf_server_command("server")
    stop_command = build_iperf_stop_command("server")
    server_command_text = " ".join(server_command)

    assert server_command[:4] == ["ip", "netns", "exec", "server"]
    assert "sh -c" in server_command_text
    assert "kill" in server_command_text
    assert "iperf3 -s -D" in server_command_text
    assert "/tmp/ainet-iperf3.pid" in server_command_text
    assert "/tmp/ainet-iperf3.log" in server_command_text
    assert stop_command[:4] == ["ip", "netns", "exec", "server"]
    stop_command_text = " ".join(stop_command)
    assert "kill" in stop_command_text
    assert "/tmp/ainet-iperf3.pid" in stop_command_text
    assert "rm -f" in stop_command_text


def test_ping_from_namespace_rejects_invalid_probe_arguments_without_running_command(monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr("routing_optimizer.measure.subprocess.run", fake_run)

    invalid_arguments = [
        {"count": 0, "timeout_seconds": 8},
        {"count": -1, "timeout_seconds": 8},
        {"count": True, "timeout_seconds": 8},
        {"count": "5", "timeout_seconds": 8},
        {"count": 5, "timeout_seconds": 0},
        {"count": 5, "timeout_seconds": -1},
        {"count": 5, "timeout_seconds": True},
        {"count": 5, "timeout_seconds": "8"},
    ]

    for arguments in invalid_arguments:
        with pytest.raises(ValueError, match="ping probe"):
            ping_from_namespace("client", "10.0.99.2", **arguments)

    assert calls == []


def test_collection_probes_each_path_without_switching_service_route(tmp_path, monkeypatch):
    import json
    import time
    from routing_optimizer.collection import collect_snapshot

    telemetry = tmp_path / 'ebpf.jsonl'
    monkeypatch.setattr('routing_optimizer.collection.time.time', lambda: 100.)
    telemetry.write_text(json.dumps({'timestamp': 98., 'paths': {
        p: {'packets_total': 10, 'bytes_total': 100} for p in ('path_a', 'path_b')}}) + '\n')
    commands = []
    def runner(command):
        commands.append(command)
        if 'ping' in command:
            telemetry.write_text(json.dumps({'timestamp': 100., 'paths': {
                p: {'pps': 999., 'bps': 999., 'packets_total': 50, 'bytes_total': 500}
                for p in ('path_a', 'path_b')}}) + '\n')
            return '3 packets transmitted, 3 received, 0% packet loss\nrtt min/avg/max/mdev = 1/20/25/2 ms'
        if 'iperf3' in command:
            return '{"end":{"sum_received":{"bits_per_second":10000000}}}'
        if 'router' in command:
            return 'via 10.0.10.2 dev r-a'
        return 'via 10.0.11.1 dev s-a'
    record = collect_snapshot(telemetry, runner, 'interactive', 'run-1')
    assert record['source'] == 'measured'
    assert record['paths']['path_a']['rtt_ms'] == 20.
    assert record['paths']['path_b']['throughput_mbps'] == 10.
    assert record['paths']['path_a']['pps'] == 20.
    probes = [cmd for cmd in commands if 'ping' in cmd or 'iperf3' in cmd]
    assert any('10.0.11.2' in cmd for cmd in probes)
    assert any('10.0.21.2' in cmd for cmd in probes)
    assert all('replace' not in cmd for cmd in commands)
