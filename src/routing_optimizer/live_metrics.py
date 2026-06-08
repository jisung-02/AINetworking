from pathlib import Path
import json
import math
import time

import pandas as pd

from routing_optimizer.config import PATHS
from routing_optimizer.experiment import STRATEGIES
from routing_optimizer.scenarios import build_scenarios


RESULT_COLUMNS = [
    "scenario_name",
    "strategy",
    "avg_rtt_ms",
    "loss_rate",
    "jitter_ms",
    "throughput_mbps",
    "route_flaps",
    "sla_violations",
]
RESULT_TEXT_COLUMNS = ["scenario_name", "strategy"]
RESULT_NUMERIC_COLUMNS = [column for column in RESULT_COLUMNS if column not in RESULT_TEXT_COLUMNS]
RESULT_NON_NEGATIVE_COLUMNS = [
    "avg_rtt_ms",
    "jitter_ms",
    "throughput_mbps",
    "route_flaps",
    "sla_violations",
]
RESULT_INTEGER_COLUMNS = ["route_flaps", "sla_violations"]


def expected_result_pairs() -> set[tuple[str, str]]:
    return {(scenario.name, strategy) for scenario in build_scenarios() for strategy in STRATEGIES}


def parse_current_route(route_output: str) -> str:
    if "dev r-a" in route_output or "via 10.0.10.2" in route_output:
        return "path_a"
    if "dev r-b" in route_output or "via 10.0.20.2" in route_output:
        return "path_b"
    return "unknown"


def default_path_metrics(path_name: str) -> dict[str, float | dict[str, float]]:
    """Placeholder baseline metrics shown by the dashboard.

    These are static defaults, NOT model output: the ``prediction`` block simply
    echoes the baseline values. They render the dashboard when live eBPF
    telemetry is not wired in. The model-driven comparison the report relies on
    lives in ``routing_optimizer.simulation``.
    """
    if path_name == "path_a":
        rtt_ms = 10.0
        loss_rate = 0.0
        jitter_ms = 2.0
        throughput_mbps = 60.0
    else:
        rtt_ms = 25.0
        loss_rate = 0.0
        jitter_ms = 3.0
        throughput_mbps = 55.0

    return {
        "pps": 0.0,
        "bps": 0.0,
        "rtt_ms": rtt_ms,
        "loss_rate": loss_rate,
        "jitter_ms": jitter_ms,
        "throughput_mbps": throughput_mbps,
        "prediction": {
            "next_5s_rtt": rtt_ms,
            "next_5s_loss": loss_rate,
            "next_5s_jitter": jitter_ms,
            "next_5s_throughput": throughput_mbps,
        },
    }


def load_latest_observer_paths(telemetry_path: Path | None) -> dict[str, dict[str, float]]:
    if telemetry_path is None or not telemetry_path.is_file():
        return {}
    try:
        lines = telemetry_path.read_text().splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    for line in reversed(lines):
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        paths = payload.get("paths")
        if isinstance(paths, dict):
            return paths
    return {}


def merge_observer_metrics(
    metrics: dict[str, float | dict[str, float]], observer_metrics: dict[str, float]
) -> dict[str, float | dict[str, float]]:
    merged = dict(metrics)
    if not isinstance(observer_metrics, dict):
        return merged
    for key in ["pps", "bps", "avg_packet_size", "packets_total", "bytes_total"]:
        if key in observer_metrics:
            try:
                value = float(observer_metrics[key])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value) or value < 0:
                continue
            merged[key] = value
    return merged


def build_metrics_snapshot(route_output: str, telemetry_path: Path | None = None) -> dict[str, object]:
    observer_paths = load_latest_observer_paths(telemetry_path)
    return {
        "updated_at": time.time(),
        "current_route": parse_current_route(route_output),
        "paths": {
            path_name: {
                "router_iface": path.router_iface,
                "next_hop": path.next_hop,
                **merge_observer_metrics(default_path_metrics(path_name), observer_paths.get(path_name, {})),
            }
            for path_name, path in PATHS.items()
        },
    }


def load_or_create_strategy_frame(results_path: Path) -> pd.DataFrame:
    if not results_path.exists():
        regenerate_strategy_results(results_path)
    try:
        frame = pd.read_csv(results_path)
    except (pd.errors.EmptyDataError, pd.errors.ParserError):
        regenerate_strategy_results(results_path)
        frame = pd.read_csv(results_path)
    normalized = normalize_strategy_frame(frame)
    if normalized is None:
        regenerate_strategy_results(results_path)
        frame = pd.read_csv(results_path)
        normalized = normalize_strategy_frame(frame)
    if normalized is None:
        raise ValueError(f"Could not load valid strategy results from {results_path}")
    return normalized


def normalize_strategy_frame(frame: pd.DataFrame) -> pd.DataFrame | None:
    if frame.empty or any(column not in frame.columns for column in RESULT_COLUMNS):
        return None
    normalized = frame[RESULT_COLUMNS].copy()
    for column in RESULT_TEXT_COLUMNS:
        if normalized[column].isna().any() or normalized[column].astype(str).str.strip().eq("").any():
            return None
    if not normalized["scenario_name"].isin([scenario.name for scenario in build_scenarios()]).all():
        return None
    if not normalized["strategy"].isin(STRATEGIES).all():
        return None
    result_pairs = list(zip(normalized["scenario_name"], normalized["strategy"]))
    if len(result_pairs) != len(set(result_pairs)):
        return None
    if set(result_pairs) != expected_result_pairs():
        return None
    for column in RESULT_NUMERIC_COLUMNS:
        normalized[column] = pd.to_numeric(normalized[column], errors="coerce")
    if normalized[RESULT_NUMERIC_COLUMNS].isna().any().any():
        return None
    if not normalized[RESULT_NUMERIC_COLUMNS].apply(lambda values: values.map(math.isfinite)).all().all():
        return None
    if (normalized[RESULT_NON_NEGATIVE_COLUMNS] < 0).any().any():
        return None
    if not normalized["loss_rate"].between(0, 1).all():
        return None
    for column in RESULT_INTEGER_COLUMNS:
        if not normalized[column].map(lambda value: float(value).is_integer()).all():
            return None
        normalized[column] = normalized[column].astype(int)
    if not normalized["sla_violations"].isin([0, 1]).all():
        return None
    return normalized


def load_strategy_results(results_path: Path) -> list[dict[str, object]]:
    frame = load_or_create_strategy_frame(results_path)
    return frame.to_dict(orient="records")


def regenerate_strategy_results(results_path: Path) -> None:
    from routing_optimizer.simulation import run_simulated_comparison

    run_simulated_comparison(results_path)
