from pathlib import Path
import argparse
import math
import json
from numbers import Real

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from routing_optimizer.dataset import FEATURE_COLUMNS, TARGET_COLUMNS


# Signed per-target weights for the workload cost (lower cost = better path).
# Latency/jitter/loss are penalties; throughput is a benefit (negative weight).
# Keeping the weights in one table lets both the cost function and the
# uncertainty cost reuse the exact same notion of "what matters per workload".
TRAFFIC_WEIGHTS: dict[str, dict[str, float]] = {
    "interactive": {"next_5s_rtt": 1.0, "next_5s_jitter": 4.0, "next_5s_loss": 500.0, "next_5s_throughput": -0.05},
    "bulk": {"next_5s_rtt": 0.2, "next_5s_jitter": 0.2, "next_5s_loss": 300.0, "next_5s_throughput": -1.0},
    "realtime": {"next_5s_rtt": 0.4, "next_5s_jitter": 5.0, "next_5s_loss": 1000.0, "next_5s_throughput": -0.01},
}


def build_pipeline() -> Pipeline:
    # RandomForestRegressor natively supports multi-output regression, so we fit
    # one forest over all four targets instead of wrapping it in
    # MultiOutputRegressor (which would train four independent forests and
    # discard the shared structure). Native multi-output also lets us read
    # per-tree predictions for an honest uncertainty estimate.
    preprocessor = ColumnTransformer(
        transformers=[
            ("traffic_type", OneHotEncoder(handle_unknown="ignore"), ["traffic_type"]),
            ("path_name", OneHotEncoder(handle_unknown="ignore"), ["path_name"]),
        ],
        remainder="passthrough",
    )
    regressor = RandomForestRegressor(n_estimators=80, random_state=42, min_samples_leaf=1)
    return Pipeline(
        steps=[
            ("preprocessor", preprocessor),
            ("model", regressor),
        ]
    )


def train_model_from_frame(frame: pd.DataFrame) -> Pipeline:
    missing = [column for column in FEATURE_COLUMNS + TARGET_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"Missing training columns: {missing}")
    model = build_pipeline()
    model.fit(frame[FEATURE_COLUMNS], frame[TARGET_COLUMNS])
    return model


def predict_future_performance(model: Pipeline, feature_row) -> dict[str, float]:
    frame = pd.DataFrame([feature_row])[FEATURE_COLUMNS]
    values = model.predict(frame)[0]
    return {column: float(value) for column, value in zip(TARGET_COLUMNS, values)}


def predict_with_uncertainty(model: Pipeline, feature_row) -> tuple[dict[str, float], dict[str, float]]:
    """Predict next-window performance plus a per-target uncertainty estimate.

    The uncertainty is the standard deviation of the individual trees'
    predictions in the random forest. A wide spread across trees means the
    model is extrapolating into a region it has not seen much, which the
    controller treats as a reason to be more conservative about switching.
    """
    frame = pd.DataFrame([feature_row])[FEATURE_COLUMNS]
    preprocessor = model.named_steps["preprocessor"]
    forest = model.named_steps["model"]
    transformed = preprocessor.transform(frame)
    per_tree = np.stack([tree.predict(transformed)[0] for tree in forest.estimators_])
    means = per_tree.mean(axis=0)
    stds = per_tree.std(axis=0)
    mean_by_target = {column: float(value) for column, value in zip(TARGET_COLUMNS, means)}
    std_by_target = {column: float(value) for column, value in zip(TARGET_COLUMNS, stds)}
    return mean_by_target, std_by_target


def validate_target_values(
    values: dict[str, float],
    error_prefix: str,
    *,
    bound_loss: bool,
) -> None:
    missing = [target for target in TARGET_COLUMNS if target not in values]
    if missing:
        raise ValueError(f"{error_prefix}: missing targets {missing}")
    for target in TARGET_COLUMNS:
        value = values[target]
        if isinstance(value, bool) or not isinstance(value, Real):
            raise ValueError(f"{error_prefix}: non-numeric {target}")
        if not math.isfinite(value):
            raise ValueError(f"{error_prefix}: non-finite {target}")
        if value < 0:
            raise ValueError(f"{error_prefix}: negative {target}")
    if bound_loss and values["next_5s_loss"] > 1:
        raise ValueError(f"{error_prefix}: loss out of range")


def workload_utility(prediction: dict[str, float], traffic_type: str) -> float:
    weights = TRAFFIC_WEIGHTS.get(traffic_type)
    if weights is None:
        raise ValueError(f"Unknown traffic type: {traffic_type}")
    validate_target_values(prediction, "Invalid prediction values", bound_loss=True)
    return sum(weight * prediction[target] for target, weight in weights.items())


def prediction_uncertainty_cost(stds: dict[str, float], traffic_type: str, scale: float = 0.5) -> float:
    """Convert per-target prediction spread into a single confidence penalty.

    Uses the magnitude of the same per-workload weights as the cost function so
    the penalty lives in the same units as the predicted switching gain and can
    be subtracted from it directly in the ML controller.
    """
    weights = TRAFFIC_WEIGHTS.get(traffic_type)
    if weights is None:
        raise ValueError(f"Unknown traffic type: {traffic_type}")
    if isinstance(scale, bool) or not isinstance(scale, Real) or not math.isfinite(scale) or scale < 0:
        raise ValueError("Invalid prediction uncertainty: scale must be finite and non-negative")
    validate_target_values(stds, "Invalid prediction uncertainty", bound_loss=False)
    return scale * sum(abs(weight) * stds[target] for target, weight in weights.items())


