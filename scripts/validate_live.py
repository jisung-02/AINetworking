#!/usr/bin/env python3
"""Run after topology setup, iperf server, and observer startup on Ubuntu."""
import argparse
from pathlib import Path
import json
import platform
import time
import uuid

from routing_optimizer.collection import collect_snapshot, run_probe_command, read_measurement_logs
from routing_optimizer.model import train_measured_model, load_model
from routing_optimizer.measured_control import MeasuredController
from routing_optimizer.observer import write_jsonl_sample
from routing_optimizer.routes import apply_service_route, read_service_route


def impair(delay):
    run_probe_command(['sudo', '-n', 'ip', 'netns', 'exec', 'router', 'tc', 'qdisc',
                       'replace', 'dev', 'r-a', 'root', 'netem', 'delay', f'{delay}ms'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('logs/live-validation'))
    parser.add_argument('--reuse-model', type=Path, help='Repeat only held-out validation with a saved measured model')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    train_log = args.output / 'train.jsonl'
    eval_log = args.output / 'eval.jsonl'
    model_path = args.output / 'measured_model.joblib'
    observer = Path('logs/ebpf_metrics.jsonl')
    if train_log.exists() or eval_log.exists():
        parser.error('Use a new output directory for each validation run')
    apply_service_route('path_a', run_probe_command)
    summary = {'kernel': platform.release(), 'started_at': time.time()}
    try:
        if args.reuse_model:
            model_path = args.reuse_model
        else:
            for delay in (10, 60, 130):
                impair(delay)
                run_id = str(uuid.uuid4())
                print(f'Training measurements: path A delay {delay} ms', flush=True)
                for _ in range(9):
                    record = collect_snapshot(observer, run_id=run_id)
                    write_jsonl_sample(train_log, record)
                    if record['errors']:
                        raise RuntimeError(record['errors'])
            summary['training'] = train_measured_model([train_log], model_path)
        model = load_model(model_path)
        summary['training'] = model.routing_metadata
        controller = MeasuredController(model, lambda: read_service_route(run_probe_command),
                                        lambda route: apply_service_route(route, run_probe_command))
        controller.resume()
        run_id = str(uuid.uuid4())
        print('Held-out measured control: new run, 110 ms impairment', flush=True)
        impair(110)
        states = []
        for _ in range(10):
            record = collect_snapshot(observer, run_id=run_id)
            write_jsonl_sample(eval_log, record)
            state = controller.tick(record)
            states.append(state)
            print(json.dumps({'route': state['current_route'], 'reason': state['decision']['reason'], 'error': state['error']}), flush=True)
            if state['error']:
                raise RuntimeError(state['error'])
        summary['evaluation_run_id'] = run_id
        summary['final_state'] = states[-1]
        summary['kernel_route'] = read_service_route(run_probe_command)
        summary['verified_switch'] = states[-1]['switches'] > 0 and summary['kernel_route'] == 'path_b'
        if not summary['verified_switch']:
            raise RuntimeError('ML did not produce a verified switch; inspect measured data/model')
        controller.force_route('path_a')
        summary['manual_override'] = controller.state()['paused'] and read_service_route(run_probe_command) == 'path_a'
        stale = controller.tick(record, now=record['timestamp'] + 10)
        summary['stale_reason'] = stale['decision']['reason']
        records = read_measurement_logs(([train_log] if train_log.exists() else []) + [eval_log])
        summary['samples'] = len(records)
        summary['probe_errors'] = sum(bool(record['errors']) for record in records)
        summary['observed_packets'] = {name: max(record['paths'][name].get('packets_total', 0) for record in records)
                                       for name in ('path_a', 'path_b')}
    finally:
        impair(10)
        apply_service_route('path_a', run_probe_command)
        summary['finished_at'] = time.time()
        (args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
