"""End-to-end, model-driven strategy comparison.

This module replaces the old hard-coded result table. It builds a synthetic but
*dynamic and noisy* network environment per scenario, trains the real ML model
on a set of training rollouts, then runs the static / rule / ML controllers over
a separate held-out evaluation rollout. The reported metrics are whatever each
controller actually experiences -- the ML advantage emerges from prediction +
workload utility + cooldown/penalties, it is never assumed.

Key properties that keep the comparison honest:

- Train / eval split: the model is trained on rollouts produced with one set of
  RNG seeds and evaluated on a *different* seed it has never seen, so this is a
  generalization test, not memorization.
- Noise: every metric carries Gaussian noise, so predictions are imperfect and
  the random forest's per-tree spread (the confidence penalty) is meaningful.
- All three strategies are evaluated on the identical eval rollout (same seed),
  so differences come from the controller, not from luck.

The environment is synthetic because there is no live kernel in unit tests or
the quick demo, but the *decisions* and therefore the *results* are produced by
the same code paths used on real telemetry.
"""

from dataclasses import asdict
from pathlib import Path
import argparse
import math
import random
import zlib

import pandas as pd

from routing_optimizer.controller import (
    DecisionContext,
    PathMetrics,
    choose_ml_route,
    choose_rule_route,
    choose_static_route,
)
from routing_optimizer.dataset import TelemetrySample, build_training_row, mean
from routing_optimizer.experiment import STRATEGIES, ExperimentResult
from routing_optimizer.model import (
    predict_with_uncertainty,
    prediction_uncertainty_cost,
    train_model_from_frame,
    workload_utility,
)
from routing_optimizer.observer import compute_slope
from routing_optimizer.scenarios import Scenario, build_scenarios


DT = 1.0
WINDOW = 10
HORIZON = 5
TRAIN_STEPS = 80
EVAL_STEPS = 40
TRAIN_SEEDS = (1, 2, 3, 4, 5, 6)
EVAL_SEED = 0  # disjoint from TRAIN_SEEDS: the eval rollout is never trained on
COOLDOWN_SECONDS = 5.0
SWITCHING_PENALTY = 8.0


PathTruth = list[dict[str, float]]


def _seed_for(base_seed: int, scenario_name: str) -> int:
    # Deterministic across runs (unlike hash() on str, which is randomized).
    return base_seed * 1000 + zlib.crc32(scenario_name.encode()) % 997


def _pos(rng: random.Random, value: float, sigma: float, floor: float = 0.0) -> float:
    return max(floor, value + rng.gauss(0.0, sigma))


def _point(rtt: float, loss: float, jitter: float, throughput: float, pps: float, bps: float) -> dict[str, float]:
    return {"rtt": rtt, "loss": min(1.0, max(0.0, loss)), "jitter": jitter, "throughput": throughput, "pps": pps, "bps": bps}


