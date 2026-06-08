import pytest

from routing_optimizer.live_control import LiveController
from routing_optimizer.model import train_model_from_frame
from routing_optimizer.simulation import build_training_frame


@pytest.fixture(scope="module")
def model():
    return train_model_from_frame(build_training_frame())


def _run(controller, steps):
    snapshot = None
    for _ in range(steps):
        snapshot = controller.tick()
    return snapshot


def test_static_never_switches_even_when_path_a_is_degraded(model):
    controller = LiveController(model, scenario_name="interactive_predictive_degradation", strategy="static")
    controller.degrade(4)
    snapshot = _run(controller, 40)
    assert snapshot["current_route"] == "path_a"
    assert snapshot["switches"] == 0


def test_ml_switches_away_from_a_heavily_degraded_path(model):
    controller = LiveController(model, scenario_name="interactive_predictive_degradation", strategy="ml")
    controller.degrade(4)
    snapshot = _run(controller, 40)
    assert snapshot["current_route"] == "path_b"
    assert snapshot["switches"] >= 1
    assert any(entry["to"] == "path_b" for entry in snapshot["log"])


def test_snapshot_exposes_metrics_predictions_and_decision(model):
    controller = LiveController(model, strategy="ml")
    snapshot = _run(controller, 12)
    assert {
        "scenario",
        "traffic_type",
        "strategy",
        "current_route",
        "paths",
        "decision",
        "log",
        "impair_level",
        "switches",
    } <= set(snapshot)
    for name in ("path_a", "path_b"):
        path = snapshot["paths"][name]
        assert {"rtt_ms", "loss_rate", "jitter_ms", "throughput_mbps", "pps", "bps", "prediction"} <= set(path)
        assert path["prediction"] is not None  # warmed up after WINDOW ticks
    assert "reason" in snapshot["decision"]


def test_set_strategy_rejects_unknown_value(model):
    controller = LiveController(model)
    with pytest.raises(ValueError, match="Unknown strategy"):
        controller.set_strategy("bogus")


def test_set_scenario_resets_route_and_clock(model):
    controller = LiveController(model, strategy="ml")
    controller.degrade(4)
    _run(controller, 30)
    controller.set_scenario("bulk_throughput_tradeoff")
    assert controller.current_route == "path_a"
    assert controller.step == 0
    assert controller.switches == 0


def test_set_scenario_rejects_unknown_value(model):
    controller = LiveController(model)
    with pytest.raises(ValueError, match="Unknown scenario"):
        controller.set_scenario("nope")
