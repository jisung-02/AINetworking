from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from threading import RLock
import asyncio
import os
import subprocess

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictInt

from routing_optimizer.config import PATHS, SERVICE_HOST, SERVICE_IP
from routing_optimizer.experiment import STRATEGIES
from routing_optimizer.live_control import LiveController
from routing_optimizer.measured_control import MeasuredController
from routing_optimizer.live_metrics import build_metrics_snapshot, load_strategy_results, load_latest_record
from routing_optimizer.model import load_model
from routing_optimizer.measure import (build_iperf_client_command, build_iperf_server_command,
                                      build_iperf_stop_command, parse_iperf_summary)
from routing_optimizer.routes import (delete_route_command, replace_route_commands, privileged_command,
                                      read_service_route, apply_service_route, validate_cidr)
from routing_optimizer.scenarios import build_scenarios

CommandRunner = Callable[[list[str]], object]
PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = PROJECT_ROOT / 'web' / 'static'
DEFAULT_RESULTS_PATH = PROJECT_ROOT / 'data' / 'experiments' / 'strategy_comparison.csv'
DEFAULT_TELEMETRY_PATH = PROJECT_ROOT / 'logs' / 'measured.jsonl'
DEFAULT_MODEL_PATH = PROJECT_ROOT / 'models' / 'routing_model.joblib'
CONTROL_INTERVAL_SECONDS = 1.0


class ForceRouteRequest(BaseModel):
    path: str


class CustomRouteRequest(BaseModel):
    destination_cidr: str
    path: str


class DeleteRouteRequest(BaseModel):
    destination_cidr: str


class IperfProbeRequest(BaseModel):
    seconds: StrictInt = 3


class StrategyRequest(BaseModel):
    strategy: str


class ScenarioRequest(BaseModel):
    scenario: str


def default_command_runner(command: list[str]) -> str:
    completed = subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=75, cwd=PROJECT_ROOT)
    return completed.stdout


