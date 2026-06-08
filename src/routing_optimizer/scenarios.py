from dataclasses import dataclass


@dataclass(frozen=True)
class SlaTarget:
    max_rtt_ms: float
    max_loss_rate: float
    max_jitter_ms: float
    min_throughput_mbps: float


@dataclass(frozen=True)
class Scenario:
    name: str
    traffic_type: str
    description: str
    rule_weakness: str
    expected_ml_behavior: str
    sla: SlaTarget


def build_scenarios() -> list[Scenario]:
    return [
        Scenario(
            name="interactive_predictive_degradation",
            traffic_type="interactive",
            description="Path A begins fast, then delay and loss ramp upward before hard failure.",
            rule_weakness="Threshold routing reacts only after RTT or loss has already crossed the limit.",
            expected_ml_behavior="Predict rising next-window RTT/loss from slopes and switch before the threshold breach.",
            sla=SlaTarget(max_rtt_ms=80.0, max_loss_rate=0.02, max_jitter_ms=20.0, min_throughput_mbps=1.0),
        ),
        Scenario(
            name="bulk_throughput_tradeoff",
            traffic_type="bulk",
            description="Path A has lower RTT but worse throughput; path B has higher RTT but stable throughput.",
            rule_weakness="RTT-first routing chooses the low-latency path even when bulk transfer throughput is worse.",
            expected_ml_behavior="Prefer the path with better predicted next-window throughput for bulk traffic.",
            sla=SlaTarget(max_rtt_ms=200.0, max_loss_rate=0.05, max_jitter_ms=80.0, min_throughput_mbps=40.0),
        ),
        Scenario(
            name="realtime_jitter_loss_stability",
            traffic_type="realtime",
            description="Path A average RTT looks acceptable but jitter and loss are unstable.",
            rule_weakness="Instantaneous loss thresholds miss unstable jitter and can oscillate around the cutoff.",
            expected_ml_behavior="Prefer the path with lower predicted jitter and loss, even with slightly higher RTT.",
            sla=SlaTarget(max_rtt_ms=120.0, max_loss_rate=0.01, max_jitter_ms=15.0, min_throughput_mbps=2.0),
        ),
        Scenario(
            name="route_flap_prevention",
            traffic_type="interactive",
            description="Path quality oscillates so short-lived improvements can trigger excessive switching.",
            rule_weakness="Threshold routing repeatedly switches routes as metrics bounce around the cutoff.",
            expected_ml_behavior="Apply predicted gain, confidence penalty, switching penalty, and cooldown to reduce flaps.",
            sla=SlaTarget(max_rtt_ms=100.0, max_loss_rate=0.03, max_jitter_ms=25.0, min_throughput_mbps=1.0),
        ),
    ]
