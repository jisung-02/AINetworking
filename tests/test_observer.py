import json
from pathlib import Path

import pytest

from routing_optimizer.observer import (
    CounterSnapshot,
    compute_rate_sample,
    compute_slope,
    read_bpf_counters,
    render_bpf_program,
    validate_observer_interval,
    write_jsonl_sample,
)


def test_compute_rate_sample_from_counter_delta():
    previous = {
        "path_a": CounterSnapshot(packets=100, bytes=10_000),
        "path_b": CounterSnapshot(packets=50, bytes=5_000),
    }
    current = {
        "path_a": CounterSnapshot(packets=160, bytes=19_000),
        "path_b": CounterSnapshot(packets=80, bytes=9_800),
    }

    sample = compute_rate_sample(previous, current, interval_seconds=2.0)

    assert sample["path_a"]["pps"] == 30.0
    assert sample["path_a"]["bps"] == 36_000.0
    assert sample["path_a"]["avg_packet_size"] == 150.0
    assert sample["path_b"]["pps"] == 15.0


def test_compute_rate_sample_rejects_invalid_interval():
    previous = {"path_a": CounterSnapshot(packets=100, bytes=10_000)}
    current = {"path_a": CounterSnapshot(packets=160, bytes=19_000)}

    for interval in [0.0, -1.0, float("nan"), float("inf")]:
        with pytest.raises(ValueError, match="observer interval"):
            compute_rate_sample(previous, current, interval)


def test_compute_slope_uses_first_and_last_values_over_time():
    assert compute_slope([20.0, 30.0, 50.0, 80.0], window_seconds=6.0) == 10.0


def test_validate_observer_interval_rejects_zero_or_negative_values():
    for interval in [0.0, -1.0, float("nan"), float("inf")]:
        with pytest.raises(ValueError, match="observer interval"):
            validate_observer_interval(interval)


def test_observer_cli_rejects_invalid_interval_without_traceback(monkeypatch, capsys):
    from routing_optimizer import observer

    monkeypatch.setattr("sys.argv", ["observer", "--interval", "nan"])

    with pytest.raises(SystemExit) as exc:
        observer.main()

    captured = capsys.readouterr()
    assert exc.value.code == 2
    assert "observer interval must be a finite value greater than 0 seconds" in captured.err
    assert "Traceback" not in captured.err


def test_observer_cli_reports_missing_bcc_without_traceback(monkeypatch, capsys):
    from routing_optimizer import observer

    def missing_bcc(*args, **kwargs):
        raise ModuleNotFoundError("No module named 'bcc'")

    monkeypatch.setattr("sys.argv", ["observer"])
    monkeypatch.setattr(observer, "run_observer", missing_bcc)

    with pytest.raises(SystemExit) as exc:
        observer.main()

    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert "bcc" in captured.err
    assert "scripts/setup_dependencies.sh" in captured.err
    assert "Traceback" not in captured.err


def test_bpf_program_contains_two_path_functions():
    program = render_bpf_program()

    assert "int count_path_a" in program
    assert "int count_path_b" in program
    assert "BPF_HASH(stats" in program


def test_read_bpf_counters_ignores_unknown_map_keys():
    class Key:
        def __init__(self, value):
            self.value = value

    class Value:
        def __init__(self, packets, bytes):
            self.packets = packets
            self.bytes = bytes

    bpf = {
        "stats": {
            Key(0): Value(10, 1000),
            Key(1): Value(20, 2000),
            Key(99): Value(999, 999_000),
        }
    }

    counters = read_bpf_counters(bpf)

    assert counters["path_a"] == CounterSnapshot(packets=10, bytes=1000)
    assert counters["path_b"] == CounterSnapshot(packets=20, bytes=2000)


def test_write_jsonl_sample_appends_observer_payload(tmp_path):
    path = tmp_path / "ebpf_metrics.jsonl"
    payload = {"timestamp": 123.0, "paths": {"path_a": {"pps": 1.0, "bps": 8.0}}}

    write_jsonl_sample(path, payload)

    assert json.loads(path.read_text().strip()) == payload


def test_run_observer_script_feeds_dashboard_jsonl():
    script_path = Path("scripts/run_observer.sh")
    script = script_path.read_text()

    assert "ip netns exec router" in script
    assert "PYTHONPATH=src" in script
    assert "routing_optimizer.observer" in script
    assert 'OUTPUT_JSONL="${OUTPUT_JSONL:-logs/ebpf_metrics.jsonl}"' in script
    assert '--output-jsonl "$OUTPUT_JSONL"' in script
    assert "mkdir -p logs" in script
    assert script_path.stat().st_mode & 0o111


def test_observer_rates_use_elapsed_time_including_scheduler_delay(monkeypatch, capsys):
    import sys
    from types import SimpleNamespace
    from routing_optimizer import observer

    class BPF:
        SOCKET_FILTER = 1
        def __init__(self, **kwargs): pass
        def load_func(self, *args): return None
        def attach_raw_socket(self, *args): pass
    monkeypatch.setitem(sys.modules, 'bcc', SimpleNamespace(BPF=BPF))
    counters = iter([{'path_a': CounterSnapshot(0, 0)}, {'path_a': CounterSnapshot(10, 100)}])
    monkeypatch.setattr(observer, 'read_bpf_counters', lambda bpf: next(counters))
    clock = iter([10., 12.5])
    monkeypatch.setattr(observer.time, 'monotonic', lambda: next(clock))
    sleeps = iter([None])
    def sleep(_):
        try: next(sleeps)
        except StopIteration: raise KeyboardInterrupt
    monkeypatch.setattr(observer.time, 'sleep', sleep)
    with pytest.raises(KeyboardInterrupt):
        observer.run_observer('a', 'b', 1.)
    assert json.loads(capsys.readouterr().out)['paths']['path_a']['pps'] == 4.
