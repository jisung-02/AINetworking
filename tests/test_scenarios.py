from routing_optimizer.scenarios import build_scenarios


def test_build_scenarios_contains_ai_validity_cases():
    scenarios = build_scenarios()
    names = [scenario.name for scenario in scenarios]

    assert names == [
        "interactive_predictive_degradation",
        "bulk_throughput_tradeoff",
        "realtime_jitter_loss_stability",
        "route_flap_prevention",
    ]


def test_scenarios_cover_required_traffic_types():
    traffic_types = {scenario.traffic_type for scenario in build_scenarios()}

    assert {"interactive", "bulk", "realtime"}.issubset(traffic_types)


def test_scenarios_document_rule_weakness_and_ml_behavior():
    for scenario in build_scenarios():
        assert scenario.rule_weakness
        assert scenario.expected_ml_behavior
        assert scenario.sla.max_loss_rate >= 0
        assert scenario.sla.max_jitter_ms > 0
