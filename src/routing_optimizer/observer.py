from dataclasses import dataclass
from numbers import Real
from pathlib import Path
import argparse
import json
import math
import sys
import time


@dataclass(frozen=True)
class CounterSnapshot:
    packets: int
    bytes: int


def render_bpf_program() -> str:
    return r"""
#include <uapi/linux/bpf.h>

struct counters_t {
    u64 packets;
    u64 bytes;
};

BPF_HASH(stats, u32, struct counters_t);

static int record_packet(struct __sk_buff *skb, u32 key) {
    struct counters_t zero = {};
    struct counters_t *counter = stats.lookup_or_init(&key, &zero);
    if (counter) {
        __sync_fetch_and_add(&counter->packets, 1);
        __sync_fetch_and_add(&counter->bytes, skb->len);
    }
    return 0;
}

int count_path_a(struct __sk_buff *skb) {
    return record_packet(skb, 0);
}

int count_path_b(struct __sk_buff *skb) {
    return record_packet(skb, 1);
}
"""


def compute_rate_sample(
    previous: dict[str, CounterSnapshot],
    current: dict[str, CounterSnapshot],
    interval_seconds: float,
) -> dict[str, dict[str, float]]:
    interval_seconds = validate_observer_interval(interval_seconds)
    result: dict[str, dict[str, float]] = {}
    for path_name, current_value in current.items():
        previous_value = previous.get(path_name, CounterSnapshot(packets=0, bytes=0))
        delta_packets = max(0, current_value.packets - previous_value.packets)
        delta_bytes = max(0, current_value.bytes - previous_value.bytes)
        pps = delta_packets / interval_seconds
        bytes_per_second = delta_bytes / interval_seconds
        result[path_name] = {
            "pps": pps,
            "bps": bytes_per_second * 8.0,
            "avg_packet_size": (delta_bytes / delta_packets) if delta_packets else 0.0,
            "packets_total": float(current_value.packets),
            "bytes_total": float(current_value.bytes),
        }
    return result


def compute_slope(values: list[float], window_seconds: float) -> float:
    if len(values) < 2 or window_seconds <= 0:
        return 0.0
    return (values[-1] - values[0]) / window_seconds


def validate_observer_interval(interval_seconds: float) -> float:
    if (
        isinstance(interval_seconds, bool)
        or not isinstance(interval_seconds, Real)
        or not math.isfinite(interval_seconds)
        or interval_seconds <= 0
    ):
        raise ValueError("observer interval must be a finite value greater than 0 seconds")
    return interval_seconds


def read_bpf_counters(bpf) -> dict[str, CounterSnapshot]:
    stats = bpf["stats"]
    output = {
        "path_a": CounterSnapshot(packets=0, bytes=0),
        "path_b": CounterSnapshot(packets=0, bytes=0),
    }
    for key, value in stats.items():
        key_value = int(key.value)
        if key_value == 0:
            path_name = "path_a"
        elif key_value == 1:
            path_name = "path_b"
        else:
            continue
        output[path_name] = CounterSnapshot(packets=int(value.packets), bytes=int(value.bytes))
    return output


def write_jsonl_sample(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(payload) + "\n")


def run_observer(iface_a: str, iface_b: str, interval_seconds: float, output_jsonl: Path | None = None) -> None:
    interval_seconds = validate_observer_interval(interval_seconds)

    from bcc import BPF

    bpf = BPF(text=render_bpf_program())
    bpf.attach_raw_socket(bpf.load_func("count_path_a", BPF.SOCKET_FILTER), iface_a)
    bpf.attach_raw_socket(bpf.load_func("count_path_b", BPF.SOCKET_FILTER), iface_b)

    previous = read_bpf_counters(bpf)
    previous_time = time.monotonic()
    while True:
        time.sleep(interval_seconds)
        current = read_bpf_counters(bpf)
        current_time = time.monotonic()
        sample = compute_rate_sample(previous, current, current_time - previous_time)
        previous_time = current_time
        payload = {"timestamp": time.time(), "source": "ebpf", "paths": sample}
        print(json.dumps(payload), flush=True)
        if output_jsonl is not None:
            write_jsonl_sample(output_jsonl, payload)
        previous = current


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iface-a", default="r-a")
    parser.add_argument("--iface-b", default="r-b")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--output-jsonl", type=Path)
    args = parser.parse_args()
    try:
        run_observer(args.iface_a, args.iface_b, args.interval, args.output_jsonl)
    except ValueError as exc:
        parser.error(str(exc))
    except ModuleNotFoundError as exc:
        if exc.name != "bcc" and "bcc" not in str(exc):
            raise
        print(
            "observer startup failed: missing bcc Python module. "
            "Run scripts/setup_dependencies.sh on Ubuntu before starting the eBPF observer.",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