TEXT_TRAINING_COLUMNS = ["traffic_type", "path_name"]
NUMERIC_TRAINING_COLUMNS = [
    column for column in FEATURE_COLUMNS + TARGET_COLUMNS if column not in TEXT_TRAINING_COLUMNS
]
NON_NEGATIVE_TRAINING_COLUMNS = [
    "pps_mean_10s",
    "bps_mean_10s",
    "rtt_mean_10s",
    "jitter_mean_10s",
    "throughput_mean_10s",
    "time_since_switch_s",
    "next_5s_rtt",
    "next_5s_jitter",
    "next_5s_throughput",
]
LOSS_TRAINING_COLUMNS = ["loss_mean_10s", "next_5s_loss"]
EXPECTED_TRAINING_PAIRS = {
    (traffic_type, path_name)
    for traffic_type in TRAFFIC_WEIGHTS
    for path_name in ["path_a", "path_b"]
}


def normalize_training_frame(frame: pd.DataFrame) -> pd.DataFrame | None:
    missing = [column for column in FEATURE_COLUMNS + TARGET_COLUMNS if column not in frame.columns]
    if missing or frame.empty:
        return None

    normalized = frame[FEATURE_COLUMNS + TARGET_COLUMNS].copy()
    for column in TEXT_TRAINING_COLUMNS:
        if normalized[column].isna().any() or normalized[column].astype(str).str.strip().eq("").any():
            return None
    if not normalized["traffic_type"].isin(TRAFFIC_WEIGHTS).all():
        return None
    if not normalized["path_name"].isin(["path_a", "path_b"]).all():
        return None
    if set(normalized["traffic_type"]) != set(TRAFFIC_WEIGHTS):
        return None
    if set(normalized["path_name"]) != {"path_a", "path_b"}:
        return None
    if set(zip(normalized["traffic_type"], normalized["path_name"])) != EXPECTED_TRAINING_PAIRS:
        return None

    for column in NUMERIC_TRAINING_COLUMNS:
        normalized[column] = pd.to_numeric(normalized[column], errors="coerce")
    if normalized[NUMERIC_TRAINING_COLUMNS].isna().any().any():
        return None
    if not normalized[NUMERIC_TRAINING_COLUMNS].apply(lambda values: values.map(math.isfinite)).all().all():
        return None
    if (normalized[NON_NEGATIVE_TRAINING_COLUMNS] < 0).any().any():
        return None
    if not normalized[LOSS_TRAINING_COLUMNS].apply(lambda values: values.between(0, 1)).all().all():
        return None
    return normalized


def load_or_create_training_frame(csv_path: Path) -> pd.DataFrame:
    if csv_path.exists():
        try:
            frame = pd.read_csv(csv_path)
        except (pd.errors.EmptyDataError, pd.errors.ParserError):
            return create_training_frame(csv_path)
        normalized = normalize_training_frame(frame)
        if normalized is not None:
            return normalized

    return create_training_frame(csv_path)


def create_training_frame(csv_path: Path) -> pd.DataFrame:
    from routing_optimizer.simulation import build_training_frame

    frame = build_training_frame()
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(csv_path, index=False)
    return frame


def train_model(csv_path: Path, model_path: Path) -> None:
    frame = load_or_create_training_frame(csv_path)
    model = train_model_from_frame(frame)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, model_path)


def load_model(model_path: Path) -> Pipeline:
    return joblib.load(model_path)


def train_measured_model(log_paths: list[Path], model_path: Path) -> dict:
    from dataclasses import asdict
    from routing_optimizer.collection import read_measurement_logs
    from routing_optimizer.dataset import build_measured_rows

    records = read_measurement_logs(log_paths)
    rows = build_measured_rows(records)
    if not rows:
        raise ValueError("No complete measured 10s input / 5s target windows; collect at least 20s with all probes running")
    model = train_model_from_frame(pd.DataFrame([asdict(row) for row in rows]))
    metadata = {"source": "measured", "input_seconds": 10, "future_seconds": 5,
                "run_ids": sorted({record['run_id'] for record in records if record.get('source') == 'measured' and record.get('run_id')}),
                "traffic_types": sorted({row.traffic_type for row in rows}), "training_rows": len(rows)}
    model.routing_metadata = metadata
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, model_path)
    model_path.with_suffix('.json').write_text(json.dumps(metadata, indent=2) + "\n")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default="data/experiments/training.csv")
    parser.add_argument("--model", default="models/routing_model.joblib")
    parser.add_argument("--measured-log", type=Path, action="append", help="Explicit measured training; repeat for multiple runs")
    args = parser.parse_args()
    if args.measured_log:
        try:
            metadata = train_measured_model(args.measured_log, Path(args.model))
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        print(metadata)
    else:
        train_model(Path(args.csv), Path(args.model))
    print(f"Saved model to {args.model}")


if __name__ == "__main__":
    main()
