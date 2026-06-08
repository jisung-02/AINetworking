from dataclasses import dataclass
import json
import math
import re
import subprocess


@dataclass(frozen=True)
class PingResult:
    transmitted: int
    received: int
    loss_rate: float
    avg_rtt_ms: float
    # ``jitter_ms`` is approximated by ping's RTT mean deviation (mdev/stddev),
    # not true inter-packet delay variation. It is a practical, readily
    # available proxy for jitter from a standard ping summary.
    jitter_ms: float


@dataclass(frozen=True)
class IperfResult:
    throughput_mbps: float
    retransmits: int


IPERF_PIDFILE = "/tmp/ainet-iperf3.pid"
IPERF_LOGFILE = "/tmp/ainet-iperf3.log"
MIN_IPERF_SECONDS = 1
MAX_IPERF_SECONDS = 60
IPERF_STOP_SNIPPET = (
    f'if [ -f {IPERF_PIDFILE} ]; then '
    f'kill "$(cat {IPERF_PIDFILE})" 2>/dev/null || true; '
    f"rm -f {IPERF_PIDFILE}; "
    "fi"
)


PACKET_RE = re.compile(
    r"(?P<tx>\d+) packets transmitted, (?P<rx>\d+) (?:packets )?received,"
    r"(?: \+\d+ errors,)? (?P<loss>[\d.]+)% packet loss"
)
RTT_RE = re.compile(
    r"(?:rtt|round-trip) min/avg/max/(?:mdev|stddev) = [\d.]+/(?P<avg>[\d.]+)/[\d.]+/(?P<jitter>[\d.]+) ms"
)


def _parse_non_negative_float(value: object, field_name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"Invalid iperf3 {field_name}")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid iperf3 {field_name}") from exc
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"Invalid iperf3 {field_name}")
    return parsed


def _parse_non_negative_integer(value: object, field_name: str) -> int:
    parsed = _parse_non_negative_float(value, field_name)
    if not parsed.is_integer():
        raise ValueError(f"Invalid iperf3 {field_name}")
    return int(parsed)


def parse_ping_summary(output: str) -> PingResult:
    packet_match = PACKET_RE.search(output)
    if packet_match is None:
        raise ValueError(f"Could not parse packet summary from ping output: {output}")

    transmitted = int(packet_match.group("tx"))
    received = int(packet_match.group("rx"))
    loss_rate = float(packet_match.group("loss")) / 100.0
    if transmitted <= 0 or received > transmitted or loss_rate < 0.0 or loss_rate > 1.0:
        raise ValueError(f"Invalid ping packet summary: {output}")
    observed_loss_rate = (transmitted - received) / transmitted
    if abs(loss_rate - observed_loss_rate) > 0.01:
        raise ValueError(f"Invalid ping packet summary: {output}")

    rtt_match = RTT_RE.search(output)
    if rtt_match is None and received > 0:
        raise ValueError(f"Could not parse RTT summary from ping output: {output}")
    avg_rtt_ms = float(rtt_match.group("avg")) if rtt_match else 9999.0
    jitter_ms = float(rtt_match.group("jitter")) if rtt_match else 9999.0

    return PingResult(
        transmitted=transmitted,
        received=received,
        loss_rate=loss_rate,
        avg_rtt_ms=avg_rtt_ms,
        jitter_ms=jitter_ms,
    )


def parse_iperf_summary(output: str) -> IperfResult:
    try:
        data = json.loads(output)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Could not parse iperf3 output: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Invalid iperf3 output shape")
    if data.get("error"):
        raise ValueError(f"iperf3 error: {data['error']}")
    end = data.get("end", {})
    if not isinstance(end, dict):
        raise ValueError("Invalid iperf3 output shape")
    if "sum_received" in end:
        summary = end["sum_received"]
    elif "sum" in end:
        summary = end["sum"]
    else:
        summary = {}
    if not isinstance(summary, dict):
        raise ValueError("Invalid iperf3 output shape")
    if "bits_per_second" not in summary:
        raise ValueError("Could not find iperf3 throughput summary")
    sent = end["sum_sent"] if "sum_sent" in end else {}
    if not isinstance(sent, dict):
        raise ValueError("Invalid iperf3 output shape")
    bits_per_second = _parse_non_negative_float(summary.get("bits_per_second"), "throughput")
    retransmits = _parse_non_negative_integer(
        summary.get("retransmits", sent.get("retransmits", 0)), "retransmits"
    )
    throughput_mbps = bits_per_second / 1_000_000.0
    return IperfResult(throughput_mbps=throughput_mbps, retransmits=retransmits)


def validate_iperf_seconds(seconds: object) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, int):
        raise ValueError(f"iperf probe seconds must be an integer between {MIN_IPERF_SECONDS} and {MAX_IPERF_SECONDS}")
    if seconds < MIN_IPERF_SECONDS or seconds > MAX_IPERF_SECONDS:
        raise ValueError(f"iperf probe seconds must be between {MIN_IPERF_SECONDS} and {MAX_IPERF_SECONDS}")
    return seconds


def validate_ping_probe_argument(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"ping probe {field_name} must be a positive integer")
    return value


def build_iperf_client_command(namespace: str, target: str, seconds: int = 5) -> list[str]:
    duration = validate_iperf_seconds(seconds)
    return [
        "ip",
        "netns",
        "exec",
        namespace,
        "iperf3",
        "-c",
        target,
        "-t",
        str(duration),
        "-J",
    ]


def build_iperf_server_command(namespace: str) -> list[str]:
    return [
        "ip",
        "netns",
        "exec",
        namespace,
        "sh",
        "-c",
        f"{IPERF_STOP_SNIPPET}; iperf3 -s -D --pidfile {IPERF_PIDFILE} --logfile {IPERF_LOGFILE}",
    ]


def build_iperf_stop_command(namespace: str) -> list[str]:
    return [
        "ip",
        "netns",
        "exec",
        namespace,
        "sh",
        "-c",
        IPERF_STOP_SNIPPET,
    ]


def ping_from_namespace(namespace: str, target: str, count: int = 5, timeout_seconds: int = 8) -> PingResult:
    count = validate_ping_probe_argument(count, "count")
    timeout_seconds = validate_ping_probe_argument(timeout_seconds, "timeout_seconds")
    command = [
        "ip",
        "netns",
        "exec",
        namespace,
        "ping",
        "-c",
        str(count),
        "-w",
        str(timeout_seconds),
        target,
    ]
    completed = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    return parse_ping_summary(completed.stdout)


def iperf_from_namespace(namespace: str, target: str, seconds: int = 5) -> IperfResult:
    command = build_iperf_client_command(namespace, target, seconds)
    completed = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True)
    return parse_iperf_summary(completed.stdout)
