"""Live, model-driven routing control loop for the dashboard.

The offline ``simulation`` module proves the ML advantage on a held-out rollout.
This module makes that same machinery run *live*: every tick it advances a noisy
synthetic environment, asks the pre-trained model to predict each path's next
window, runs the selected strategy's decision, and switches the route when the
strategy says so. The dashboard polls :meth:`LiveController.state` to show the
prediction, the decision reason, and the auto-switch log as they happen.

The model is loaded pre-trained (see ``model.train_model``); this loop never
trains. It reuses the exact decision code paths from ``controller`` and the same
feature builder from ``simulation`` so the live behavior matches the comparison.
"""

import random

from routing_optimizer.controller import (
    DecisionContext,
    PathMetrics,
    RouteDecision,
    choose_ml_route,
    choose_rule_route,
    choose_static_route,
)
from routing_optimizer.experiment import STRATEGIES
from routing_optimizer.model import (
    predict_with_uncertainty,
    prediction_uncertainty_cost,
    workload_utility,
)
from routing_optimizer.scenarios import build_scenarios
from routing_optimizer.simulation import (
    COOLDOWN_SECONDS,
    DT,
    SWITCHING_PENALTY,
    WINDOW,
    _feature_row,
    _point,
    scenario_environment,
)


ENV_STEPS = 600
MAX_IMPAIR = 4
LOG_LIMIT = 30
# Per-level impairment applied to path A when the operator hits "Degrade".
IMPAIR_RTT_MS = 60.0
IMPAIR_LOSS = 0.05
IMPAIR_JITTER_MS = 15.0
IMPAIR_THROUGHPUT_MBPS = 5.0


def _scenario_by_name(name: str):
    for scenario in build_scenarios():
        if scenario.name == name:
            return scenario
    raise ValueError(f"Unknown scenario: {name}")


def _clamp_prediction(prediction: dict[str, float]) -> dict[str, float]:
    """Keep model output inside the valid metric domain.

    The random forest can occasionally extrapolate slightly out of range under
    heavy impairment; clamping keeps ``workload_utility`` (which rejects loss > 1
    or negatives) from raising on an otherwise fine live tick.
    """
    clamped = {key: max(0.0, float(value)) for key, value in prediction.items()}
    if "next_5s_loss" in clamped:
        clamped["next_5s_loss"] = min(1.0, clamped["next_5s_loss"])
    return clamped


