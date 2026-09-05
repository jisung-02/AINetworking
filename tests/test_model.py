import pandas as pd
import pytest

from routing_optimizer.dataset import FEATURE_COLUMNS, TARGET_COLUMNS
from routing_optimizer.model import (
    predict_future_performance,
    prediction_uncertainty_cost,
    train_model,
    train_model_from_frame,
    workload_utility,
)


def training_frame() -> pd.DataFrame:
    rows = [
        {
            "traffic_type": "interactive",
            "path_name": "path_a",
            "pps_mean_10s": 100,
            "bps_mean_10s": 800_000,
            "rtt_mean_10s": 20,
            "rtt_slope_10s": 8,
            "loss_mean_10s": 0.02,
            "loss_slope_10s": 0.004,
            "jitter_mean_10s": 18,
            "throughput_mean_10s": 25,
            "time_since_switch_s": 30,
            "next_5s_rtt": 120,
            "next_5s_loss": 0.08,
            "next_5s_jitter": 35,
            "next_5s_throughput": 18,
        },
        {
            "traffic_type": "interactive",
            "path_name": "path_b",
            "pps_mean_10s": 100,
            "bps_mean_10s": 700_000,
            "rtt_mean_10s": 35,
            "rtt_slope_10s": 0,
            "loss_mean_10s": 0.0,
            "loss_slope_10s": 0.0,
            "jitter_mean_10s": 8,
            "throughput_mean_10s": 20,
            "time_since_switch_s": 30,
            "next_5s_rtt": 35,
            "next_5s_loss": 0.0,
            "next_5s_jitter": 8,
            "next_5s_throughput": 20,
        },
        {
            "traffic_type": "bulk",
            "path_name": "path_a",
            "pps_mean_10s": 300,
            "bps_mean_10s": 20_000_000,
            "rtt_mean_10s": 15,
            "rtt_slope_10s": 0,
            "loss_mean_10s": 0.01,
            "loss_slope_10s": 0.0,
            "jitter_mean_10s": 5,
            "throughput_mean_10s": 15,
            "time_since_switch_s": 30,
            "next_5s_rtt": 15,
            "next_5s_loss": 0.01,
            "next_5s_jitter": 5,
            "next_5s_throughput": 15,
        },
        {
            "traffic_type": "bulk",
            "path_name": "path_b",
            "pps_mean_10s": 300,
            "bps_mean_10s": 80_000_000,
            "rtt_mean_10s": 45,
            "rtt_slope_10s": 0,
            "loss_mean_10s": 0.0,
            "loss_slope_10s": 0.0,
            "jitter_mean_10s": 8,
            "throughput_mean_10s": 80,
            "time_since_switch_s": 30,
            "next_5s_rtt": 45,
            "next_5s_loss": 0.0,
            "next_5s_jitter": 8,
            "next_5s_throughput": 80,
        },
    ]
    return pd.DataFrame(rows)


def test_train_model_predicts_four_future_targets():
    frame = training_frame()
    model = train_model_from_frame(frame)
    prediction = predict_future_performance(model, frame.iloc[0][FEATURE_COLUMNS])

    assert sorted(prediction) == sorted(TARGET_COLUMNS)


