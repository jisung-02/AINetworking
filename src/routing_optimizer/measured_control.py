"""Measured decisions and confirmed Linux route state; no synthetic fallback."""
import time

from routing_optimizer.controller import DecisionContext, PathMetrics, choose_ml_route, choose_rule_route, choose_static_route
from routing_optimizer.dataset import INPUT_SECONDS, MAX_SAMPLE_GAP, record_samples, recent_window, window_features
from routing_optimizer.live_metrics import default_path_metrics, telemetry_status, merge_observer_metrics
from routing_optimizer.model import TRAFFIC_WEIGHTS, predict_with_uncertainty, prediction_uncertainty_cost, workload_utility


class MeasuredController:
    def __init__(self, model, read_route, apply_route, strategy='ml', traffic_type='interactive'):
        metadata = getattr(model, 'routing_metadata', {})
        if model is not None and metadata.get('source') != 'measured':
            raise ValueError('Live mode requires a model trained from measured records')
        self.model, self.read_route, self.apply_route = model, read_route, apply_route
        if traffic_type not in TRAFFIC_WEIGHTS:
            raise ValueError("Invalid traffic type")
        if model is not None and traffic_type not in metadata.get("traffic_types", []):
            raise ValueError("Model has no measured training data for this traffic type")
        self.traffic_type = traffic_type
        self.set_strategy(strategy)
        self.current_route = 'unknown'
        self.paused = True
        self.error = None
        self.switches = 0
        self.log = []
        self.last_switch = None
        self.last_timestamp = None
        self.run_id = None
        self.buffers = {name: [] for name in ('path_a', 'path_b')}
        self.paths = {name: default_path_metrics(name) for name in self.buffers}
        self.decision = {'reason': 'paused', 'selected': 'unknown', 'switch_score': 0.0}
        self.updated_at = None
        self.status = 'missing'

    def set_strategy(self, strategy):
        if strategy not in ('static', 'rule', 'ml'):
            raise ValueError(f'Unknown strategy: {strategy}')
        self.strategy = strategy

    def pause(self):
        self.paused = True

    def resume(self):
        route = self.read_route()
        if route not in self.buffers:
            raise RuntimeError('Cannot resume: forward/reply route is unknown or inconsistent')
        self.current_route = route
        self.last_switch = time.time()
        self.paused, self.error = False, None

    def force_route(self, route):
        if route not in self.buffers:
            raise ValueError(f'Unknown path: {route}')
        self.paused = True
        try:
            self.current_route = self.read_route()
            self._apply(route, 'manual', time.time())
            self.error = None
        except Exception as exc:
            self._fail(exc)
            raise
        return self.state()

    def _apply(self, route, reason, now):
        previous = self.current_route
        confirmed = self.apply_route(route)
        if confirmed != route:
            raise RuntimeError('Route application was not confirmed')
        self.current_route = confirmed
        self.last_switch = now
        if previous != route:
            self.switches += 1
            self.log.insert(0, {'timestamp': now, 'from': previous, 'to': route, 'reason': reason})
            del self.log[30:]

    def _fail(self, exc):
        self.error, self.paused = str(exc), True
        try:
            self.current_route = self.read_route()
        except Exception:
            self.current_route = 'unknown'
        self.decision = {'reason': 'control_error', 'selected': self.current_route, 'switch_score': 0.0}

    def tick(self, record, now=None):
        now = time.time() if now is None else now
        previous_paths = self.paths
        self.status = telemetry_status(record, now)
        self.updated_at = record.get('timestamp')
        self.paths = {name: default_path_metrics(name) for name in self.buffers}
        try:
            observed = self.read_route()
            if observed not in self.buffers:
                raise RuntimeError('Forward/reply route is unknown or inconsistent')
            if observed != self.current_route:
                self.last_switch = now
                self.current_route = observed
            if self.status != 'fresh':
                self.buffers = {name: [] for name in self.buffers}
                return self._hold(f'{self.status}_telemetry')
            try:
                samples = record_samples(record)
            except (KeyError, TypeError, ValueError):
                self.buffers = {name: [] for name in self.buffers}
                return self._hold('incomplete_telemetry')
            self.paths = {name: merge_observer_metrics(default_path_metrics(name), record['paths'][name])
                          for name in self.buffers}
            if record['traffic_type'] != self.traffic_type:
                self.buffers = {name: [] for name in self.buffers}
                return self._hold('traffic_type_mismatch')
            if self.run_id != record['run_id']:
                self.buffers = {name: [] for name in self.buffers}
                self.last_timestamp = None
                self.run_id = record['run_id']
            if self.last_timestamp is not None and record['timestamp'] <= self.last_timestamp:
                if record['timestamp'] == self.last_timestamp:
                    for name in self.paths:
                        self.paths[name]['prediction'] = previous_paths[name]['prediction']
                return self._hold('waiting_for_sample')
            self.last_timestamp = record['timestamp']
            for name, sample in samples.items():
                self.buffers[name].append(sample)
                cutoff = sample.timestamp - INPUT_SECONDS - MAX_SAMPLE_GAP
                self.buffers[name] = [s for s in self.buffers[name] if s.timestamp >= cutoff]
            seconds = max(0.0, now - self.last_switch) if self.last_switch is not None else 0.0
            predicted, stds = {}, {}
            for name, buffer in self.buffers.items():
                window = recent_window(buffer)
                if window and self.model is not None:
                    predicted[name], stds[name] = predict_with_uncertainty(
                        self.model, window_features(window, self.traffic_type, name, seconds))
                    self.paths[name]['prediction'] = predicted[name]
            if self.paused:
                return self._hold('paused')
            if self.strategy == 'static':
                decision = choose_static_route(self.current_route)
            elif self.strategy == 'rule':
                decision = choose_rule_route(self.current_route, {
                    name: PathMetrics(p.rtt_ms, p.loss_rate) for name, p in samples.items()})
            else:
                if self.model is None:
                    return self._hold('model_missing')
                if len(predicted) != 2:
                    return self._hold('warming_up')
                candidate = min(predicted, key=lambda name: workload_utility(predicted[name], self.traffic_type))
                decision = choose_ml_route(DecisionContext(
                    self.current_route, self.traffic_type, predicted, seconds, 5.0, 8.0,
                    prediction_uncertainty_cost(stds[candidate], self.traffic_type)))
            self.decision = {'reason': decision.reason, 'selected': decision.selected_route,
                             'switch_score': decision.switch_score}
            if decision.selected_route != self.current_route:
                self._apply(decision.selected_route, decision.reason, now)
        except Exception as exc:
            self._fail(exc)
        return self.state()

    def _hold(self, reason):
        self.decision = {'reason': reason, 'selected': self.current_route, 'switch_score': 0.0}
        return self.state()

    def state(self):
        return {'enabled': True, 'mode': 'live', 'source': 'measured', 'paused': self.paused,
                'error': self.error, 'current_route': self.current_route, 'strategy': self.strategy,
                'traffic_type': self.traffic_type, 'updated_at': self.updated_at,
                'telemetry_status': self.status, 'decision': dict(self.decision),
                'paths': {name: dict(path) for name, path in self.paths.items()},
                'switches': self.switches, 'log': list(self.log),
                'model_source': getattr(self.model, 'routing_metadata', {}).get('source')}
