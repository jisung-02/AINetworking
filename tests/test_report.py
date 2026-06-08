from pathlib import Path

import pandas as pd

from routing_optimizer.experiment import STRATEGIES
from routing_optimizer.live_metrics import RESULT_COLUMNS
from routing_optimizer.report import create_metric_plots, create_summary_table
from routing_optimizer.scenarios import build_scenarios


def complete_result_rows(first_row: dict[str, object] | None = None) -> list[dict[str, object]]:
    rows = []
    seen = set()
    if first_row is not None:
        rows.append(first_row)
        seen.add((first_row["scenario_name"], first_row["strategy"]))
    for scenario in build_scenarios():
        for strategy in STRATEGIES:
            key = (scenario.name, strategy)
            if key in seen:
                continue
            rows.append(
                {
                    "scenario_name": scenario.name,
                    "strategy": strategy,
                    "avg_rtt_ms": 55.0,
                    "loss_rate": 0.005,
                    "jitter_ms": 8.0,
                    "throughput_mbps": 25.0,
                    "route_flaps": 1,
                    "sla_violations": 0,
                }
            )
    return rows


def sample_results(path: Path) -> None:
    pd.DataFrame(
        [
            {
                "scenario_name": "interactive_predictive_degradation",
                "strategy": "static",
                "avg_rtt_ms": 140.0,
                "loss_rate": 0.05,
                "jitter_ms": 30.0,
                "throughput_mbps": 10.0,
                "route_flaps": 0,
                "sla_violations": 1,
            },
            {
                "scenario_name": "interactive_predictive_degradation",
                "strategy": "rule",
                "avg_rtt_ms": 90.0,
                "loss_rate": 0.02,
                "jitter_ms": 20.0,
                "throughput_mbps": 18.0,
                "route_flaps": 3,
                "sla_violations": 0,
            },
            {
                "scenario_name": "interactive_predictive_degradation",
                "strategy": "ml",
                "avg_rtt_ms": 55.0,
                "loss_rate": 0.005,
                "jitter_ms": 8.0,
                "throughput_mbps": 25.0,
                "route_flaps": 1,
                "sla_violations": 0,
            },
        ]
    ).to_csv(path, index=False)


def test_create_summary_table_contains_strategy_metrics(tmp_path: Path):
    csv_path = tmp_path / "results.csv"
    sample_results(csv_path)

    table = create_summary_table(csv_path)

    assert "interactive_predictive_degradation" in table
    assert "static" in table
    assert "rule" in table
    assert "ml" in table
    assert "route_flaps" in table


def test_create_summary_table_generates_missing_results_csv(tmp_path: Path):
    csv_path = tmp_path / "missing_results.csv"

    table = create_summary_table(csv_path)

    assert csv_path.exists()
    assert "interactive_predictive_degradation" in table
    assert "ml" in table


def test_create_summary_table_regenerates_invalid_results_csv(tmp_path: Path, monkeypatch):
    required_row = {
        "scenario_name": "interactive_predictive_degradation",
        "strategy": "ml",
        "avg_rtt_ms": 55.0,
        "loss_rate": 0.005,
        "jitter_ms": 8.0,
        "throughput_mbps": 25.0,
        "route_flaps": 1,
        "sla_violations": 0,
    }

    def fake_run_simulated_comparison(output_csv):
        pd.DataFrame(complete_result_rows(required_row)).to_csv(output_csv, index=False)
        return []

    monkeypatch.setattr("routing_optimizer.simulation.run_simulated_comparison", fake_run_simulated_comparison)

    valid_row = "interactive_predictive_degradation,ml,55,0.005,8,25,1,0\n"
    for filename, content in {
        "empty.csv": "",
        "header_only.csv": ",".join(RESULT_COLUMNS) + "\n",
        "bad_values.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,bad,bad,bad,bad,bad,bad\n",
        "blank_values.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,,,,,,\n",
        "negative_values.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,-10,-0.5,-1,-2,-3,-1\n",
        "fractional_flaps.csv": ",".join(RESULT_COLUMNS) + "\ninteractive_predictive_degradation,ml,55,0.005,8,25,1.5,0\n",
        "partial_matrix.csv": ",".join(RESULT_COLUMNS) + "\n" + valid_row,
        "duplicate_pair.csv": ",".join(RESULT_COLUMNS) + "\n" + valid_row + valid_row,
        "wrong_columns.csv": "not,a,valid,shape\n1,2,3,4\n",
    }.items():
        csv_path = tmp_path / filename
        csv_path.write_text(content)

        table = create_summary_table(csv_path)

        assert "interactive_predictive_degradation" in table
        assert "ml" in table
        assert "bad" not in table
        assert "nan" not in table.lower()
        assert "1.5" not in table
        assert "not" not in table
        assert len(table.splitlines()) == 2 + len(build_scenarios()) * len(STRATEGIES)


def test_create_metric_plots_writes_pngs(tmp_path: Path):
    csv_path = tmp_path / "results.csv"
    output_dir = tmp_path / "figures"
    sample_results(csv_path)

    outputs = create_metric_plots(csv_path, output_dir)

    assert {path.name for path in outputs} == {
        "latency_loss_throughput.png",
        "route_flaps.png",
    }
    for path in outputs:
        assert path.exists()
        assert path.stat().st_size > 0


def test_readme_explains_ai_validity_and_demo_flow():
    readme = Path("README.md").read_text()

    for text in ["future-performance prediction", "static", "rule", "ML", "dashboard", "route add", "iperf3"]:
        assert text in readme


def test_readme_runs_observer_and_dashboard_in_separate_terminals():
    readme = Path("README.md").read_text()

    assert "Terminal 1" in readme
    assert "scripts/run_observer.sh" in readme
    assert "Terminal 2" in readme
    assert "scripts/run_dashboard.sh" in readme