def scenario_environment(name: str, steps: int, rng: random.Random) -> tuple[PathTruth, PathTruth]:
    """Generate one noisy rollout of the per-step true metrics for both paths.

    Dynamics are deterministic in shape (the scenario story) but every value
    carries Gaussian noise drawn from ``rng``. bulk and realtime now drift over
    time so the model's next-window prediction does real work rather than just
    reading a constant.
    """
    path_a: PathTruth = []
    path_b: PathTruth = []
    for t in range(steps):
        if name == "interactive_predictive_degradation":
            ramp = max(0, t - 10)
            path_a.append(
                _point(
                    rtt=_pos(rng, 20.0 + ramp * 7.0, 2.0),
                    loss=_pos(rng, max(0.0, t - 12) * 0.012, 0.002),
                    jitter=_pos(rng, 10.0 + ramp * 1.2, 1.0),
                    throughput=_pos(rng, max(5.0, 20.0 - ramp * 0.3), 1.0),
                    pps=_pos(rng, 120.0, 8.0),
                    bps=_pos(rng, 900_000.0, 40_000.0),
                )
            )
            path_b.append(
                _point(
                    rtt=_pos(rng, 35.0, 2.0),
                    loss=_pos(rng, 0.0, 0.001),
                    jitter=_pos(rng, 8.0, 1.0),
                    throughput=_pos(rng, 20.0, 1.0),
                    pps=_pos(rng, 120.0, 8.0),
                    bps=_pos(rng, 850_000.0, 40_000.0),
                )
            )
        elif name == "bulk_throughput_tradeoff":
            path_a.append(
                _point(
                    rtt=_pos(rng, 15.0 + 3.0 * math.sin(t * 0.3), 1.5),
                    loss=_pos(rng, 0.01, 0.002),
                    jitter=_pos(rng, 5.0, 0.8),
                    throughput=_pos(rng, 20.0 + 3.0 * math.sin(t * 0.5), 1.5),
                    pps=_pos(rng, 320.0, 15.0),
                    bps=_pos(rng, 20_000_000.0, 800_000.0),
                )
            )
            path_b.append(
                _point(
                    rtt=_pos(rng, 45.0 + 5.0 * math.sin(t * 0.2), 2.0),
                    loss=_pos(rng, 0.0, 0.001),
                    jitter=_pos(rng, 8.0, 1.0),
                    throughput=_pos(rng, 80.0 + 8.0 * math.sin(t * 0.4), 3.0),
                    pps=_pos(rng, 320.0, 15.0),
                    bps=_pos(rng, 80_000_000.0, 3_000_000.0),
                )
            )
        elif name == "realtime_jitter_loss_stability":
            wobble = (math.sin(t * 0.9) + 1.0) / 2.0  # 0..1
            path_a.append(
                _point(
                    rtt=_pos(rng, 40.0 + 5.0 * math.sin(t * 0.4), 2.0),
                    loss=_pos(rng, 0.005 + wobble * 0.03, 0.003),
                    jitter=_pos(rng, 6.0 + wobble * 34.0, 2.0),
                    throughput=_pos(rng, 8.0, 0.5),
                    pps=_pos(rng, 200.0, 10.0),
                    bps=_pos(rng, 3_000_000.0, 120_000.0),
                )
            )
            path_b.append(
                _point(
                    rtt=_pos(rng, 60.0, 2.0),
                    loss=_pos(rng, 0.002, 0.001),
                    jitter=_pos(rng, 8.0, 1.0),
                    throughput=_pos(rng, 7.0, 0.5),
                    pps=_pos(rng, 200.0, 10.0),
                    bps=_pos(rng, 2_800_000.0, 120_000.0),
                )
            )
        elif name == "route_flap_prevention":
            a = math.sin(t * 1.1)
            b = math.sin(t * 1.1 + math.pi / 2.0)
            path_a.append(
                _point(
                    rtt=_pos(rng, 95.0 + a * 18.0, 2.0),
                    loss=_pos(rng, 0.02 + a * 0.02, 0.003),
                    jitter=_pos(rng, 18.0 + a * 6.0, 1.5),
                    throughput=_pos(rng, 12.0, 0.5),
                    pps=_pos(rng, 150.0, 8.0),
                    bps=_pos(rng, 1_200_000.0, 60_000.0),
                )
            )
            path_b.append(
                _point(
                    rtt=_pos(rng, 95.0 + b * 18.0, 2.0),
                    loss=_pos(rng, 0.02 + b * 0.02, 0.003),
                    jitter=_pos(rng, 18.0 + b * 6.0, 1.5),
                    throughput=_pos(rng, 12.0, 0.5),
                    pps=_pos(rng, 150.0, 8.0),
                    bps=_pos(rng, 1_200_000.0, 60_000.0),
                )
            )
        else:
            raise ValueError(f"Unknown scenario: {name}")
    return path_a, path_b