def test_train_model_generates_simulated_training_csv_when_missing(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"

    train_model(csv_path, model_path)

    assert csv_path.exists()
    assert model_path.exists()


def test_train_model_regenerates_empty_training_csv(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"
    csv_path.write_text("")

    train_model(csv_path, model_path)

    assert csv_path.read_text().startswith(",".join(FEATURE_COLUMNS + TARGET_COLUMNS))
    assert model_path.exists()


def test_train_model_regenerates_header_only_training_csv(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"
    csv_path.write_text(",".join(FEATURE_COLUMNS + TARGET_COLUMNS) + "\n")

    train_model(csv_path, model_path)

    assert len(pd.read_csv(csv_path)) > 0
    assert model_path.exists()


def test_train_model_regenerates_training_csv_with_invalid_values(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"
    csv_path.write_text(
        ",".join(FEATURE_COLUMNS + TARGET_COLUMNS)
        + "\n"
        + ",".join(["bad"] * len(FEATURE_COLUMNS + TARGET_COLUMNS))
        + "\n"
    )

    train_model(csv_path, model_path)

    frame = pd.read_csv(csv_path)
    assert len(frame) > 0
    assert frame["traffic_type"].isin(["interactive", "bulk", "realtime"]).all()
    assert model_path.exists()


def test_train_model_regenerates_training_csv_with_negative_physical_metrics(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"
    values = {
        "traffic_type": "interactive",
        "path_name": "path_a",
        "pps_mean_10s": -1,
        "bps_mean_10s": -1,
        "rtt_mean_10s": -1,
        "rtt_slope_10s": 0,
        "loss_mean_10s": -0.5,
        "loss_slope_10s": 0,
        "jitter_mean_10s": -1,
        "throughput_mean_10s": -1,
        "time_since_switch_s": -1,
        "next_5s_rtt": -1,
        "next_5s_loss": -0.5,
        "next_5s_jitter": -1,
        "next_5s_throughput": -1,
    }
    csv_path.write_text(
        ",".join(FEATURE_COLUMNS + TARGET_COLUMNS)
        + "\n"
        + ",".join(str(values[column]) for column in FEATURE_COLUMNS + TARGET_COLUMNS)
        + "\n"
    )

    train_model(csv_path, model_path)

    frame = pd.read_csv(csv_path)
    assert (frame["pps_mean_10s"] >= 0).all()
    assert (frame["loss_mean_10s"].between(0, 1)).all()
    assert model_path.exists()


def test_train_model_regenerates_training_csv_with_wrong_columns(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"
    csv_path.write_text("not,a,valid,shape\n1,2,3,4\n")

    train_model(csv_path, model_path)

    assert csv_path.read_text().startswith(",".join(FEATURE_COLUMNS + TARGET_COLUMNS))
    assert model_path.exists()


def test_train_model_regenerates_training_csv_with_incomplete_coverage(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"
    row = {column: 1 for column in FEATURE_COLUMNS + TARGET_COLUMNS}
    row.update(
        {
            "traffic_type": "interactive",
            "path_name": "path_a",
            "loss_mean_10s": 0.1,
            "next_5s_loss": 0.1,
        }
    )
    pd.DataFrame([row]).to_csv(csv_path, index=False)

    train_model(csv_path, model_path)

    frame = pd.read_csv(csv_path)
    assert set(frame["traffic_type"]) == {"interactive", "bulk", "realtime"}
    assert set(frame["path_name"]) == {"path_a", "path_b"}
    assert len(frame) > 1
    assert model_path.exists()


def test_train_model_regenerates_training_csv_with_missing_workload_path_pairs(tmp_path):
    csv_path = tmp_path / "training.csv"
    model_path = tmp_path / "routing_model.joblib"
    base_row = {column: 1 for column in FEATURE_COLUMNS + TARGET_COLUMNS}
    base_row.update({"loss_mean_10s": 0.1, "next_5s_loss": 0.1})
    rows = []
    for traffic_type, path_name in [
        ("interactive", "path_a"),
        ("bulk", "path_b"),
        ("realtime", "path_a"),
    ]:
        rows.append({**base_row, "traffic_type": traffic_type, "path_name": path_name})
    pd.DataFrame(rows).to_csv(csv_path, index=False)

    train_model(csv_path, model_path)

    frame = pd.read_csv(csv_path)
    pairs = set(zip(frame["traffic_type"], frame["path_name"]))
    assert pairs == {
        ("interactive", "path_a"),
        ("interactive", "path_b"),
        ("bulk", "path_a"),
        ("bulk", "path_b"),
        ("realtime", "path_a"),
        ("realtime", "path_b"),
    }
    assert len(frame) > len(rows)
    assert model_path.exists()


def test_workload_utility_differs_by_traffic_type():
    low_latency = {
        "next_5s_rtt": 15.0,
        "next_5s_loss": 0.01,
        "next_5s_jitter": 5.0,
        "next_5s_throughput": 15.0,
    }
    high_throughput = {
        "next_5s_rtt": 45.0,
        "next_5s_loss": 0.0,
        "next_5s_jitter": 8.0,
        "next_5s_throughput": 80.0,
    }

    assert workload_utility(low_latency, "interactive") < workload_utility(high_throughput, "interactive")
    assert workload_utility(high_throughput, "bulk") < workload_utility(low_latency, "bulk")
    assert workload_utility(low_latency, "realtime") < workload_utility(high_throughput, "realtime")


def test_workload_utility_rejects_invalid_prediction_values():
    valid_prediction = {
        "next_5s_rtt": 15.0,
        "next_5s_loss": 0.01,
        "next_5s_jitter": 5.0,
        "next_5s_throughput": 15.0,
    }
    invalid_predictions = [
        {"next_5s_rtt": 15.0},
        {**valid_prediction, "next_5s_rtt": float("nan")},
        {**valid_prediction, "next_5s_loss": -0.1},
        {**valid_prediction, "next_5s_loss": 1.1},
        {**valid_prediction, "next_5s_throughput": -1.0},
    ]

    for invalid_prediction in invalid_predictions:
        with pytest.raises(ValueError, match="Invalid prediction values"):
            workload_utility(invalid_prediction, "interactive")


def test_prediction_uncertainty_cost_rejects_invalid_std_values():
    valid_stds = {
        "next_5s_rtt": 1.0,
        "next_5s_loss": 0.01,
        "next_5s_jitter": 1.0,
        "next_5s_throughput": 1.0,
    }
    invalid_stds = [
        {"next_5s_rtt": 1.0},
        {**valid_stds, "next_5s_rtt": float("nan")},
        {**valid_stds, "next_5s_rtt": -1.0},
    ]

    for invalid_std in invalid_stds:
        with pytest.raises(ValueError, match="Invalid prediction uncertainty"):
            prediction_uncertainty_cost(invalid_std, "interactive")

    with pytest.raises(ValueError, match="Invalid prediction uncertainty"):
        prediction_uncertainty_cost(valid_stds, "interactive", scale=-1.0)


def test_measured_training_never_falls_back_to_simulation(tmp_path):
    from routing_optimizer.model import train_measured_model
    with pytest.raises((ValueError, FileNotFoundError)):
        train_measured_model([tmp_path / 'missing.jsonl'], tmp_path / 'model.joblib')
    invalid = tmp_path / 'invalid.jsonl'
    invalid.write_text('[]\n')
    with pytest.raises(ValueError):
        train_measured_model([invalid], tmp_path / 'model.joblib')
    assert not (tmp_path / 'model.joblib').exists()
