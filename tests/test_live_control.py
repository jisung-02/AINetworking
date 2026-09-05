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


def test_measured_controller_only_records_confirmed_switch_and_pauses_on_failure():
    from routing_optimizer.measured_control import MeasuredController

    kernel = {'route': 'path_a', 'fail': True}
    def apply(route):
        if kernel['fail']:
            raise RuntimeError('readback failed')
        kernel['route'] = route
        return route
    controller = MeasuredController(None, lambda: kernel['route'], apply, strategy='rule')
    def record(t):
        return {'source': 'measured', 'run_id': 'eval', 'timestamp': t,
                'traffic_type': 'interactive', 'current_route': kernel['route'],
                'paths': {p: {'pps': 10., 'bps': 800., 'rtt_ms': rtt,
                              'loss_rate': 0., 'jitter_ms': 1., 'throughput_mbps': 20.}
                          for p, rtt in [('path_a', 200.), ('path_b', 20.)]}}
    controller.resume()
    state = controller.tick(record(100), now=100)
    assert state['current_route'] == 'path_a'
    assert state['switches'] == 0
    assert state['paused']
    assert 'readback failed' in state['error']
    kernel['fail'] = False
    controller.force_route('path_b')
    assert controller.state()['current_route'] == 'path_b'
    assert controller.state()['paused']
    controller.resume()
    state = controller.tick(record(100), now=110)
    assert state['decision']['reason'] == 'stale_telemetry'
    assert state['paths']['path_a']['prediction'] is None


def test_live_ml_requires_measured_model_and_full_window(model):
    from routing_optimizer.measured_control import MeasuredController

    with pytest.raises(ValueError, match='measured'):
        MeasuredController(model, lambda: 'path_a', lambda route: route)


def test_measured_ml_exits_initial_cooldown_after_full_window(model, monkeypatch):
    from copy import deepcopy
    from routing_optimizer.measured_control import MeasuredController
    measured_model = deepcopy(model)
    measured_model.routing_metadata = {'source': 'measured', 'traffic_types': ['interactive']}
    monkeypatch.setattr('routing_optimizer.measured_control.time.time', lambda: 100.)
    kernel = {'route': 'path_a'}
    def apply(route):
        kernel['route'] = route
        return route
    active = MeasuredController(measured_model, lambda: kernel['route'], apply)
    active.resume()
    for t in range(100, 111):
        state = active.tick({'source': 'measured', 'timestamp': float(t), 'run_id': 'new',
                            'traffic_type': 'interactive', 'current_route': kernel['route'],
                            'paths': {name: {'pps': 100., 'bps': 80000., 'rtt_ms': rtt, 'loss_rate': 0.,
                                             'jitter_ms': 1., 'throughput_mbps': 20.}
                                      for name, rtt in [('path_a', 200.), ('path_b', 20.)]}}, now=float(t))
    assert state['decision']['reason'] in ('predicted_gain', 'already_best', 'switch_penalty_hold')
    assert state['paths']['path_a']['prediction'] is not None


def test_incomplete_probe_holds_then_recovers_without_manual_resume():
    from routing_optimizer.measured_control import MeasuredController
    active = MeasuredController(None, lambda: 'path_a', lambda route: route, strategy='static')
    active.resume()
    record = {'source': 'measured', 'timestamp': 100., 'run_id': 'new', 'traffic_type': 'interactive',
              'current_route': 'path_a', 'paths': {name: {'pps': None, 'bps': 10., 'rtt_ms': 10.,
              'loss_rate': 0., 'jitter_ms': 1., 'throughput_mbps': 10.} for name in ('path_a', 'path_b')}}
    assert active.tick(record, now=100.)['decision']['reason'] == 'incomplete_telemetry'
    assert not active.state()['paused']
    record['timestamp'] = 101.
    for path in record['paths'].values():
        path['pps'] = 1.
    assert active.tick(record, now=101.)['decision']['reason'] == 'static_baseline'


def test_duplicate_fresh_sample_keeps_prediction_visible(model, monkeypatch):
    from copy import deepcopy
    from routing_optimizer.measured_control import MeasuredController
    measured_model = deepcopy(model)
    measured_model.routing_metadata = {'source': 'measured', 'traffic_types': ['interactive']}
    active = MeasuredController(measured_model, lambda: 'path_a', lambda route: route)
    record = {'source': 'measured', 'run_id': 'one', 'traffic_type': 'interactive', 'current_route': 'path_a',
              'paths': {p: {'pps': 1., 'bps': 10., 'rtt_ms': 20., 'loss_rate': 0., 'jitter_ms': 1.,
                            'throughput_mbps': 10.} for p in ('path_a', 'path_b')}}
    for t in range(100, 111):
        record['timestamp'] = float(t)
        state = active.tick(record, now=float(t))
    prediction = state['paths']['path_a']['prediction']
    assert prediction is not None
    duplicate = active.tick(record, now=110.5)
    assert duplicate['paths']['path_a']['prediction'] == prediction