class LiveController:
    def __init__(self, model, scenario_name: str | None = None, strategy: str = "ml", env_seed: int = 0):
        self.paused = False
        self.error = None
        self.model = model
        self._env_seed = env_seed
        self.impair_level = 0
        scenarios = build_scenarios()
        self.set_strategy(strategy)
        self.set_scenario(scenario_name or scenarios[0].name)

    # --- configuration -------------------------------------------------
    def set_scenario(self, name: str) -> None:
        self.scenario = _scenario_by_name(name)
        rng = random.Random(self._env_seed * 7919 + len(name))
        self._env_a, self._env_b = scenario_environment(self.scenario.name, ENV_STEPS, rng)
        self.current_route = "path_a"
        self.step = 0
        self._last_switch_step = 0
        self.switches = 0
        self._buffer_a: list[dict[str, float]] = []
        self._buffer_b: list[dict[str, float]] = []
        self.switch_log: list[dict[str, object]] = []
        self._last_decision = {"reason": "warming_up", "switch_score": 0.0, "selected": "path_a"}
        self._state = self._build_state(None, None, None, None)

    def set_strategy(self, strategy: str) -> None:
        if strategy not in STRATEGIES:
            raise ValueError(f"Unknown strategy: {strategy}")
        self.strategy = strategy

    def degrade(self, delta: int = 1) -> None:
        self.impair_level = max(0, min(MAX_IMPAIR, self.impair_level + delta))

    def recover(self, delta: int = 1) -> None:
        self.degrade(-delta)

    # --- environment ---------------------------------------------------
    def _effective(self, base: dict[str, float], is_path_a: bool) -> dict[str, float]:
        if not is_path_a or self.impair_level == 0:
            return dict(base)
        level = self.impair_level
        return _point(
            rtt=base["rtt"] + IMPAIR_RTT_MS * level,
            loss=min(1.0, base["loss"] + IMPAIR_LOSS * level),
            jitter=base["jitter"] + IMPAIR_JITTER_MS * level,
            throughput=max(0.0, base["throughput"] - IMPAIR_THROUGHPUT_MBPS * level),
            pps=base["pps"],
            bps=base["bps"],
        )

    def _predict(self):
        if len(self._buffer_a) < WINDOW:
            return None, None, None, None
        seconds_since_switch = float(self.step - self._last_switch_step) * DT
        mean_a, std_a = predict_with_uncertainty(
            self.model, _feature_row(self._buffer_a, self.scenario.traffic_type, "path_a", seconds_since_switch)
        )
        mean_b, std_b = predict_with_uncertainty(
            self.model, _feature_row(self._buffer_b, self.scenario.traffic_type, "path_b", seconds_since_switch)
        )
        return _clamp_prediction(mean_a), std_a, _clamp_prediction(mean_b), std_b

    def _decide(self, eff_a, eff_b, pred_a, std_a, pred_b, std_b) -> RouteDecision:
        if self.strategy == "static":
            return choose_static_route(self.current_route)
        if self.strategy == "rule":
            metrics = {
                "path_a": PathMetrics(rtt_ms=eff_a["rtt"], loss_rate=eff_a["loss"]),
                "path_b": PathMetrics(rtt_ms=eff_b["rtt"], loss_rate=eff_b["loss"]),
            }
            return choose_rule_route(current_route=self.current_route, metrics=metrics)
        # ml
        if pred_a is None:
            return RouteDecision(selected_route=self.current_route, reason="warming_up", switch_score=0.0)
        predicted = {"path_a": pred_a, "path_b": pred_b}
        stds = {"path_a": std_a, "path_b": std_b}
        utilities = {name: workload_utility(pred, self.scenario.traffic_type) for name, pred in predicted.items()}
        candidate = min(utilities, key=utilities.get)
        confidence_penalty = prediction_uncertainty_cost(stds[candidate], self.scenario.traffic_type)
        seconds_since_switch = float(self.step - self._last_switch_step) * DT
        return choose_ml_route(
            DecisionContext(
                current_route=self.current_route,
                traffic_type=self.scenario.traffic_type,
                predicted_by_path=predicted,
                seconds_since_switch=seconds_since_switch,
                cooldown_seconds=COOLDOWN_SECONDS,
                switching_penalty=SWITCHING_PENALTY,
                confidence_penalty=confidence_penalty,
            )
        )

    # --- loop ----------------------------------------------------------
    def tick(self) -> dict[str, object]:
        index = self.step % ENV_STEPS
        eff_a = self._effective(self._env_a[index], True)
        eff_b = self._effective(self._env_b[index], False)
        self._buffer_a.append(eff_a)
        self._buffer_b.append(eff_b)
        if len(self._buffer_a) > WINDOW:
            self._buffer_a.pop(0)
        if len(self._buffer_b) > WINDOW:
            self._buffer_b.pop(0)

        pred_a, std_a, pred_b, std_b = self._predict()
        decision = (RouteDecision(self.current_route, "paused", 0.0) if self.paused else
                    self._decide(eff_a, eff_b, pred_a, std_a, pred_b, std_b))

        if decision.selected_route != self.current_route:
            self.switch_log.insert(
                0,
                {
                    "step": self.step,
                    "from": self.current_route,
                    "to": decision.selected_route,
                    "reason": decision.reason,
                },
            )
            del self.switch_log[LOG_LIMIT:]
            self.current_route = decision.selected_route
            self._last_switch_step = self.step
            self.switches += 1

        self._last_decision = {
            "reason": decision.reason,
            "switch_score": round(float(decision.switch_score), 3),
            "selected": decision.selected_route,
        }
        self._state = self._build_state(eff_a, eff_b, pred_a, pred_b)
        self.step += 1
        return self._state

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def force_route(self, route):
        if route not in ("path_a", "path_b"):
            raise ValueError(f"Unknown path: {route}")
        self.paused = True
        self.current_route = route
        self._last_switch_step = self.step
        self._state["current_route"] = route
        self._last_decision = {"reason": "manual", "selected": route, "switch_score": 0.0}
        self._state["decision"] = dict(self._last_decision)
        return self.state()

    def state(self) -> dict[str, object]:
        return {**self._state, "mode": "simulation", "source": "synthetic",
                "paused": self.paused, "error": None, "telemetry_status": "simulated"}

    # --- presentation --------------------------------------------------
    def _path_view(self, eff, prediction):
        if eff is None:
            return {
                "rtt_ms": 0.0,
                "loss_rate": 0.0,
                "jitter_ms": 0.0,
                "throughput_mbps": 0.0,
                "pps": 0.0,
                "bps": 0.0,
                "prediction": None,
            }
        return {
            "rtt_ms": round(eff["rtt"], 2),
            "loss_rate": round(eff["loss"], 4),
            "jitter_ms": round(eff["jitter"], 2),
            "throughput_mbps": round(eff["throughput"], 2),
            "pps": round(eff["pps"], 1),
            "bps": round(eff["bps"], 1),
            "prediction": None if prediction is None else {key: round(value, 3) for key, value in prediction.items()},
        }

    def _build_state(self, eff_a, eff_b, pred_a, pred_b) -> dict[str, object]:
        return {
            "enabled": True,
            "scenario": self.scenario.name,
            "traffic_type": self.scenario.traffic_type,
            "strategy": self.strategy,
            "current_route": self.current_route,
            "impair_level": self.impair_level,
            "step": self.step,
            "switches": self.switches,
            "decision": dict(self._last_decision),
            "paths": {
                "path_a": self._path_view(eff_a, pred_a),
                "path_b": self._path_view(eff_b, pred_b),
            },
            "log": [dict(entry) for entry in self.switch_log[:8]],
        }
