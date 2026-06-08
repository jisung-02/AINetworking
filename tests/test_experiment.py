import pandas as pd

from routing_optimizer.experiment import ExperimentResult, STRATEGIES, build_experiment_plan, summarize_results, write_results
from routing_optimizer.live_metrics import RESULT_COLUMNS
from routing_optimizer.scenarios import build_scenarios


def test_run_demo_sets_pythonpath_for_src_layout():
    script = __import__("pathlib").Path("scripts/run_demo.sh").read_text()

    assert "PYTHONPATH=src" in script


def test_experiment_plan_runs_all_strategies_for_all_scenarios():
    plan = build_experiment_plan()
    scenarios = build_scenarios()

    assert len(plan) == len(scenarios) * len(STRATEGIES)
    assert {run.strategy for run in plan} == set(STRATEGIES)
    assert {run.scenario_name for run in plan} == {scenario.name for scenario in scenarios}


def test_summarize_results_includes_flaps_and_sla_violations():
    results = [
        ExperimentResult(
            scenario_name="interactive_predictive_degradation",
            strategy="rule",
            route_history=["path_a", "path_b", "path_a"],
            avg_rtt_ms=110.0,
            loss_rate=0.04,
            jitter_ms=20.0,
            throughput_mbps=10.0,
            sla_violated=True,
        ),
        ExperimentResult(
            scenario_name="interactive_predictive_degradation",
            strategy="ml",
            route_history=["path_a", "path_b", "path_b"],
            avg_rtt_ms=45.0,
            loss_rate=0.0,
            jitter_ms=8.0,
            throughput_mbps=20.0,
            sla_violated=False,
        ),
    ]

    summary = summarize_results(results)

    assert summary[("interactive_predictive_degradation", "rule")]["route_flaps"] == 2
    assert summary[("interactive_predictive_degradation", "rule")]["sla_violations"] == 1
    assert summary[("interactive_predictive_degradation", "ml")]["route_flaps"] == 1
    assert summary[("interactive_predictive_degradation", "ml")]["sla_violations"] == 0


def test_write_results_uses_dashboard_result_columns(tmp_path):
    path = tmp_path / "results.csv"
    result = ExperimentResult(
        scenario_name="interactive_predictive_degradation",
        strategy="ml",
        route_history=["path_a", "path_b"],
        avg_rtt_ms=45.0,
        loss_rate=0.0,
        jitter_ms=8.0,
        throughput_mbps=20.0,
        sla_violated=False,
    )

    write_results(path, [result])

    frame = pd.read_csv(path)
    assert frame.columns.tolist() == RESULT_COLUMNS
    assert frame.loc[0, "route_flaps"] == 1
    assert frame.loc[0, "sla_violations"] == 0