def _samples(truth: PathTruth, path_name: str) -> list[TelemetrySample]:
    samples: list[TelemetrySample] = []
    for t, point in enumerate(truth):
        pps = point["pps"]
        bps = point["bps"]
        samples.append(
            TelemetrySample(
                timestamp=float(t) * DT,
                path_name=path_name,
                pps=pps,
                bps=bps,
                avg_packet_size=(bps / 8.0 / pps) if pps else 0.0,
                rtt_ms=point["rtt"],
                loss_rate=point["loss"],
                jitter_ms=point["jitter"],
                throughput_mbps=point["throughput"],
                current_route=path_name,
            )
        )
    return samples


def build_training_frame(seeds: tuple[int, ...] = TRAIN_SEEDS) -> pd.DataFrame:
    rows = []
    for scenario in build_scenarios():
        for seed in seeds:
            rng = random.Random(_seed_for(seed, scenario.name))
            truth_a, truth_b = scenario_environment(scenario.name, TRAIN_STEPS, rng)
            for path_name, truth in (("path_a", truth_a), ("path_b", truth_b)):
                samples = _samples(truth, path_name)
                last_start = len(samples) - WINDOW - HORIZON
                for start in range(last_start + 1):
                    input_window = samples[start : start + WINDOW]
                    future_window = samples[start + WINDOW : start + WINDOW + HORIZON]
                    row = build_training_row(
                        input_window=input_window,
                        future_window=future_window,
                        traffic_type=scenario.traffic_type,
                        path_name=path_name,
                        # Realistic, varied "time since last switch" so the feature
                        # is not degenerate (it carries no signal here, so the
                        # forest correctly assigns it low importance).
                        time_since_switch_s=rng.uniform(2.0, 40.0),
                    )
                    rows.append(asdict(row))
    return pd.DataFrame(rows)


def _feature_row(
    window: PathTruth, traffic_type: str, path_name: str, time_since_switch_s: float
) -> dict[str, object]:
    seconds = float(len(window) - 1) * DT
    rtts = [point["rtt"] for point in window]
    losses = [point["loss"] for point in window]
    return {
        "traffic_type": traffic_type,
        "path_name": path_name,
        "pps_mean_10s": mean([point["pps"] for point in window]),
        "bps_mean_10s": mean([point["bps"] for point in window]),
        "rtt_mean_10s": mean(rtts),
        "rtt_slope_10s": compute_slope(rtts, seconds),
        "loss_mean_10s": mean(losses),
        "loss_slope_10s": compute_slope(losses, seconds),
        "jitter_mean_10s": mean([point["jitter"] for point in window]),
        "throughput_mean_10s": mean([point["throughput"] for point in window]),
        "time_since_switch_s": time_since_switch_s,
    }


def _aggregate(scenario: Scenario, strategy: str, route_history: list[str], experienced: PathTruth) -> ExperimentResult:
    avg_rtt = mean([point["rtt"] for point in experienced])
    avg_loss = mean([point["loss"] for point in experienced])
    avg_jitter = mean([point["jitter"] for point in experienced])
    avg_throughput = mean([point["throughput"] for point in experienced])
    sla = scenario.sla
    sla_violated = (
        avg_rtt > sla.max_rtt_ms
        or avg_loss > sla.max_loss_rate
        or avg_jitter > sla.max_jitter_ms
        or avg_throughput < sla.min_throughput_mbps
    )
    return ExperimentResult(
        scenario_name=scenario.name,
        strategy=strategy,
        route_history=route_history,
        avg_rtt_ms=round(avg_rtt, 3),
        loss_rate=round(avg_loss, 4),
        jitter_ms=round(avg_jitter, 3),
        throughput_mbps=round(avg_throughput, 3),
        sla_violated=sla_violated,
        sla_violation_rate=mean([float(
            p['rtt'] > sla.max_rtt_ms or p['loss'] > sla.max_loss_rate or
            p['jitter'] > sla.max_jitter_ms or p['throughput'] < sla.min_throughput_mbps
        ) for p in experienced]),
    )


