"""Per-path active probes plus eBPF counters, without moving the service route."""
import argparse
import json
import os
import math
from pathlib import Path
import subprocess
import time
import uuid

from routing_optimizer.config import PATHS
from routing_optimizer.dataset import TRAFFIC_TYPES
from routing_optimizer.live_metrics import default_path_metrics, load_latest_record, telemetry_status
from routing_optimizer.measure import parse_ping_summary, parse_iperf_summary, build_iperf_client_command
from routing_optimizer.observer import CounterSnapshot, compute_rate_sample, write_jsonl_sample
from routing_optimizer.routes import privileged_command, read_service_route


SOURCES = {'pps': 'eBPF', 'bps': 'eBPF', 'rtt_ms': 'ping', 'loss_rate': 'ping',
           'jitter_ms': 'ping RTT mdev (proxy)', 'throughput_mbps': 'iperf3 active probe'}


def run_probe_command(command):
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            timeout=12, check=False, env={**os.environ, 'LC_ALL': 'C'})
    # A valid ping with 100% loss exits 1 and is still a measurement.
    if result.returncode and not ('ping' in command and result.returncode == 1):
        raise RuntimeError(result.stdout.strip() or f'Command exited {result.returncode}')
    return result.stdout


def collect_snapshot(observer_path, command_runner=run_probe_command,
                     traffic_type='interactive', run_id=None):
    if traffic_type not in TRAFFIC_TYPES:
        raise ValueError('Invalid traffic type')
    started = time.time()
    before = load_latest_record(observer_path)
    paths, errors = {}, {}
    for name, path in PATHS.items():
        metrics = default_path_metrics(name)
        metrics.pop('prediction')
        try:
            ping = parse_ping_summary(command_runner(privileged_command([
                'ip', 'netns', 'exec', 'router', 'ping', '-n', '-c', '3', '-i', '0.2', '-w', '2', path.probe_target])))
            metrics.update(rtt_ms=ping.avg_rtt_ms, loss_rate=ping.loss_rate, jitter_ms=ping.jitter_ms)
            iperf = parse_iperf_summary(command_runner(privileged_command(
                build_iperf_client_command('router', path.probe_target, 1))))
            metrics['throughput_mbps'] = iperf.throughput_mbps
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            errors[name] = str(exc)
        paths[name] = metrics
    observer = load_latest_record(observer_path)
    try:
        if telemetry_status(observer) != 'fresh' or not before or not 0 <= started - before['timestamp'] <= 5:
            raise ValueError('missing or stale eBPF counters')
        previous, current_counters = {}, {}
        for name in paths:
            snapshots = []
            for record in (before, observer):
                values = [record['paths'][name][field] for field in ('packets_total', 'bytes_total')]
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in values):
                    raise ValueError('invalid eBPF totals')
                snapshots.append(CounterSnapshot(*values))
            previous[name], current_counters[name] = snapshots
            if snapshots[1].packets < snapshots[0].packets or snapshots[1].bytes < snapshots[0].bytes:
                raise ValueError('eBPF observer restarted during probes')
        rates = compute_rate_sample(previous, current_counters, observer['timestamp'] - before['timestamp'])
        for name in paths:
            paths[name].update(rates[name])
    except (KeyError, TypeError, ValueError) as exc:
        errors['ebpf'] = str(exc)
    try:
        current = read_service_route(command_runner)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        current, errors['route'] = 'unknown', str(exc)
    return {'timestamp': time.time(), 'started_at': started, 'source': 'measured', 'sources': SOURCES,
            'observer_timestamp': observer.get('timestamp'), 'observer_window_start': before.get('timestamp'), 'run_id': run_id or str(uuid.uuid4()),
            'traffic_type': traffic_type, 'current_route': current, 'paths': paths, 'errors': errors}


def read_measurement_logs(paths):
    records = []
    for path in paths:
        with Path(path).open() as handle:
            for line_number, line in enumerate(handle, 1):
                try:
                    record = json.loads(line)
                except ValueError as exc:
                    raise ValueError(f'{path}:{line_number}: invalid JSON record') from exc
                if not isinstance(record, dict):
                    raise ValueError(f'{path}:{line_number}: expected an object')
                records.append(record)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observer', type=Path, default=Path('logs/ebpf_metrics.jsonl'))
    parser.add_argument('--output', type=Path, default=Path('logs/measured.jsonl'))
    parser.add_argument('--duration', type=float, default=60)
    parser.add_argument('--traffic-type', choices=sorted(TRAFFIC_TYPES), default='interactive')
    args = parser.parse_args()
    if not math.isfinite(args.duration) or args.duration <= 0:
        parser.error('duration must be finite and positive')
    run_id = str(uuid.uuid4())
    deadline = time.monotonic() + args.duration
    while time.monotonic() < deadline:
        sample = collect_snapshot(args.observer, traffic_type=args.traffic_type, run_id=run_id)
        write_jsonl_sample(args.output, sample)
        print(json.dumps({'timestamp': sample['timestamp'], 'run_id': run_id, 'errors': sample['errors']}), flush=True)


if __name__ == '__main__':
    main()
