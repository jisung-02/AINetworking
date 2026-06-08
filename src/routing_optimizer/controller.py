from dataclasses import dataclass
from numbers import Real
import argparse
import math
import subprocess
import sys

from routing_optimizer.config import SERVICE_IP
from routing_optimizer.model import TRAFFIC_WEIGHTS, validate_target_values, workload_utility
from routing_optimizer.routes import apply_replace_route, replace_route_command


@dataclass(frozen=True)
class RouteDecision:
    selected_route: str
    reason: str
    switch_score: float


@dataclass(frozen=True)
class PathMetrics:
    rtt_ms: float
    loss_rate: float


@dataclass(frozen=True)
class DecisionContext:
    current_route: str
    traffic_type: str
    predicted_by_path: dict[str, dict[str, float]]
    seconds_since_switch: float
    cooldown_seconds: float
    switching_penalty: float
    confidence_penalty: float


PATH_NAMES = {"path_a", "path_b"}


def choose_static_route(current_route: str) -> RouteDecision:
    """Baseline strategy: always pin traffic to path A, never switch.

    ``current_route`` is accepted only so every strategy shares one call
    signature; it is intentionally ignored because the static baseline never
    reacts to network conditions.
    """
    return RouteDecision(selected_route="path_a", reason="static_baseline", switch_score=0.0)


def other_path(path_name: str) -> str:
    if path_name == "path_a":
        return "path_b"
    if path_name == "path_b":
        return "path_a"
    raise ValueError(f"Unknown path: {path_name}")


def choose_rule_route(
    current_route: str,
    metrics: dict[str, PathMetrics],
    rtt_threshold_ms: float = 100.0,
    loss_threshold: float = 0.05,
) -> RouteDecision:
    if current_route not in PATH_NAMES:
        raise ValueError(f"Invalid rule metrics: unknown current route {current_route}")
    if current_route not in metrics:
        raise ValueError(f"Invalid rule metrics: missing current route {current_route}")
    current = metrics[current_route]
    validate_rule_metrics(current)
    if current.rtt_ms > rtt_threshold_ms or current.loss_rate > loss_threshold:
        return RouteDecision(
            selected_route=other_path(current_route),
            reason="threshold_exceeded",
            switch_score=0.0,
        )
    return RouteDecision(selected_route=current_route, reason="threshold_hold", switch_score=0.0)


def validate_rule_metrics(metrics: PathMetrics) -> None:
    if not math.isfinite(metrics.rtt_ms) or metrics.rtt_ms < 0:
        raise ValueError("Invalid rule metrics: rtt_ms must be finite and non-negative")
    if not math.isfinite(metrics.loss_rate) or metrics.loss_rate < 0 or metrics.loss_rate > 1:
        raise ValueError("Invalid rule metrics: loss_rate must be finite and between 0 and 1")


def choose_ml_route(context: DecisionContext) -> RouteDecision:
    validate_ml_context(context)
    if context.seconds_since_switch < context.cooldown_seconds:
        return RouteDecision(selected_route=context.current_route, reason="cooldown", switch_score=0.0)

    utilities = {
        path_name: workload_utility(prediction, context.traffic_type)
        for path_name, prediction in context.predicted_by_path.items()
    }
    candidate = min(utilities, key=utilities.get)
    if candidate == context.current_route:
        return RouteDecision(selected_route=context.current_route, reason="already_best", switch_score=0.0)

    predicted_gain = utilities[context.current_route] - utilities[candidate]
    switch_score = predicted_gain - context.switching_penalty - context.confidence_penalty
    if switch_score <= 0:
        return RouteDecision(selected_route=context.current_route, reason="switch_penalty_hold", switch_score=switch_score)
    return RouteDecision(selected_route=candidate, reason="predicted_gain", switch_score=switch_score)


def validate_ml_context(context: DecisionContext) -> None:
    if context.current_route not in PATH_NAMES:
        raise ValueError(f"Invalid ML prediction context: unknown current route {context.current_route}")
    if set(context.predicted_by_path) != PATH_NAMES:
        raise ValueError("Invalid ML prediction context: predictions must include path_a and path_b")
    for path_name, prediction in context.predicted_by_path.items():
        validate_target_values(
            prediction, f"Invalid ML prediction context for {path_name}", bound_loss=True
        )
    if context.traffic_type not in TRAFFIC_WEIGHTS:
        raise ValueError(f"Invalid ML prediction context: unknown traffic type {context.traffic_type}")
    for field in ("seconds_since_switch", "cooldown_seconds", "switching_penalty", "confidence_penalty"):
        value = getattr(context, field)
        if isinstance(value, bool) or not isinstance(value, Real):
            raise ValueError(f"Invalid ML prediction context: non-numeric {field}")
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid ML prediction context: {field} must be finite and non-negative")


def count_route_flaps(routes: list[str]) -> int:
    if len(routes) < 2:
        return 0
    return sum(1 for previous, current in zip(routes, routes[1:]) if previous != current)


def build_route_command(path_name: str) -> list[str]:
    return replace_route_command(SERVICE_IP, path_name)


def apply_route(path_name: str) -> None:
    apply_replace_route(SERVICE_IP, path_name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--route", choices=["path_a", "path_b"], required=True)
    args = parser.parse_args()
    try:
        apply_route(args.route)
    except subprocess.CalledProcessError as exc:
        detail = exc.output or str(exc)
        print(f"route update failed: {detail}", file=sys.stderr)
        raise SystemExit(1) from exc
    except OSError as exc:
        print(f"route update failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(f"route={args.route}")


if __name__ == "__main__":
    main()
