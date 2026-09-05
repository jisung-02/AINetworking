import pytest

from routing_optimizer.routes import (
    apply_delete_route,
    apply_replace_route,
    delete_route_command,
    replace_route_command,
    replace_route_commands,
)


def test_replace_route_command_for_service_to_path_b():
    assert replace_route_command("10.0.99.2/32", "path_b") == [
        "ip",
        "netns",
        "exec",
        "router",
        "ip",
        "route",
        "replace",
        "10.0.99.2/32",
        "via",
        "10.0.20.2",
        "dev",
        "r-b",
    ]


def test_replace_route_commands_for_service_update_reply_path():
    commands = replace_route_commands("10.0.99.2/32", "path_b")

    assert commands[0] == replace_route_command("10.0.99.2/32", "path_b")
    assert commands[1] == [
        "ip",
        "netns",
        "exec",
        "server",
        "ip",
        "route",
        "replace",
        "10.0.1.0/24",
        "via",
        "10.0.21.1",
        "dev",
        "s-b",
    ]


def test_replace_route_command_for_custom_demo_prefix():
    command = replace_route_command("10.0.50.0/24", "path_b")

    assert "10.0.50.0/24" in command
    assert "10.0.20.2" in command
    assert "r-b" in command


def test_delete_route_command_for_custom_prefix():
    command = delete_route_command("10.0.50.0/24")

    assert command[:4] == ["ip", "netns", "exec", "router"]
    command_text = " ".join(command)
    assert "ip route delete 10.0.50.0/24" in command_text
    assert "|| true" in command_text


def test_delete_route_command_rejects_managed_service_route():
    with pytest.raises(ValueError, match="Managed service route"):
        delete_route_command("10.0.99.2/32")


def test_route_commands_reject_invalid_cidr_and_unknown_path():
    with pytest.raises(ValueError, match="Invalid CIDR"):
        replace_route_command("not-a-cidr", "path_a")
    with pytest.raises(ValueError, match="Unknown path"):
        replace_route_command("10.0.99.2/32", "path_c")


def test_route_commands_reject_ipv6_destinations():
    with pytest.raises(ValueError, match="Invalid IPv4 CIDR"):
        replace_route_command("2001:db8::/64", "path_a")

    with pytest.raises(ValueError, match="Invalid IPv4 CIDR"):
        delete_route_command("2001:db8::/64")


def test_apply_route_commands_run_with_noninteractive_sudo(monkeypatch):
    calls = []

    def fake_run(command, check):
        calls.append((command, check))

    monkeypatch.setattr("routing_optimizer.routes.subprocess.run", fake_run)

    apply_replace_route("10.0.99.2/32", "path_b")
    apply_delete_route("10.0.50.0/24")

    assert calls[0][0][:2] == ["sudo", "-n"]
    assert calls[0][0][-4:] == ["via", "10.0.20.2", "dev", "r-b"]
    assert calls[0][1] is True
    assert calls[1][0][:2] == ["sudo", "-n"]
    assert calls[1][0][-4:] == ["via", "10.0.21.1", "dev", "s-b"]
    assert calls[1][1] is True
    assert calls[2][0][:2] == ["sudo", "-n"]
    assert "ip route delete 10.0.50.0/24" in " ".join(calls[2][0])
    assert calls[2][1] is True


def test_verified_route_application_checks_both_directions_and_rolls_back():
    from routing_optimizer.routes import apply_service_route, read_service_route

    class Kernel:
        forward = 'path_a'
        reply = 'path_a'
        fail_reply = True

        def __call__(self, command):
            namespace = command[5]
            if 'replace' in command:
                selected = 'path_b' if command[-1] in ('r-b', 's-b') else 'path_a'
                if namespace == 'server' and selected == 'path_b' and self.fail_reply:
                    raise RuntimeError('reply failed')
                if namespace == 'router':
                    self.forward = selected
                else:
                    self.reply = selected
                return ''
            if namespace == 'router':
                return 'via 10.0.10.2 dev r-a' if self.forward == 'path_a' else 'via 10.0.20.2 dev r-b'
            return 'via 10.0.11.1 dev s-a' if self.reply == 'path_a' else 'via 10.0.21.1 dev s-b'

    kernel = Kernel()
    with pytest.raises(RuntimeError, match='reply failed'):
        apply_service_route('path_b', kernel)
    assert read_service_route(kernel) == 'path_a'
    kernel.fail_reply = False
    assert apply_service_route('path_b', kernel) == 'path_b'
    kernel.reply = 'path_a'
    assert read_service_route(kernel) == 'unknown'
