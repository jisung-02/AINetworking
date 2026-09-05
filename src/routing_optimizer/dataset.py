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

    return TrainingRow(
        **window_features(input_window, traffic_type, path_name, time_since_switch_s),
        next_5s_rtt=mean([sample.rtt_ms for sample in future_window]),
        next_5s_loss=mean([sample.loss_rate for sample in future_window]),
        next_5s_jitter=mean([sample.jitter_ms for sample in future_window]),
        next_5s_throughput=mean([sample.throughput_mbps for sample in future_window]),
    )


def window_features(input_window: list[TelemetrySample], traffic_type: str, path_name: str,
                    time_since_switch_s: float) -> dict:
    seconds = window_seconds(input_window)
    return dict(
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


INPUT_SECONDS = 10.0
FUTURE_SECONDS = 5.0
MAX_SAMPLE_GAP = 5.0


def record_samples(record: dict) -> dict[str, TelemetrySample]:
    if record.get('source') != 'measured' or not record.get('run_id'):
        raise ValueError('Expected a measured record with run_id')
    if record.get('traffic_type') not in TRAFFIC_TYPES or record.get('current_route') not in PATH_NAMES:
        raise ValueError('Invalid measured traffic type or route')
    output = {}
    for name in sorted(PATH_NAMES):
        path = record['paths'][name]
        sample = TelemetrySample(
            timestamp=record['timestamp'], path_name=name,
            pps=path['pps'], bps=path['bps'], avg_packet_size=path.get('avg_packet_size', 0.0),
            rtt_ms=path['rtt_ms'], loss_rate=path['loss_rate'], jitter_ms=path['jitter_ms'],
            throughput_mbps=path['throughput_mbps'], current_route=record['current_route'],
        )
        validate_telemetry_sample(sample)
        output[name] = sample
    return output


def recent_window(samples: list[TelemetrySample]) -> list[TelemetrySample]:
    if not samples or window_seconds(samples) < INPUT_SECONDS:
        return []
    boundary = samples[-1].timestamp - INPUT_SECONDS
    # Retain the preceding sample for the coverage/gap check, but average only
    # observations whose timestamps are inside the declared window.
    anchor = max(i for i, sample in enumerate(samples) if sample.timestamp <= boundary)
    covered = samples[anchor:]
    if any(not 0 < b.timestamp - a.timestamp <= MAX_SAMPLE_GAP for a, b in zip(covered, covered[1:])):
        return []
    return [sample for sample in covered if sample.timestamp >= boundary]


def build_measured_rows(records: list[dict]) -> list[TrainingRow]:
    """Never join windows across a run, traffic change, outage, or bad record."""
    segments = []
    segment = []
    previous = None
    for record in records:
        try:
            samples = record_samples(record)
        except (KeyError, TypeError, ValueError):
            if segment:
                segments.append(segment)
            segment, previous = [], None
            continue
        identity = (record['run_id'], record['traffic_type'])
        if previous is not None and (
            identity != previous[0] or not 0 < record['timestamp'] - previous[1] <= MAX_SAMPLE_GAP
        ):
            segments.append(segment)
            segment = []
        segment.append((record, samples))
        previous = identity, record['timestamp']
    if segment:
        segments.append(segment)
    rows = []
    for segment in segments:
        last_switch = segment[0][0]['timestamp']
        current = segment[0][0]['current_route']
        for index, (record, samples) in enumerate(segment):
            if record['current_route'] != current:
                last_switch, current = record['timestamp'], record['current_route']
            end = record['timestamp']
            if segment[-1][0]['timestamp'] < end + FUTURE_SECONDS:
                continue
            for name in sorted(PATH_NAMES):
                window = recent_window([item[1][name] for item in segment[:index+1]])
                future = [item[1][name] for item in segment[index+1:]
                          if end < item[0]['timestamp'] <= end + FUTURE_SECONDS]
                if window and future:
                    rows.append(build_training_row(window, future, record['traffic_type'], name, end - last_switch))
    return rows
