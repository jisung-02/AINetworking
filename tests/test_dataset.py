import pytest

from routing_optimizer.dataset import (
    FEATURE_COLUMNS,
    TARGET_COLUMNS,
    TelemetrySample,
    append_training_rows,
    build_training_row,
    row_to_csv_record,
)


def make_sample(timestamp: float, rtt: float, loss: float, throughput: float) -> TelemetrySample:
    return TelemetrySample(
        timestamp=timestamp,
        path_name="path_a",
        pps=100.0,
        bps=800_000.0,
        avg_packet_size=1000.0,
        rtt_ms=rtt,
        loss_rate=loss,
        jitter_ms=5.0,
        throughput_mbps=throughput,
        current_route="path_a",
    )


def make_path_b_sample(timestamp: float, rtt: float, loss: float, throughput: float) -> TelemetrySample:
    return TelemetrySample(
        timestamp=timestamp,
        path_name="path_b",
        pps=100.0,
        bps=800_000.0,
        avg_packet_size=1000.0,
        rtt_ms=rtt,
        loss_rate=loss,
        jitter_ms=5.0,
        throughput_mbps=throughput,
        current_route="path_b",
    )


def test_feature_and_target_columns_are_future_performance_based():
    assert "target_cost" not in FEATURE_COLUMNS
    assert "target_cost" not in TARGET_COLUMNS
    assert TARGET_COLUMNS == [
        "next_5s_rtt",
        "next_5s_loss",
        "next_5s_jitter",
        "next_5s_throughput",
    ]


def test_build_training_row_uses_recent_window_features_and_future_targets():
    input_window = [
        make_sample(0.0, rtt=20.0, loss=0.00, throughput=30.0),
        make_sample(5.0, rtt=40.0, loss=0.02, throughput=25.0),
        make_sample(10.0, rtt=80.0, loss=0.04, throughput=20.0),
    ]
    future_window = [
        make_sample(11.0, rtt=100.0, loss=0.06, throughput=18.0),
        make_sample(15.0, rtt=120.0, loss=0.08, throughput=16.0),
    ]

    row = build_training_row(
        input_window=input_window,
        future_window=future_window,
        traffic_type="interactive",
        path_name="path_a",
        time_since_switch_s=12.0,
    )

    assert row.rtt_mean_10s == (20.0 + 40.0 + 80.0) / 3
    assert row.rtt_slope_10s == 6.0
    assert row.loss_slope_10s == 0.004
    assert row.next_5s_rtt == 110.0
    assert row.next_5s_loss == 0.07
    assert row.next_5s_throughput == 17.0


def test_build_training_row_rejects_invalid_telemetry_values():
    valid_input = [
        make_sample(0.0, rtt=20.0, loss=0.00, throughput=30.0),
        make_sample(10.0, rtt=30.0, loss=0.01, throughput=25.0),
    ]
    valid_future = [make_sample(15.0, rtt=35.0, loss=0.02, throughput=22.0)]
    invalid_cases = [
        ([make_sample(0.0, rtt=float("nan"), loss=0.0, throughput=30.0)], valid_future),
        ([make_sample(0.0, rtt=20.0, loss=-0.1, throughput=30.0)], valid_future),
        ([make_sample(0.0, rtt=20.0, loss=1.1, throughput=30.0)], valid_future),
        (valid_input, [make_sample(15.0, rtt=35.0, loss=0.02, throughput=-1.0)]),
    ]

    for input_window, future_window in invalid_cases:
        with pytest.raises(ValueError, match="Invalid telemetry sample"):
            build_training_row(
                input_window=input_window,
                future_window=future_window,
                traffic_type="interactive",
                path_name="path_a",
                time_since_switch_s=5.0,
            )

    with pytest.raises(ValueError, match="time_since_switch_s"):
        build_training_row(
            input_window=valid_input,
            future_window=valid_future,
            traffic_type="interactive",
            path_name="path_a",
            time_since_switch_s=-1.0,
        )