def build_or_reject(command_builder):
    try:
        return command_builder()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def run_command(command_runner, command):
    try:
        return command_runner(command)
    except subprocess.CalledProcessError as exc:
        raise HTTPException(status_code=502, detail=exc.output or str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def create_app(command_runner: CommandRunner = default_command_runner,
               results_path: Path = DEFAULT_RESULTS_PATH, telemetry_path: Path = DEFAULT_TELEMETRY_PATH,
               model_path: Path | None = None, mode: str = 'simulation', traffic_type: str = 'interactive') -> FastAPI:
    if mode not in ('simulation', 'live'):
        raise ValueError('mode must be simulation or live')
    model = load_model(model_path) if model_path and model_path.exists() else None
    controller = (MeasuredController(model, lambda: read_service_route(command_runner),
                                     lambda route: apply_service_route(route, command_runner), traffic_type=traffic_type)
                  if mode == 'live' else LiveController(model) if model is not None else None)
    lock = RLock()

    def tick():
        with lock:
            if mode == 'live':
                controller.tick(load_latest_record(telemetry_path))
            elif controller is not None:
                controller.tick()

    @asynccontextmanager
    async def lifespan(_app):
        async def run_loop():
            while True:
                await asyncio.to_thread(tick)
                await asyncio.sleep(CONTROL_INTERVAL_SECONDS)
        task = asyncio.create_task(run_loop()) if controller is not None else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title='eBPF AI Routing Optimizer', lifespan=lifespan)
    app.mount('/static', StaticFiles(directory=STATIC_DIR), name='static')

    def require_live():
        if mode != 'live':
            raise HTTPException(status_code=409, detail='This operation requires live mode')

    def require_controller():
        if controller is None:
            raise HTTPException(status_code=503, detail='No simulation model loaded; run scripts/run_demo.sh first')
        return controller

    def mutate(action):
        with lock:
            active = require_controller()
            try:
                action(active)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            return active.state()

    @app.get('/')
    def index():
        return FileResponse(STATIC_DIR / 'dashboard.html')

    @app.get('/api/status')
    def status():
        return {'mode': mode, 'service_ip': SERVICE_IP,
                'paths': {name: {'router_iface': path.router_iface, 'next_hop': path.next_hop,
                                  'baseline_delay_ms': path.baseline_delay_ms} for name, path in PATHS.items()},
                'strategies': STRATEGIES, 'traffic_type': traffic_type,
                'scenarios': [scenario.name for scenario in build_scenarios()]}

    @app.get('/api/metrics')
    def metrics():
        with lock:
            if mode == 'simulation':
                return controller.state() if controller else {**build_metrics_snapshot(''), 'mode': mode, 'source': 'synthetic'}
            snapshot = build_metrics_snapshot('', telemetry_path)
            try:
                snapshot['current_route'] = read_service_route(command_runner)
            except Exception as exc:
                snapshot['error'] = str(exc)
            if controller and snapshot['telemetry_status'] == 'fresh':
                state = controller.state()
                if state['updated_at'] == snapshot['updated_at'] and state['telemetry_status'] == 'fresh':
                    for name in PATHS:
                        snapshot['paths'][name]['prediction'] = state['paths'][name]['prediction']
            return snapshot

    @app.get('/api/results')
    def results():
        return {'source': 'synthetic', 'rows': load_strategy_results(results_path)}

    @app.get('/api/control')
    def control():
        with lock:
            return controller.state() if controller else {'enabled': False}

    @app.post('/api/control/strategy')
    def set_control_strategy(request: StrategyRequest):
        return mutate(lambda active: active.set_strategy(request.strategy))

    @app.post('/api/control/scenario')
    def set_control_scenario(request: ScenarioRequest):
        if mode != 'simulation':
            raise HTTPException(status_code=409, detail='Scenarios generate synthetic data; live traffic type is configured at startup')
        return mutate(lambda active: active.set_scenario(request.scenario))

    @app.post('/api/control/pause')
    def pause():
        return mutate(lambda active: active.pause())

    @app.post('/api/control/resume')
    def resume():
        return mutate(lambda active: active.resume())

    def impairment(action):
        if mode == 'live':
            with lock:
                output = run_command(command_runner, ['sudo', '-n', 'scripts/topology.sh', action])
                return {'ok': True, 'output': output}
        return mutate(lambda active: active.degrade() if action == 'impair-a' else active.recover())

    @app.post('/api/control/degrade')
    def degrade_control():
        return impairment('impair-a')

    @app.post('/api/control/recover')
    def recover_control():
        return impairment('recover-a')

    @app.post('/api/route/force')
    def force_route(request: ForceRouteRequest):
        return {'ok': True, **mutate(lambda active: active.force_route(request.path))}

    @app.post('/api/route/custom')
    def custom_route(request: CustomRouteRequest):
        require_live()
        destination = build_or_reject(lambda: validate_cidr(request.destination_cidr))
        if destination == SERVICE_IP:
            return force_route(ForceRouteRequest(path=request.path))
        commands = [privileged_command(cmd) for cmd in build_or_reject(
            lambda: replace_route_commands(destination, request.path))]
        with lock:
            outputs = [run_command(command_runner, cmd) for cmd in commands]
        return {'ok': True, 'commands': commands, 'outputs': outputs}

    @app.delete('/api/route/custom')
    def delete_custom_route(request: DeleteRouteRequest = Body(...)):
        require_live()
        command = privileged_command(build_or_reject(lambda: delete_route_command(request.destination_cidr)))
        with lock:
            output = run_command(command_runner, command)
        return {'ok': True, 'output': output}

    @app.post('/api/topology/impair-a')
    def impair_a():
        require_live()
        return impairment('impair-a')

    @app.post('/api/topology/recover-a')
    def recover_a():
        require_live()
        return impairment('recover-a')

    @app.post('/api/iperf/start')
    def start_iperf():
        require_live()
        output = run_command(command_runner, privileged_command(build_iperf_server_command('server')))
        return {'ok': True, 'output': output}

    @app.post('/api/iperf/stop')
    def stop_iperf():
        require_live()
        output = run_command(command_runner, privileged_command(build_iperf_stop_command('server')))
        return {'ok': True, 'output': output}

    @app.post('/api/iperf/probe')
    def probe_iperf(request: IperfProbeRequest):
        require_live()
        command = privileged_command(build_or_reject(lambda: build_iperf_client_command('client', SERVICE_HOST, request.seconds)))
        output = str(run_command(command_runner, command))
        try:
            result = parse_iperf_summary(output)
        except ValueError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {'ok': True, 'throughput_mbps': result.throughput_mbps, 'retransmits': result.retransmits}

    return app


_mode = os.environ.get('ROUTING_MODE', 'simulation')
app = create_app(mode=_mode,
                 model_path=Path(os.environ.get('MODEL_PATH', str(DEFAULT_MODEL_PATH if _mode == 'simulation' else PROJECT_ROOT / 'models/measured_model.joblib'))),
                 telemetry_path=Path(os.environ.get('TELEMETRY_PATH', str(DEFAULT_TELEMETRY_PATH))),
                 traffic_type=os.environ.get('TRAFFIC_TYPE', 'interactive'))
