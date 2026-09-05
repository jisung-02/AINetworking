"""Held-out seed comparison and measured-run prediction validation."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import random

import numpy as np
import pandas as pd

from routing_optimizer.dataset import FEATURE_COLUMNS, TARGET_COLUMNS, build_measured_rows
from routing_optimizer.experiment import result_to_record
from routing_optimizer.model import train_model_from_frame, workload_utility, load_model
from routing_optimizer.scenarios import build_scenarios
from routing_optimizer.simulation import (SWITCHING_PENALTY, TRAIN_SEEDS, EVAL_STEPS, WINDOW, HORIZON, _seed_for, _feature_row,
                                          build_training_frame, scenario_environment, simulate_strategy)

TUNING_SEEDS = (7, 8)


def validate_eval_seeds(seeds):
    if not seeds or len(set(seeds)) != len(seeds) or set(seeds) & set((*TRAIN_SEEDS, *TUNING_SEEDS)):
        raise ValueError('Evaluation seeds must be unique and held out from training and tuning')
    return seeds


def prediction_errors(model, frame):
    predicted = model.predict(frame[FEATURE_COLUMNS])
    errors = np.abs(predicted - frame[TARGET_COLUMNS].to_numpy())
    return {column: float(value) for column, value in zip(TARGET_COLUMNS, errors.mean(axis=0))}


def evaluate_measured(model_path, log_paths):
    from routing_optimizer.collection import read_measurement_logs
    model = load_model(model_path)
    metadata = getattr(model, 'routing_metadata', {})
    records = read_measurement_logs(log_paths)
    runs = {r.get('run_id') for r in records}
    if metadata.get('source') != 'measured' or runs & set(metadata.get('run_ids', [])):
        raise ValueError('Measured evaluation must use runs held out from measured training')
    rows = build_measured_rows(records)
    if not rows:
        raise ValueError('No complete measured evaluation windows')
    return {'source': 'measured', 'run_ids': sorted(runs), 'rows': len(rows),
            'prediction_mae': prediction_errors(model, pd.DataFrame([asdict(row) for row in rows]))}


def policy_score(result, traffic_type):
    cost = workload_utility({'next_5s_rtt': result.avg_rtt_ms, 'next_5s_loss': result.loss_rate,
                             'next_5s_jitter': result.jitter_ms, 'next_5s_throughput': result.throughput_mbps},
                            traffic_type)
    switches = sum(a != b for a, b in zip(result.route_history, result.route_history[1:]))
    return cost + SWITCHING_PENALTY * switches


def run_benchmark(seeds, output_dir):
    validate_eval_seeds(seeds)
    output_dir.mkdir(parents=True, exist_ok=True)
    model = train_model_from_frame(build_training_frame())
    scenarios = build_scenarios()
    # Tune only on validation seeds, using exactly the workload cost ML uses.
    def score(parameters):
        cooldown, penalty = parameters
        cost = 0
        for scenario in scenarios:
            for seed in TUNING_SEEDS:
                result = simulate_strategy(scenario, 'rule_tuned', model, seed, cooldown, penalty)
                cost += policy_score(result, scenario.traffic_type)
        return cost
    parameters = min([(c, p) for c in (3., 5., 10.) for p in (4., 8., 16.)], key=score)
    records, prediction_rows = [], []
    for seed in seeds:
        for stress in (1.0, 1.25):
            for scenario in scenarios:
                for strategy in ('static', 'rule', 'rule_tuned', 'ml'):
                    kwargs = dict(zip(('cooldown_seconds', 'switching_penalty'), parameters)) if strategy == 'rule_tuned' else {}
                    result = simulate_strategy(scenario, strategy, model, seed, stress=stress, **kwargs)
                    records.append({**result_to_record(result), 'seed': seed, 'stress': stress,
                                    'sla_violation_rate': result.sla_violation_rate})
                paths = scenario_environment(scenario.name, EVAL_STEPS, random.Random(_seed_for(seed, scenario.name)))
                for name, path in zip(('path_a', 'path_b'), paths):
                    for point in path:
                        point['rtt'] *= stress
                        point['jitter'] *= stress
                        point['throughput'] /= stress
                    for t in range(WINDOW, EVAL_STEPS-HORIZON):
                        feature = _feature_row(path[t-WINDOW:t], scenario.traffic_type, name, float(t-WINDOW))
                        future = path[t:t+HORIZON]
                        targets = dict(zip(TARGET_COLUMNS, [float(np.mean([p[key] for p in future]))
                                                           for key in ('rtt', 'loss', 'jitter', 'throughput')]))
                        prediction_rows.append({**feature, **targets})
    frame = pd.DataFrame(records)
    frame.to_csv(output_dir / 'benchmark_runs.csv', index=False)
    metrics = ['avg_rtt_ms', 'loss_rate', 'jitter_ms', 'throughput_mbps', 'route_flaps', 'sla_violation_rate']
    summary = frame.groupby(['scenario_name', 'stress', 'strategy'])[metrics].agg(['mean', 'std'])
    summary.to_csv(output_dir / 'benchmark_summary.csv')
    metadata = {'source': 'synthetic', 'training_seeds': list(TRAIN_SEEDS), 'tuning_seeds': list(TUNING_SEEDS),
                'evaluation_seeds': seeds, 'stress_multipliers': [1., 1.25],
                'rule_tuned': {'cooldown_seconds': parameters[0], 'switching_penalty': parameters[1]},
                'prediction_mae': prediction_errors(model, pd.DataFrame(prediction_rows)),
                'note': 'Tree spread is a heuristic, not calibrated confidence. Synthetic performance does not establish real-network superiority.'}
    (output_dir / 'benchmark.json').write_text(json.dumps(metadata, indent=2) + '\n')
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, nargs='+', default=[20, 21, 22, 23, 24])
    parser.add_argument('--output', type=Path, default=Path('reports/evaluation'))
    parser.add_argument('--measured-log', action='append', type=Path)
    parser.add_argument('--model', type=Path, default=Path('models/measured_model.joblib'))
    args = parser.parse_args()
    try:
        if args.measured_log:
            result = evaluate_measured(args.model, args.measured_log)
            args.output.mkdir(parents=True, exist_ok=True)
            (args.output / 'measured_evaluation.json').write_text(json.dumps(result, indent=2) + '\n')
        else:
            result = run_benchmark(args.seeds, args.output)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