def test_build_training_row_rejects_non_chronological_windows():
    valid_input = [
        make_sample(0.0, rtt=20.0, loss=0.00, throughput=30.0),
        make_sample(10.0, rtt=30.0, loss=0.01, throughput=25.0),
    ]
    valid_future = [make_sample(15.0, rtt=35.0, loss=0.02, throughput=22.0)]
    invalid_cases = [
        (
            [
                make_sample(10.0, rtt=30.0, loss=0.01, throughput=25.0),
                make_sample(0.0, rtt=20.0, loss=0.0, throughput=30.0),
            ],
            valid_future,
        ),
        (
            [
                make_sample(0.0, rtt=20.0, loss=0.0, throughput=30.0),
                make_sample(0.0, rtt=30.0, loss=0.01, throughput=25.0),
            ],
            valid_future,
        ),
        (valid_input, [make_sample(9.0, rtt=35.0, loss=0.02, throughput=22.0)]),
        (
            valid_input,
            [
                make_sample(15.0, rtt=35.0, loss=0.02, throughput=22.0),
                make_sample(14.0, rtt=40.0, loss=0.03, throughput=20.0),
            ],
        ),
    ]

    for input_window, future_window in invalid_cases:
        with pytest.raises(ValueError, match="timestamp|future_window"):
            build_training_row(
                input_window=input_window,
                future_window=future_window,
                traffic_type="interactive",
                path_name="path_a",
                time_since_switch_s=5.0,
            )


def test_build_training_row_rejects_invalid_or_mismatched_labels():
    path_a_input = [
        make_sample(0.0, rtt=20.0, loss=0.00, throughput=30.0),
        make_sample(10.0, rtt=30.0, loss=0.01, throughput=25.0),
    ]
    path_a_future = [make_sample(15.0, rtt=35.0, loss=0.02, throughput=22.0)]
    path_b_future = [make_path_b_sample(15.0, rtt=35.0, loss=0.02, throughput=22.0)]

    with pytest.raises(ValueError, match="traffic_type"):
        build_training_row(
            input_window=path_a_input,
            future_window=path_a_future,
            traffic_type="unknown",
            path_name="path_a",
            time_since_switch_s=5.0,
        )

    with pytest.raises(ValueError, match="path_name"):
        build_training_row(
            input_window=path_a_input,
            future_window=path_a_future,
            traffic_type="interactive",
            path_name="path_c",
            time_since_switch_s=5.0,
        )

    with pytest.raises(ValueError, match="path_name"):
        build_training_row(
            input_window=path_a_input,
            future_window=path_b_future,
            traffic_type="interactive",
            path_name="path_a",
            time_since_switch_s=5.0,
        )


def test_row_to_csv_record_has_all_model_columns():
    row = build_training_row(
        input_window=[
            make_sample(0.0, rtt=20.0, loss=0.00, throughput=30.0),
            make_sample(10.0, rtt=30.0, loss=0.01, throughput=25.0),
        ],
        future_window=[make_sample(15.0, rtt=35.0, loss=0.02, throughput=22.0)],
        traffic_type="interactive",
        path_name="path_a",
        time_since_switch_s=5.0,
    )
    record = row_to_csv_record(row)

    for column in FEATURE_COLUMNS + TARGET_COLUMNS:
        assert column in record


def test_append_training_rows_writes_header_when_existing_file_is_empty(tmp_path):
    path = tmp_path / "training.csv"
    path.write_text("")
    row = build_training_row(
        input_window=[
            make_sample(0.0, rtt=20.0, loss=0.00, throughput=30.0),
            make_sample(10.0, rtt=30.0, loss=0.01, throughput=25.0),
        ],
        future_window=[make_sample(15.0, rtt=35.0, loss=0.02, throughput=22.0)],
        traffic_type="interactive",
        path_name="path_a",
        time_since_switch_s=5.0,
    )

    append_training_rows(path, [row])

    first_line = path.read_text().splitlines()[0]
    assert first_line == ",".join(FEATURE_COLUMNS + TARGET_COLUMNS)


def test_measured_training_uses_time_windows_and_never_crosses_runs():
    from routing_optimizer.dataset import build_measured_rows

    def record(t, run='one'):
        return {'source': 'measured', 'run_id': run, 'timestamp': float(t),
                'traffic_type': 'interactive', 'current_route': 'path_a',
                'paths': {p: {'pps': 10., 'bps': 800., 'rtt_ms': float(t),
                             'loss_rate': 0., 'jitter_ms': 1., 'throughput_mbps': 20.}
                          for p in ('path_a', 'path_b')}}
    rows = build_measured_rows([record(t) for t in range(16)])
    assert len(rows) == 2
    assert rows[0].rtt_mean_10s == 5.0
    assert rows[0].next_5s_rtt == 13.0
    assert build_measured_rows([record(t, 'one' if t < 8 else 'two') for t in range(16)]) == []
    assert build_measured_rows([record(t) for t in (0, 1, 2, 10, 11, 15)]) == []
