from dataclasses import asdict, dataclass
import csv
import math
from numbers import Real
from pathlib import Path

from routing_optimizer.observer import compute_slope


FEATURE_COLUMNS = [
    "traffic_type",
    "path_name",
    "pps_mean_10s",
    "bps_mean_10s",
    "rtt_mean_10s",
    "rtt_slope_10s",
    "loss_mean_10s",
    "loss_slope_10s",
    "jitter_mean_10s",
    "throughput_mean_10s",
    "time_since_switch_s",
]

TARGET_COLUMNS = [
    "next_5s_rtt",
    "next_5s_loss",
    "next_5s_jitter",
    "next_5s_throughput",
]
TRAFFIC_TYPES = {"interactive", "bulk", "realtime"}
PATH_NAMES = {"path_a", "path_b"}


@dataclass(frozen=True)
class TelemetrySample:
    timestamp: float
    path_name: str
    pps: float
    bps: float
    avg_packet_size: float
    rtt_ms: float
    loss_rate: float
    jitter_ms: float
    throughput_mbps: float
    current_route: str


@dataclass(frozen=True)
class TrainingRow:
    traffic_type: str
    path_name: str
    pps_mean_10s: float
    bps_mean_10s: float
    rtt_mean_10s: float
    rtt_slope_10s: float
    loss_mean_10s: float
    loss_slope_10s: float
    jitter_mean_10s: float
    throughput_mean_10s: float
    time_since_switch_s: float
    next_5s_rtt: float
    next_5s_loss: float
    next_5s_jitter: float
    next_5s_throughput: float


def mean(values: list[float]) -> float:
    if not values:
        raise ValueError("Cannot calculate mean of an empty list")
    return sum(values) / len(values)


def window_seconds(samples: list[TelemetrySample]) -> float:
    if len(samples) < 2:
        return 0.0
    return max(0.0, samples[-1].timestamp - samples[0].timestamp)


def _validate_non_negative_number(value: object, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid telemetry sample: {field_name} must be finite and non-negative")


def validate_telemetry_sample(sample: TelemetrySample) -> None:
    for field_name in [
        "timestamp",
        "pps",
        "bps",
        "avg_packet_size",
        "rtt_ms",
        "jitter_ms",
        "throughput_mbps",
    ]:
        _validate_non_negative_number(getattr(sample, field_name), field_name)
    if (
        isinstance(sample.loss_rate, bool)
        or not isinstance(sample.loss_rate, Real)
        or not math.isfinite(sample.loss_rate)
        or sample.loss_rate < 0
        or sample.loss_rate > 1
    ):
        raise ValueError("Invalid telemetry sample: loss_rate must be finite and between 0 and 1")


def validate_sample_timestamps(input_window: list[TelemetrySample], future_window: list[TelemetrySample]) -> None:
    for window_name, samples in [("input_window", input_window), ("future_window", future_window)]:
        for previous, current in zip(samples, samples[1:]):
            if current.timestamp <= previous.timestamp:
                raise ValueError(f"{window_name} timestamps must be strictly increasing")
    if future_window[0].timestamp <= input_window[-1].timestamp:
        raise ValueError("future_window must start after input_window")


def validate_training_labels(
    input_window: list[TelemetrySample],
    future_window: list[TelemetrySample],
    traffic_type: str,
    path_name: str,
) -> None:
    if traffic_type not in TRAFFIC_TYPES:
        raise ValueError(f"Invalid training traffic_type: {traffic_type}")
    if path_name not in PATH_NAMES:
        raise ValueError(f"Invalid training path_name: {path_name}")
    for sample in [*input_window, *future_window]:
        if sample.path_name != path_name:
            raise ValueError("Invalid training path_name: sample path_name does not match row path_name")


def build_training_row(
    input_window: list[TelemetrySample],
    future_window: list[TelemetrySample],
    traffic_type: str,
    path_name: str,
    time_since_switch_s: float,
) -> TrainingRow:
    if not input_window:
        raise ValueError("input_window must contain at least one telemetry sample")
    if not future_window:
        raise ValueError("future_window must contain at least one telemetry sample")
    _validate_non_negative_number(time_since_switch_s, "time_since_switch_s")
    for sample in [*input_window, *future_window]:
        validate_telemetry_sample(sample)
    validate_sample_timestamps(input_window, future_window)
    validate_training_labels(input_window, future_window, traffic_type, path_name)

    seconds = window_seconds(input_window)
    return TrainingRow(
        traffic_type=traffic_type,
        path_name=path_name,
        pps_mean_10s=mean([sample.pps for sample in input_window]),
        bps_mean_10s=mean([sample.bps for sample in input_window]),
        rtt_mean_10s=mean([sample.rtt_ms for sample in input_window]),
        rtt_slope_10s=compute_slope([sample.rtt_ms for sample in input_window], seconds),
        loss_mean_10s=mean([sample.loss_rate for sample in input_window]),
        loss_slope_10s=compute_slope([sample.loss_rate for sample in input_window], seconds),
        jitter_mean_10s=mean([sample.jitter_ms for sample in input_window]),
        throughput_mean_10s=mean([sample.throughput_mbps for sample in input_window]),
        time_since_switch_s=time_since_switch_s,
        next_5s_rtt=mean([sample.rtt_ms for sample in future_window]),
        next_5s_loss=mean([sample.loss_rate for sample in future_window]),
        next_5s_jitter=mean([sample.jitter_ms for sample in future_window]),
        next_5s_throughput=mean([sample.throughput_mbps for sample in future_window]),
    )


def row_to_csv_record(row: TrainingRow) -> dict[str, str | float]:
    return asdict(row)


def append_training_rows(path: Path, rows: list[TrainingRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [row_to_csv_record(row) for row in rows]
    if not records:
        return
    should_write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FEATURE_COLUMNS + TARGET_COLUMNS)
        if should_write_header:
            writer.writeheader()
        writer.writerows(records)