def simulate_strategy(scenario: Scenario, strategy: str, model, eval_seed: int = EVAL_SEED,
                      cooldown_seconds=COOLDOWN_SECONDS, switching_penalty=SWITCHING_PENALTY,
                      stress=1.0) -> ExperimentResult:
    # Regenerating from a fixed seed yields the identical eval rollout for every
    # strategy, so the comparison is apples-to-apples. The seed is disjoint from
    # the training seeds, so the model has never seen this rollout.
    rng = random.Random(_seed_for(eval_seed, scenario.name))
    truth_a, truth_b = scenario_environment(scenario.name, EVAL_STEPS, rng)
    for path in (truth_a, truth_b):
        for point in path:
            point['rtt'] *= stress
            point['jitter'] *= stress
            point['throughput'] /= stress
    current = "path_a"
    # The rollout starts pinned to path A. Treat the first decision point as
    # immediately after that initial placement so ML must observe a short trend
    # before it is allowed to switch.
    last_switch_step = WINDOW
    route_history: list[str] = []
    experienced: PathTruth = []

    for t in range(WINDOW, EVAL_STEPS):
        if strategy == "static":
            decision = choose_static_route(current)
        elif strategy == "rule":
            metrics = {
                "path_a": PathMetrics(rtt_ms=truth_a[t]["rtt"], loss_rate=truth_a[t]["loss"]),
                "path_b": PathMetrics(rtt_ms=truth_b[t]["rtt"], loss_rate=truth_b[t]["loss"]),
            }
            decision = choose_rule_route(current_route=current, metrics=metrics)
        elif strategy == "rule_tuned":
            predicted = {name: {'next_5s_rtt': point['rtt'], 'next_5s_loss': point['loss'],
                                'next_5s_jitter': point['jitter'], 'next_5s_throughput': point['throughput']}
                         for name, point in [('path_a', truth_a[t-1]), ('path_b', truth_b[t-1])]}
            decision = choose_ml_route(DecisionContext(
                current, scenario.traffic_type, predicted, float(t-last_switch_step)*DT,
                cooldown_seconds, switching_penalty, 0.0))
        elif strategy == "ml":
            seconds_since_switch = float(t - last_switch_step) * DT
            window_a = truth_a[t - WINDOW : t]
            window_b = truth_b[t - WINDOW : t]
            mean_a, std_a = predict_with_uncertainty(
                model, _feature_row(window_a, scenario.traffic_type, "path_a", seconds_since_switch)
            )
            mean_b, std_b = predict_with_uncertainty(
                model, _feature_row(window_b, scenario.traffic_type, "path_b", seconds_since_switch)
            )
            predicted = {"path_a": mean_a, "path_b": mean_b}
            stds = {"path_a": std_a, "path_b": std_b}
            utilities = {name: workload_utility(pred, scenario.traffic_type) for name, pred in predicted.items()}
            candidate = min(utilities, key=utilities.get)
            confidence_penalty = prediction_uncertainty_cost(stds[candidate], scenario.traffic_type)
            decision = choose_ml_route(
                DecisionContext(
                    current_route=current,
                    traffic_type=scenario.traffic_type,
                    predicted_by_path=predicted,
                    seconds_since_switch=seconds_since_switch,
                    cooldown_seconds=cooldown_seconds,
                    switching_penalty=switching_penalty,
                    confidence_penalty=confidence_penalty,
                )
            )
        else:
            raise ValueError(f"Unknown strategy: {strategy}")

        if decision.selected_route != current:
            current = decision.selected_route
            last_switch_step = t
        route_history.append(current)
        experienced.append(truth_a[t] if current == "path_a" else truth_b[t])

    return _aggregate(scenario, strategy, route_history, experienced)


def run_simulated_comparison(output_csv: Path | None = None) -> list[ExperimentResult]:
    model = train_model_from_frame(build_training_frame())
    results = [
        simulate_strategy(scenario, strategy, model)
        for scenario in build_scenarios()
        for strategy in STRATEGIES
    ]
    if output_csv is not None:
        from routing_optimizer.experiment import write_results

        write_results(output_csv, results)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="data/experiments/strategy_comparison.csv")
    args = parser.parse_args()
    results = run_simulated_comparison(Path(args.output))
    print(f"wrote {len(results)} model-driven strategy results to {args.output}")


if __name__ == "__main__":
    main()
