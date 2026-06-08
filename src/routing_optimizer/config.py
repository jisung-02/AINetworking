from dataclasses import dataclass


SERVICE_IP = "10.0.99.2/32"
SERVICE_HOST = "10.0.99.2"


@dataclass(frozen=True)
class PathConfig:
    name: str
    router_iface: str
    next_hop: str
    server_iface: str
    server_next_hop: str
    probe_target: str
    baseline_delay_ms: int


@dataclass(frozen=True)
class TopologyConfig:
    namespaces: list[str]
    client_ns: str = "client"
    router_ns: str = "router"
    server_ns: str = "server"


PATH_A = PathConfig(
    name="path_a",
    router_iface="r-a",
    next_hop="10.0.10.2",
    server_iface="s-a",
    server_next_hop="10.0.11.1",
    probe_target="10.0.11.2",
    baseline_delay_ms=10,
)

PATH_B = PathConfig(
    name="path_b",
    router_iface="r-b",
    next_hop="10.0.20.2",
    server_iface="s-b",
    server_next_hop="10.0.21.1",
    probe_target="10.0.21.2",
    baseline_delay_ms=25,
)

PATHS = {"path_a": PATH_A, "path_b": PATH_B}
TOPOLOGY = TopologyConfig(namespaces=["client", "router", "mid_a", "mid_b", "server"])
