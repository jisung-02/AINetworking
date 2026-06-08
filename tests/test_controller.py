import sys

import pytest
import routing_optimizer.controller as controller

from routing_optimizer.controller import (
    DecisionContext,
    PathMetrics,
    RouteDecision,
    choose_ml_route,
    choose_rule_route,
    choose_static_route,
    count_route_flaps,
)


def prediction(rtt: float, loss: float, jitter: float, throughput: float) -> dict[str, float]:
    return {
        "next_5s_rtt": rtt,
        "next_5s_loss": loss,
        "next_5s_jitter": jitter,
        "next_5s_throughput": throughput,
    }


def test_static_strategy_always_selects_path_a():
    assert choose_static_route(current_route="path_b") == RouteDecision(
        selected_route="path_a",
        reason="static_baseline",
        switch_score=0.0,
    )


def test_rule_strategy_switches_after_threshold_crossing():
    metrics = {
        "path_a": PathMetrics(rtt_ms=150.0, loss_rate=0.08),
        "path_b": PathMetrics(rtt_ms=35.0, loss_rate=0.0),
    }

    decision = choose_rule_route(current_route="path_a", metrics=metrics)

    assert decision.selected_route == "path_b"
    assert decision.reason == "threshold_exceeded"


def test_rule_strategy_rejects_invalid_current_metrics():
    invalid_current_metrics = [
        PathMetrics(rtt_ms=float("nan"), loss_rate=0.0),
        PathMetrics(rtt_ms=-1.0, loss_rate=0.0),
        PathMetrics(rtt_ms=10.0, loss_rate=float("nan")),
        PathMetrics(rtt_ms=10.0, loss_rate=-0.1),
        PathMetrics(rtt_ms=10.0, loss_rate=1.1),
    ]

    for current_metrics in invalid_current_metrics:
        with pytest.raises(ValueError, match="Invalid rule metrics"):
            choose_rule_route(
                current_route="path_a",
                metrics={
                    "path_a": current_metrics,
                    "path_b": PathMetrics(rtt_ms=35.0, loss_rate=0.0),
                },
            )


def test_ml_strategy_uses_future_prediction_and_workload_type():
    context = DecisionContext(
        current_route="path_a",
        traffic_type="bulk",
        predicted_by_path={
            "path_a": prediction(rtt=15.0, loss=0.01, jitter=5.0, throughput=15.0),
            "path_b": prediction(rtt=45.0, loss=0.0, jitter=8.0, throughput=80.0),
        },
        seconds_since_switch=30.0,
        cooldown_seconds=5.0,
        switching_penalty=5.0,
        confidence_penalty=0.0,
    )

    decision = choose_ml_route(context)

    assert decision.selected_route == "path_b"
    assert decision.reason == "predicted_gain"
    assert decision.switch_score > 0


def test_ml_strategy_holds_route_during_cooldown():
    context = DecisionContext(
        current_route="path_a",
        traffic_type="interactive",
        predicted_by_path={
            "path_a": prediction(rtt=120.0, loss=0.08, jitter=35.0, throughput=18.0),
            "path_b": prediction(rtt=35.0, loss=0.0, jitter=8.0, throughput=20.0),
        },
        seconds_since_switch=2.0,
        cooldown_seconds=5.0,
        switching_penalty=0.0,
        confidence_penalty=0.0,
    )

    decision = choose_ml_route(context)

    assert decision == RouteDecision(selected_route="path_a", reason="cooldown", switch_score=0.0)


def test_ml_strategy_rejects_incomplete_or_non_finite_predictions():
    valid_prediction = prediction(rtt=15.0, loss=0.01, jitter=5.0, throughput=15.0)
    invalid_contexts = [
        DecisionContext(
            current_route="path_a",
            traffic_type="interactive",
            predicted_by_path={"path_a": valid_prediction},
            seconds_since_switch=30.0,
            cooldown_seconds=5.0,
            switching_penalty=0.0,
            confidence_penalty=0.0,
        ),
        DecisionContext(
            current_route="path_a",
            traffic_type="interactive",
            predicted_by_path={
                "path_a": valid_prediction,
                "path_b": prediction(rtt=float("nan"), loss=0.0, jitter=5.0, throughput=15.0),
            },
            seconds_since_switch=30.0,
            cooldown_seconds=5.0,
            switching_penalty=0.0,
            confidence_penalty=0.0,
        ),
    ]

    for context in invalid_contexts:
        with pytest.raises(ValueError, match="Invalid ML prediction context"):
            choose_ml_route(context)


def test_ml_strategy_rejects_invalid_decision_controls():
    valid_prediction = prediction(rtt=15.0, loss=0.01, jitter=5.0, throughput=15.0)

    def context_with(**overrides):
        values = {
            "current_route": "path_a",
            "traffic_type": "interactive",
            "predicted_by_path": {
                "path_a": valid_prediction,
                "path_b": prediction(rtt=35.0, loss=0.0, jitter=8.0, throughput=20.0),
            },
            "seconds_since_switch": 30.0,
            "cooldown_seconds": 5.0,
            "switching_penalty": 0.0,
            "confidence_penalty": 0.0,
        }
        values.update(overrides)
        return DecisionContext(**values)

    invalid_contexts = [
        context_with(traffic_type="unknown"),
        context_with(seconds_since_switch=float("nan")),
        context_with(seconds_since_switch=-1.0),
        context_with(cooldown_seconds=float("inf")),
        context_with(cooldown_seconds=-1.0),
        context_with(switching_penalty=float("nan")),
        context_with(switching_penalty=-1.0),
        context_with(confidence_penalty=float("nan")),
        context_with(confidence_penalty=-1.0),
    ]

    for context in invalid_contexts:
        with pytest.raises(ValueError, match="Invalid ML prediction context"):
            choose_ml_route(context)


def test_count_route_flaps_counts_changes_only():
    assert count_route_flaps(["path_a", "path_a", "path_b", "path_b", "path_a"]) == 2


def test_controller_cli_reports_route_apply_errors_without_traceback(monkeypatch, capsys):
    def fail_apply_route(path_name: str) -> None:
        raise FileNotFoundError("ip")

    monkeypatch.setattr(controller, "apply_route", fail_apply_route)
    monkeypatch.setattr(sys, "argv", ["controller", "--route", "path_b"])

    with pytest.raises(SystemExit) as exc_info:
        controller.main()

    assert exc_info.value.code == 1
    assert "route update failed" in capsys.readouterr().err
