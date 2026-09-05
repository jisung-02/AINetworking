from routing_optimizer.experiment import STRATEGIES, summarize_results
from routing_optimizer.model import predict_with_uncertainty, train_model_from_frame
from routing_optimizer.scenarios import build_scenarios
from routing_optimizer.simulation import (
    EVAL_SEED,
    EVAL_STEPS,
    TRAIN_SEEDS,
    WINDOW,
    build_training_frame,
    run_simulated_comparison,
)


def _by_key(results):
    return {(result.scenario_name, result.strategy): result for result in results}


def _first_switch_index(route_history):
    start = route_history[0]
    for index, route in enumerate(route_history):
        if route != start:
            return index
    return None


def test_eval_rollout_is_held_out_from_training():
    # Generalization, not memorization: the evaluation seed must never be used
    # to produce training data.
    assert EVAL_SEED not in TRAIN_SEEDS


def test_comparison_runs_every_strategy_for_every_scenario():
    results = run_simulated_comparison()
    assert len(results) == len(build_scenarios()) * len(STRATEGIES)
    assert {result.strategy for result in results} == set(STRATEGIES)


def test_comparison_is_deterministic():
    first = _by_key(run_simulated_comparison())
    second = _by_key(run_simulated_comparison())
    assert first == second


def test_training_frame_uses_noise_and_a_non_degenerate_switch_feature():
    frame = build_training_frame()
    assert not frame.empty
    # time_since_switch_s is now varied, not a constant dead column.
    assert frame["time_since_switch_s"].nunique() > 1
    # Noise means repeated windows are not identical, so the model's per-tree
    # spread (the confidence penalty) is genuinely non-zero somewhere.
    model = train_model_from_frame(frame)
    _means, stds = predict_with_uncertainty(model, frame.iloc[0])
    assert any(value > 0.0 for value in stds.values())


def test_ml_beats_baselines_where_each_scenario_is_designed_to_show_it():
    results = _by_key(run_simulated_comparison())

    # Predictive degradation: ML leaves the degrading path before the static
    # baseline suffers a sustained SLA breach.
    static = results[("interactive_predictive_degradation", "static")]
    ml = results[("interactive_predictive_degradation", "ml")]
    assert static.sla_violated
    assert not ml.sla_violated

    # Bulk tradeoff: ML follows predicted throughput; rule stays on low-RTT path.
    rule = results[("bulk_throughput_tradeoff", "rule")]
    ml = results[("bulk_throughput_tradeoff", "ml")]
    assert ml.throughput_mbps > rule.throughput_mbps
    assert not ml.sla_violated

    # Realtime: ML avoids the unstable jitter/loss path the rule cannot detect.
    rule = results[("realtime_jitter_loss_stability", "rule")]
    ml = results[("realtime_jitter_loss_stability", "ml")]
    assert ml.jitter_ms < rule.jitter_ms
    assert not ml.sla_violated

    # Flap prevention: cooldown + penalties keep ML far calmer than the rule.
    rule = results[("route_flap_prevention", "rule")]
    ml = results[("route_flap_prevention", "ml")]
    rule_flaps = summarize_results([rule])[(rule.scenario_name, "rule")]["route_flaps"]
    ml_flaps = summarize_results([ml])[(ml.scenario_name, "ml")]["route_flaps"]
    assert ml_flaps < rule_flaps


def test_predictive_degradation_ml_switches_after_observing_trend_but_before_rule():
    results = _by_key(run_simulated_comparison())
    rule = results[("interactive_predictive_degradation", "rule")]
    ml = results[("interactive_predictive_degradation", "ml")]

    assert ml.route_history[0] == "path_a"
    assert _first_switch_index(ml.route_history) is not None
    assert _first_switch_index(rule.route_history) is not None
    assert _first_switch_index(ml.route_history) < _first_switch_index(rule.route_history)


def test_route_history_has_one_entry_per_decision_step():
    results = run_simulated_comparison()
    expected_length = EVAL_STEPS - WINDOW
    for result in results:
        assert len(result.route_history) == expected_length


def test_long_simulation_never_generates_impossible_packet_loss():
    import random
    from routing_optimizer.simulation import scenario_environment
    paths = scenario_environment('interactive_predictive_degradation', 600, random.Random(1))
    assert all(0 <= point['loss'] <= 1 for path in paths for point in path)


def test_aggregate_reports_per_step_sla_breaches_hidden_by_average():
    from routing_optimizer.simulation import _aggregate, _point
    scenario = build_scenarios()[0]
    points = [_point(0, 0, 0, 100, 1, 8)] * 9 + [_point(200, 0, 0, 100, 1, 8)]
    result = _aggregate(scenario, 'static', ['path_a'] * 10, points)
    assert result.sla_violation_rate == 0.1


def test_benchmark_excludes_training_and_tuning_seeds():
    from routing_optimizer.evaluation import validate_eval_seeds
    import pytest
    with pytest.raises(ValueError, match='held out'):
        validate_eval_seeds([1])
    with pytest.raises(ValueError, match='held out'):
        validate_eval_seeds([7])
    assert validate_eval_seeds([20, 21]) == [20, 21]


def test_tuning_uses_one_fixed_switch_cost_for_all_candidates():
    from routing_optimizer.evaluation import policy_score
    from routing_optimizer.experiment import ExperimentResult
    result = ExperimentResult('s', 'rule_tuned', ['path_a', 'path_b', 'path_b'], 20., 0., 0., 0., False)
    # Interactive cost: 20 RTT + one switch at the fixed cost of 8.
    assert policy_score(result, 'interactive') == 28.
