from __future__ import annotations

import ipaddress
import re
from collections import Counter, deque

import lab_model
import pytest
import yaml
from fault_scenarios import SCENARIOS


def test_inventory_counts():
    assert len(lab_model.CORE_NODES) == 6
    assert len(lab_model.GATEWAY_NODES) == 2
    assert len(lab_model.REGIONAL_NODES) == 4
    assert len(lab_model.HOST_NODES) == 4
    assert len(lab_model.NODES) == 16
    kinds = Counter(link.kind for link in lab_model.LINKS)
    assert kinds == {"core": 10, "gateway": 4, "regional": 8, "lan": 4}
    assert len(lab_model.LINKS) == 26


def test_topology_yaml_matches_model():
    data = yaml.safe_load(lab_model.TOPOLOGY_PATH.read_text())
    assert data["name"] == lab_model.LAB_NAME
    topology = data["topology"]
    topo_nodes = topology["nodes"]
    assert set(topo_nodes) == set(lab_model.NODES)
    for name, spec in topo_nodes.items():
        model = lab_model.NODES[name]
        assert spec["kind"] == model.kind
        if model.kind == "frr":
            assert spec["startup-config"] == f"configs/frr/{name}.conf"
        else:
            assert "exec" in spec
    assert topology["kinds"]["frr"]["image"] == lab_model.IMAGE
    assert set(topology["kinds"]["frr"]["daemons"]) == {"bgpd", "ospfd"}

    yaml_endpoints = set()
    for link in topology["links"]:
        a, b = link["endpoints"]
        a_node, a_iface = a.split(":")
        b_node, b_iface = b.split(":")
        yaml_endpoints.add((a_node, a_iface, b_node, b_iface))
        yaml_endpoints.add((b_node, b_iface, a_node, a_iface))

    model_endpoints = set()
    for link in lab_model.LINKS:
        model_endpoints.add((link.a.node, link.a.interface, link.b.node, link.b.interface))
        model_endpoints.add((link.b.node, link.b.interface, link.a.node, link.a.interface))
    assert yaml_endpoints == model_endpoints
    assert len({(link.a.node, link.a.interface) for link in lab_model.LINKS} | {(link.b.node, link.b.interface) for link in lab_model.LINKS}) == 52


def test_ip_addresses_are_unique_and_in_subnets():
    addresses = []
    for link in lab_model.LINKS:
        network = ipaddress.ip_network(lab_model.link_subnet(link), strict=True)
        for endpoint in (link.a, link.b):
            interface = ipaddress.ip_interface(endpoint.ip)
            assert interface.ip in network, f"{endpoint} is outside {network}"
            addresses.append(endpoint.ip)
    for name in lab_model.FRR_NODES:
        addresses.append(lab_model.NODES[name].loopback)
    assert len(addresses) == len(set(addresses)) == 64


def test_core_graph_is_connected_and_uses_ospf_links():
    adjacency: dict[str, set[str]] = {name: set() for name in lab_model.CORE_NODES}
    for link in lab_model.LINKS:
        if link.kind != "core":
            continue
        assert link.a.node in adjacency and link.b.node in adjacency
        adjacency[link.a.node].add(link.b.node)
        adjacency[link.b.node].add(link.a.node)
        assert ipaddress.ip_interface(link.a.ip).ip in ipaddress.ip_network("10.0.1.0/24")
    visited = set()
    queue = deque([lab_model.CORE_NODES[0]])
    while queue:
        node = queue.popleft()
        if node in visited:
            continue
        visited.add(node)
        queue.extend(adjacency[node] - visited)
    assert visited == set(lab_model.CORE_NODES)
    assert all(len(neighbors) == 3 for name, neighbors in adjacency.items() if name != "core5")
    assert len(adjacency["core5"]) == 5


def test_bgp_session_inventory():
    sessions = lab_model.bgp_sessions()
    counts = Counter(session.session_type for session in sessions)
    assert counts == {"ibgp": 30, "ebgp": 24}
    for session in sessions:
        assert session.remote_as == lab_model.NODES[session.peer].asn
    for node in lab_model.CORE_NODES:
        node_sessions = lab_model.bgp_sessions_for(node)
        assert sum(1 for session in node_sessions if session.session_type == "ibgp") == 5
    for gateway in lab_model.GATEWAY_NODES:
        assert len(lab_model.bgp_sessions_for(gateway)) == 2
    for region in lab_model.REGIONAL_NODES:
        assert len(lab_model.bgp_sessions_for(region)) == 2
    assert {lab_model.NODES[name].asn for name in lab_model.CORE_NODES} == {65000}
    assert {lab_model.NODES[name].asn for name in lab_model.GATEWAY_NODES} == {65101, 65102}
    assert {lab_model.NODES[name].asn for name in lab_model.REGIONAL_NODES} == {65001, 65002, 65003, 65004}


