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


METRIC_FIELDS = ("pps", "bps", "rtt_ms", "loss_rate", "jitter_ms", "throughput_mbps")
MAX_TELEMETRY_AGE = 5.0


def default_path_metrics(path_name: str) -> dict:
    return {**dict.fromkeys(METRIC_FIELDS), "prediction": None}


def load_latest_record(path: Path | None) -> dict:
    if path is None:
        return {}
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - 65536))
            lines = handle.read().splitlines()
        if size > 65536:
            lines = lines[1:]
    except OSError:
        return {}
    for line in reversed(lines):
        try:
            payload = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("paths"), dict):
            timestamp = payload.get("timestamp")
            if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and math.isfinite(timestamp):
                return payload
    return {}


def telemetry_status(record: dict, now: float | None = None, max_age: float = MAX_TELEMETRY_AGE) -> str:
    if not record:
        return "missing"
    age = (time.time() if now is None else now) - record["timestamp"]
    return "fresh" if 0 <= age <= max_age else "stale"


def load_latest_observer_paths(telemetry_path: Path | None) -> dict:
    record = load_latest_record(telemetry_path)
    return record["paths"] if telemetry_status(record) == "fresh" else {}


def merge_observer_metrics(metrics: dict, observer_metrics: dict) -> dict:
    merged = dict(metrics)
    if not isinstance(observer_metrics, dict):
        return merged
    for key in (*METRIC_FIELDS, "avg_packet_size", "packets_total", "bytes_total"):
        value = observer_metrics.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if not math.isfinite(value) or value < 0 or (key == "loss_rate" and value > 1):
            continue
        merged[key] = float(value)
    return merged


def build_metrics_snapshot(route_output: str, telemetry_path: Path | None = None) -> dict:
    record = load_latest_record(telemetry_path)
    status = telemetry_status(record)
    paths = record.get("paths", {}) if status == "fresh" else {}
    return {
        "mode": "live",
        "updated_at": record.get("timestamp"),
        "telemetry_status": status,
        "source": record.get("source", "ebpf" if record else None),
        "sources": record.get("sources", {"pps": "eBPF", "bps": "eBPF"} if record else {}),
        "current_route": parse_current_route(route_output),
        "paths": {
            name: {
                "router_iface": path.router_iface,
                "next_hop": path.next_hop,
                **merge_observer_metrics(default_path_metrics(name), paths.get(name, {})),
            }
            for name, path in PATHS.items()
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
