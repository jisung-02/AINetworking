from routing_optimizer.config import PATH_A, PATH_B, SERVICE_IP, TOPOLOGY


def test_fixed_service_and_path_routes():
    assert SERVICE_IP == "10.0.99.2/32"
    assert PATH_A.name == "path_a"
    assert PATH_A.router_iface == "r-a"
    assert PATH_A.next_hop == "10.0.10.2"
    assert PATH_B.name == "path_b"
    assert PATH_B.router_iface == "r-b"
    assert PATH_B.next_hop == "10.0.20.2"


def test_topology_namespace_names_are_stable():
    assert TOPOLOGY.namespaces == ["client", "router", "mid_a", "mid_b", "server"]