def test_ospf_inventory_only_on_core_links():
    adjacencies = lab_model.ospf_adjacencies()
    assert len(adjacencies) == 20
    assert {adj.node for adj in adjacencies} == set(lab_model.CORE_NODES)
    assert all(adj.neighbor_ip.startswith("10.0.1.") for adj in adjacencies)


def _interface_block(config: str, interface: str) -> str:
    match = re.search(
        rf"^interface {re.escape(interface)}\n(.*?)(?=^!\n|\ninterface |\nrouter |\Z)",
        config,
        re.MULTILINE | re.DOTALL,
    )
    assert match, f"missing interface block for {interface}"
    return match.group(1)


@pytest.mark.parametrize("node_name", lab_model.FRR_NODES)
def test_frr_config_matches_model(node_name: str):
    node = lab_model.NODES[node_name]
    path = lab_model.CONFIG_DIR / f"{node_name}.conf"
    assert path.exists(), f"missing config for {node_name}"
    config = path.read_text()
    lines = {line.strip() for line in config.splitlines()}

    assert f"hostname {node_name}" in lines
    assert f"router bgp {node.asn}" in lines
    assert f"bgp router-id {node.router_id}" in lines
    assert "interface lo" in lines
    assert f"ip address {node.loopback}" in lines

    configured_addresses = {
        match.group(1).strip()
        for line in config.splitlines()
        if (match := re.match(r"\s*ip address\s+(\S+)", line))
    }
    expected_addresses = {node.loopback, *(endpoint.ip for endpoint in lab_model.interfaces_for(node_name))}
    assert configured_addresses == expected_addresses

    for endpoint in lab_model.interfaces_for(node_name):
        assert f"interface {endpoint.interface}" in lines
        assert f"ip address {endpoint.ip}" in _interface_block(config, endpoint.interface)

    expected_neighbors = {session.neighbor_ip for session in lab_model.bgp_sessions_for(node_name)}
    configured_neighbors = set(re.findall(r"^\s*neighbor (\d+\.\d+\.\d+\.\d+) (?:remote-as|peer-group)", config, re.MULTILINE))
    assert configured_neighbors == expected_neighbors

    for session in lab_model.bgp_sessions_for(node_name):
        if session.session_type == "ibgp":
            assert f"neighbor {session.neighbor_ip} peer-group CORE" in lines
            assert "neighbor CORE remote-as 65000" in lines
        else:
            assert f"neighbor {session.neighbor_ip} remote-as {session.remote_as}" in lines
        assert f"neighbor {session.neighbor_ip} activate" in lines

    if node.role == "core":
        assert "router ospf" in lines
        assert f"ospf router-id {node.router_id}" in lines
        assert "ip ospf area 0" in _interface_block(config, "lo")
        for adjacency in lab_model.ospf_adjacencies_for(node_name):
            block = _interface_block(config, adjacency.interface)
            assert "ip ospf area 0" in block
            assert "ip ospf network point-to-point" in block
        for session in lab_model.bgp_sessions_for(node_name):
            if session.session_type == "ebgp" and lab_model.NODES[session.peer].role == "regional":
                assert f"neighbor {session.neighbor_ip} default-originate" in lines
    else:
        assert "router ospf" not in lines


def test_gateway_and_regional_policy_configuration():
    for gateway in lab_model.GATEWAY_NODES:
        node = lab_model.NODES[gateway]
        config = (lab_model.CONFIG_DIR / f"{gateway}.conf").read_text()
        assert f"network {node.prefix}" in config
        assert "ip prefix-list PL-NATIONAL seq 10 permit 10.0.0.0/8 le 32" in config
        assert config.count("default-originate") == 2
        assert "route-map RM-CORE-IN in" in config

    for region in lab_model.REGIONAL_NODES:
        node = lab_model.NODES[region]
        config = (lab_model.CONFIG_DIR / f"{region}.conf").read_text()
        assert f"network {node.prefix}" in config
        assert f"ip prefix-list PL-LOCAL seq 10 permit {node.prefix}" in config
        assert config.count("route-map RM-CORE-OUT out") == 2
        assert config.count("route-map RM-CORE-IN in") == 2
        assert "ip prefix-list PL-CORE-IN seq 10 permit 0.0.0.0/0" in config
        assert "ip prefix-list PL-CORE-IN seq 20 permit 10.0.0.0/8 le 32" in config

    core1 = (lab_model.CONFIG_DIR / "core1.conf").read_text()
    assert "set local-preference 200" in core1
    core2 = (lab_model.CONFIG_DIR / "core2.conf").read_text()
    assert "set local-preference 100" in core2


@pytest.mark.parametrize("scenario_name", sorted(SCENARIOS))
def test_scenario_definition_is_consistent(scenario_name: str):
    scenario = SCENARIOS[scenario_name]
    assert scenario.operations
    assert scenario.recovery_wait >= 10
    import connectivity_test

    profile = connectivity_test.build_profile(scenario.profile)
    assert profile.name == scenario.profile
    for operation in scenario.operations:
        assert operation.node in lab_model.NODES
