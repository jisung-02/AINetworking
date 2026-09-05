from dataclasses import dataclass
from pathlib import Path
import argparse
import csv

from routing_optimizer.controller import count_route_flaps
from routing_optimizer.scenarios import build_scenarios


STRATEGIES = ["static", "rule", "ml"]


@dataclass(frozen=True)
class ExperimentRun:
    scenario_name: str
    traffic_type: str
    strategy: str


@dataclass(frozen=True)
class ExperimentResult:
    scenario_name: str
    strategy: str
    route_history: list[str]
    avg_rtt_ms: float
    loss_rate: float
    jitter_ms: float
    throughput_mbps: float
    sla_violated: bool
    sla_violation_rate: float = 0.0


def build_experiment_plan() -> list[ExperimentRun]:
    runs: list[ExperimentRun] = []
    for scenario in build_scenarios():
        for strategy in STRATEGIES:
            runs.append(
                ExperimentRun(
                    scenario_name=scenario.name,
                    traffic_type=scenario.traffic_type,
                    strategy=strategy,
                )
            )
    return runs


def summarize_results(results: list[ExperimentResult]) -> dict[tuple[str, str], dict[str, float | int]]:
    summary: dict[tuple[str, str], dict[str, float | int]] = {}
    for result in results:
        summary[(result.scenario_name, result.strategy)] = {
            "avg_rtt_ms": result.avg_rtt_ms,
            "loss_rate": result.loss_rate,
            "jitter_ms": result.jitter_ms,
            "throughput_mbps": result.throughput_mbps,
            "route_flaps": count_route_flaps(result.route_history),
            "sla_violations": 1 if result.sla_violated else 0,
        }
    return summary


def result_to_record(result: ExperimentResult) -> dict[str, str | float | int]:
    return {
        "scenario_name": result.scenario_name,
        "strategy": result.strategy,
        "avg_rtt_ms": result.avg_rtt_ms,
        "loss_rate": result.loss_rate,
        "jitter_ms": result.jitter_ms,
        "throughput_mbps": result.throughput_mbps,
        "route_flaps": count_route_flaps(result.route_history),
        "sla_violations": 1 if result.sla_violated else 0,
    }


def write_results(path: Path, results: list[ExperimentResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [result_to_record(result) for result in results]
    if not records:
        return
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0].keys()))
        writer.writeheader()
        writer.writerows(records)


def main() -> None:
    # Delegates to the model-driven simulation. Imported here (not at module
    # top) because simulation.py imports ExperimentResult/STRATEGIES from this
    # module, and a top-level import would be circular.
    from routing_optimizer.simulation import run_simulated_comparison

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="data/experiments/strategy_comparison.csv")
    args = parser.parse_args()
    results = run_simulated_comparison(Path(args.output))
    print(f"wrote {len(results)} model-driven strategy results to {args.output}")


if __name__ == "__main__":
    main()
