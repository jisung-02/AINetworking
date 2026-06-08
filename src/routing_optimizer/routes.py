from ipaddress import ip_network
import subprocess

from routing_optimizer.config import PATHS, SERVICE_IP


CLIENT_CIDR = "10.0.1.0/24"


def validate_cidr(destination_cidr: str) -> str:
    try:
        destination = ip_network(destination_cidr, strict=False)
    except ValueError as exc:
        raise ValueError(f"Invalid CIDR: {destination_cidr}") from exc
    if destination.version != 4:
        raise ValueError(f"Invalid IPv4 CIDR: {destination_cidr}")
    return str(destination)


def path_config(path_name: str):
    try:
        return PATHS[path_name]
    except KeyError as exc:
        raise ValueError(f"Unknown path: {path_name}") from exc


def replace_route_command(destination_cidr: str, path_name: str) -> list[str]:
    destination = validate_cidr(destination_cidr)
    path = path_config(path_name)
    return [
        "ip",
        "netns",
        "exec",
        "router",
        "ip",
        "route",
        "replace",
        destination,
        "via",
        path.next_hop,
        "dev",
        path.router_iface,
    ]


def server_reply_route_command(path_name: str) -> list[str]:
    path = path_config(path_name)
    return [
        "ip",
        "netns",
        "exec",
        "server",
        "ip",
        "route",
        "replace",
        CLIENT_CIDR,
        "via",
        path.server_next_hop,
        "dev",
        path.server_iface,
    ]


def replace_route_commands(destination_cidr: str, path_name: str) -> list[list[str]]:
    destination = validate_cidr(destination_cidr)
    commands = [replace_route_command(destination, path_name)]
    if destination == SERVICE_IP:
        commands.append(server_reply_route_command(path_name))
    return commands


def delete_route_command(destination_cidr: str) -> list[str]:
    destination = validate_cidr(destination_cidr)
    if destination == SERVICE_IP:
        raise ValueError("Managed service route cannot be deleted; force it to path_a or path_b instead")
    return [
        "ip",
        "netns",
        "exec",
        "router",
        "sh",
        "-c",
        f"ip route delete {destination} 2>/dev/null || true",
    ]


def route_get_command(destination: str) -> list[str]:
    return ["ip", "netns", "exec", "router", "ip", "route", "get", destination]


def privileged_command(command: list[str]) -> list[str]:
    return ["sudo", "-n", *command]


def apply_replace_route(destination_cidr: str, path_name: str) -> None:
    for command in replace_route_commands(destination_cidr, path_name):
        subprocess.run(privileged_command(command), check=True)


def apply_delete_route(destination_cidr: str) -> None:
    subprocess.run(privileged_command(delete_route_command(destination_cidr)), check=True)
