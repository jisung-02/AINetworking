from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
import asyncio
import subprocess

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictInt

from routing_optimizer.config import PATHS, SERVICE_HOST, SERVICE_IP
from routing_optimizer.experiment import STRATEGIES
from routing_optimizer.live_control import LiveController
from routing_optimizer.live_metrics import build_metrics_snapshot, load_strategy_results
from routing_optimizer.model import load_model
from routing_optimizer.measure import (
    build_iperf_client_command,
    build_iperf_server_command,
    build_iperf_stop_command,
    parse_iperf_summary,
)
from routing_optimizer.routes import delete_route_command, replace_route_command, replace_route_commands
from routing_optimizer.routes import privileged_command, route_get_command
from routing_optimizer.scenarios import build_scenarios


CommandRunner = Callable[[list[str]], object]
PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = PROJECT_ROOT / "web" / "static"
DEFAULT_RESULTS_PATH = PROJECT_ROOT / "data" / "experiments" / "strategy_comparison.csv"
DEFAULT_TELEMETRY_PATH = PROJECT_ROOT / "logs" / "ebpf_metrics.jsonl"
DEFAULT_MODEL_PATH = PROJECT_ROOT / "models" / "routing_model.joblib"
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
    completed = subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return completed.stdout


def build_or_reject(command_builder: Callable[[], list[str]]) -> list[str]:
    try:
        return command_builder()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def run_command(command_runner: CommandRunner, command: list[str]) -> object:
    try:
        return command_runner(command)
    except subprocess.CalledProcessError as exc:
        detail = exc.output or str(exc)
        raise HTTPException(status_code=502, detail=detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def create_app(
    command_runner: CommandRunner = default_command_runner,
    results_path: Path = DEFAULT_RESULTS_PATH,
    telemetry_path: Path = DEFAULT_TELEMETRY_PATH,
    model_path: Path | None = None,
) -> FastAPI:
    # Live ML control loop. Loads a *pre-trained* model (model.train_model); it
    # never trains here. Disabled (controller is None) when no model file is
    # given or present, so tests and model-less runs are unaffected.
    controller = LiveController(load_model(model_path)) if model_path and model_path.exists() else None

    def apply_live_route(route: str) -> None:
        with suppress(Exception):
            for command in replace_route_commands(SERVICE_IP, route):
                command_runner(privileged_command(command))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = None
        if controller is not None:

            async def run_loop() -> None:
                while True:
                    await asyncio.sleep(CONTROL_INTERVAL_SECONDS)
                    previous = controller.current_route
                    controller.tick()
                    if controller.current_route != previous:
                        apply_live_route(controller.current_route)

            task = asyncio.create_task(run_loop())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="eBPF AI Routing Optimizer", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "dashboard.html")

    @app.get("/api/status")
    def status():
        return {
            "service_ip": SERVICE_IP,
            "paths": {
                name: {
                    "router_iface": path.router_iface,
                    "next_hop": path.next_hop,
                    "baseline_delay_ms": path.baseline_delay_ms,
                }
                for name, path in PATHS.items()
            },
            "strategies": STRATEGIES,
            "scenarios": [scenario.name for scenario in build_scenarios()],
        }

    @app.get("/api/metrics")
    def metrics():
        try:
            route_output = str(run_command(command_runner, privileged_command(route_get_command(SERVICE_HOST))))
        except Exception as exc:
            route_output = f"unknown: {exc}"
        return build_metrics_snapshot(route_output, telemetry_path=telemetry_path)

    @app.get("/api/results")
    def results():
        return {"rows": load_strategy_results(results_path)}

    def require_controller() -> LiveController:
        if controller is None:
            raise HTTPException(status_code=503, detail="live ML control is disabled (no pre-trained model loaded)")
        return controller

    @app.get("/api/control")
    def control():
        if controller is None:
            return {"enabled": False}
        return controller.state()

    @app.post("/api/control/strategy")
    def set_control_strategy(request: StrategyRequest):
        active = require_controller()
        try:
            active.set_strategy(request.strategy)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return active.state()

    @app.post("/api/control/scenario")
    def set_control_scenario(request: ScenarioRequest):
        active = require_controller()
        try:
            active.set_scenario(request.scenario)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return active.state()

    @app.post("/api/control/degrade")
    def degrade_control():
        active = require_controller()
        active.degrade(1)
        return active.state()

    @app.post("/api/control/recover")
    def recover_control():
        active = require_controller()
        active.recover(1)
        return active.state()

    @app.post("/api/route/force")
    def force_route(request: ForceRouteRequest):
        commands = [
            privileged_command(command)
            for command in build_or_reject(lambda: replace_route_commands(SERVICE_IP, request.path))
        ]
        outputs = [run_command(command_runner, command) for command in commands]
        return {"ok": True, "command": commands[0], "commands": commands, "output": outputs[0], "outputs": outputs}

    @app.post("/api/route/custom")
    def custom_route(request: CustomRouteRequest):
        commands = [
            privileged_command(command)
            for command in build_or_reject(lambda: replace_route_commands(request.destination_cidr, request.path))
        ]
        outputs = [run_command(command_runner, command) for command in commands]
        return {"ok": True, "command": commands[0], "commands": commands, "output": outputs[0], "outputs": outputs}

    @app.delete("/api/route/custom")
    def delete_custom_route(request: DeleteRouteRequest = Body(...)):
        command = privileged_command(build_or_reject(lambda: delete_route_command(request.destination_cidr)))
        output = run_command(command_runner, command)
        return {"ok": True, "command": command, "output": output}

    @app.post("/api/topology/impair-a")
    def impair_a():
        command = ["sudo", "-n", "scripts/topology.sh", "impair-a"]
        output = run_command(command_runner, command)
        return {"ok": True, "command": command, "output": output}

    @app.post("/api/topology/recover-a")
    def recover_a():
        command = ["sudo", "-n", "scripts/topology.sh", "recover-a"]
        output = run_command(command_runner, command)
        return {"ok": True, "command": command, "output": output}

    @app.post("/api/iperf/start")
    def start_iperf():
        command = privileged_command(build_iperf_server_command("server"))
        output = run_command(command_runner, command)
        return {"ok": True, "command": command, "output": output}

    @app.post("/api/iperf/stop")
    def stop_iperf():
        command = privileged_command(build_iperf_stop_command("server"))
        output = run_command(command_runner, command)
        return {"ok": True, "command": command, "output": output}

    @app.post("/api/iperf/probe")
    def probe_iperf(request: IperfProbeRequest):
        command = privileged_command(
            build_or_reject(lambda: build_iperf_client_command("client", SERVICE_HOST, request.seconds))
        )
        output = str(run_command(command_runner, command))
        try:
            result = parse_iperf_summary(output)
        except ValueError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {
            "ok": True,
            "command": command,
            "throughput_mbps": result.throughput_mbps,
            "retransmits": result.retransmits,
        }

    return app


app = create_app(model_path=DEFAULT_MODEL_PATH)
