"""Single source of truth for the national backbone lab topology."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from pathlib import Path

LAB_NAME = "national-net"
IMAGE = "national-net-node:10.7.1"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TOPOLOGY_PATH = PROJECT_ROOT / "national-net.clab.yml"
CONFIG_DIR = PROJECT_ROOT / "configs" / "frr"
DIAGRAMS_DIR = PROJECT_ROOT / "diagrams"
RESULTS_DIR = PROJECT_ROOT / "results"
FAULT_STATE_PATH = RESULTS_DIR / "fault_state.json"


@dataclass(frozen=True)
class Node:
    name: str
    kind: str
    role: str
    group: str
    description: str
    asn: int | None = None
    loopback: str | None = None
    router_id: str | None = None
    prefix: str | None = None
    host: str | None = None
    gateway: str | None = None


@dataclass(frozen=True)
class Endpoint:
    node: str
    interface: str
    ip: str


@dataclass(frozen=True)
class Link:
    name: str
    kind: str
    a: Endpoint
    b: Endpoint


@dataclass(frozen=True)
class BgpSession:
    node: str
    neighbor_ip: str
    peer: str
    remote_as: int
    session_type: str


@dataclass(frozen=True)
class OspfAdjacency:
    node: str
    interface: str
    neighbor_ip: str
    peer: str


CORE_NODES = ("core1", "core2", "core3", "core4", "core5", "core6")
GATEWAY_NODES = ("gw1", "gw2")
REGIONAL_NODES = ("reg-north", "reg-south", "reg-east", "reg-west")
HOST_NODES = ("host-north", "host-south", "host-east", "host-west")
FRR_NODES = CORE_NODES + GATEWAY_NODES + REGIONAL_NODES

NODES: dict[str, Node] = {
    "core1": Node(
        "core1", "frr", "core", "core", "North core PoP",
        asn=65000, loopback="10.255.0.1/32", router_id="10.255.0.1",
    ),
    "core2": Node(
        "core2", "frr", "core", "core", "South core PoP",
        asn=65000, loopback="10.255.0.2/32", router_id="10.255.0.2",
    ),
    "core3": Node(
        "core3", "frr", "core", "core", "East core PoP",
        asn=65000, loopback="10.255.0.3/32", router_id="10.255.0.3",
    ),
    "core4": Node(
        "core4", "frr", "core", "core", "West core PoP",
        asn=65000, loopback="10.255.0.4/32", router_id="10.255.0.4",
    ),
    "core5": Node(
        "core5", "frr", "core", "core", "Central core hub",
        asn=65000, loopback="10.255.0.5/32", router_id="10.255.0.5",
    ),
    "core6": Node(
        "core6", "frr", "core", "core", "Southeast core PoP",
        asn=65000, loopback="10.255.0.6/32", router_id="10.255.0.6",
    ),
    "gw1": Node(
        "gw1", "frr", "gateway", "gateway", "Primary international gateway",
        asn=65101, loopback="203.0.113.1/24", router_id="203.0.113.1",
        prefix="203.0.113.0/24",
    ),
    "gw2": Node(
        "gw2", "frr", "gateway", "gateway", "Backup international gateway",
        asn=65102, loopback="198.51.100.1/24", router_id="198.51.100.1",
        prefix="198.51.100.0/24",
    ),
    "reg-north": Node(
        "reg-north", "frr", "regional", "regional", "Northern regional network",
        asn=65001, loopback="10.255.1.1/32", router_id="10.255.1.1",
        prefix="10.10.1.0/24", host="host-north", gateway="10.10.1.1",
    ),
    "reg-south": Node(
        "reg-south", "frr", "regional", "regional", "Southern regional network",
        asn=65002, loopback="10.255.1.2/32", router_id="10.255.1.2",
        prefix="10.10.2.0/24", host="host-south", gateway="10.10.2.1",
    ),
    "reg-east": Node(
        "reg-east", "frr", "regional", "regional", "Eastern regional network",
        asn=65003, loopback="10.255.1.3/32", router_id="10.255.1.3",
        prefix="10.10.3.0/24", host="host-east", gateway="10.10.3.1",
    ),
    "reg-west": Node(
        "reg-west", "frr", "regional", "regional", "Western regional network",
        asn=65004, loopback="10.255.1.4/32", router_id="10.255.1.4",
        prefix="10.10.4.0/24", host="host-west", gateway="10.10.4.1",
    ),
    "host-north": Node(
        "host-north", "linux", "host", "host", "Northern regional host",
        prefix="10.10.1.100/24", gateway="10.10.1.1",
    ),
    "host-south": Node(
        "host-south", "linux", "host", "host", "Southern regional host",
        prefix="10.10.2.100/24", gateway="10.10.2.1",
    ),
    "host-east": Node(
        "host-east", "linux", "host", "host", "Eastern regional host",
        prefix="10.10.3.100/24", gateway="10.10.3.1",
    ),
    "host-west": Node(
        "host-west", "linux", "host", "host", "Western regional host",
        prefix="10.10.4.100/24", gateway="10.10.4.1",
    ),
}

LINKS: tuple[Link, ...] = (
    # Core ring plus spokes to the central hub (OSPF area 0)
    Link("core1-core4", "core", Endpoint("core1", "eth1", "10.0.1.1/30"), Endpoint("core4", "eth1", "10.0.1.2/30")),
    Link("core1-core3", "core", Endpoint("core1", "eth2", "10.0.1.5/30"), Endpoint("core3", "eth1", "10.0.1.6/30")),
    Link("core1-core5", "core", Endpoint("core1", "eth3", "10.0.1.9/30"), Endpoint("core5", "eth1", "10.0.1.10/30")),
    Link("core2-core4", "core", Endpoint("core2", "eth1", "10.0.1.13/30"), Endpoint("core4", "eth2", "10.0.1.14/30")),
    Link("core2-core6", "core", Endpoint("core2", "eth2", "10.0.1.17/30"), Endpoint("core6", "eth1", "10.0.1.18/30")),
    Link("core2-core5", "core", Endpoint("core2", "eth3", "10.0.1.21/30"), Endpoint("core5", "eth2", "10.0.1.22/30")),
    Link("core3-core6", "core", Endpoint("core3", "eth2", "10.0.1.25/30"), Endpoint("core6", "eth2", "10.0.1.26/30")),
    Link("core3-core5", "core", Endpoint("core3", "eth3", "10.0.1.29/30"), Endpoint("core5", "eth3", "10.0.1.30/30")),
    Link("core4-core5", "core", Endpoint("core4", "eth3", "10.0.1.33/30"), Endpoint("core5", "eth4", "10.0.1.34/30")),
    Link("core5-core6", "core", Endpoint("core5", "eth5", "10.0.1.37/30"), Endpoint("core6", "eth3", "10.0.1.38/30")),
    # International gateway eBGP uplinks
    Link("core1-gw1", "gateway", Endpoint("core1", "eth4", "10.0.2.1/30"), Endpoint("gw1", "eth1", "10.0.2.2/30")),
    Link("core3-gw1", "gateway", Endpoint("core3", "eth4", "10.0.2.5/30"), Endpoint("gw1", "eth2", "10.0.2.6/30")),
    Link("core2-gw2", "gateway", Endpoint("core2", "eth4", "10.0.2.9/30"), Endpoint("gw2", "eth1", "10.0.2.10/30")),
    Link("core6-gw2", "gateway", Endpoint("core6", "eth4", "10.0.2.13/30"), Endpoint("gw2", "eth2", "10.0.2.14/30")),
    # Dual-homed regional eBGP attachments
    Link("core1-reg-north", "regional", Endpoint("core1", "eth5", "10.0.3.1/30"), Endpoint("reg-north", "eth1", "10.0.3.2/30")),
    Link("core4-reg-north", "regional", Endpoint("core4", "eth4", "10.0.3.5/30"), Endpoint("reg-north", "eth2", "10.0.3.6/30")),
    Link("core2-reg-south", "regional", Endpoint("core2", "eth5", "10.0.3.9/30"), Endpoint("reg-south", "eth1", "10.0.3.10/30")),
    Link("core6-reg-south", "regional", Endpoint("core6", "eth5", "10.0.3.13/30"), Endpoint("reg-south", "eth2", "10.0.3.14/30")),
    Link("core3-reg-east", "regional", Endpoint("core3", "eth5", "10.0.3.17/30"), Endpoint("reg-east", "eth1", "10.0.3.18/30")),
    Link("core1-reg-east", "regional", Endpoint("core1", "eth6", "10.0.3.21/30"), Endpoint("reg-east", "eth2", "10.0.3.22/30")),
    Link("core4-reg-west", "regional", Endpoint("core4", "eth5", "10.0.3.25/30"), Endpoint("reg-west", "eth1", "10.0.3.26/30")),
    Link("core5-reg-west", "regional", Endpoint("core5", "eth6", "10.0.3.29/30"), Endpoint("reg-west", "eth2", "10.0.3.30/30")),
    # Regional LAN segments
    Link("reg-north-host-north", "lan", Endpoint("reg-north", "eth3", "10.10.1.1/24"), Endpoint("host-north", "eth1", "10.10.1.100/24")),
    Link("reg-south-host-south", "lan", Endpoint("reg-south", "eth3", "10.10.2.1/24"), Endpoint("host-south", "eth1", "10.10.2.100/24")),
    Link("reg-east-host-east", "lan", Endpoint("reg-east", "eth3", "10.10.3.1/24"), Endpoint("host-east", "eth1", "10.10.3.100/24")),
    Link("reg-west-host-west", "lan", Endpoint("reg-west", "eth3", "10.10.4.1/24"), Endpoint("host-west", "eth1", "10.10.4.100/24")),
)

LINK_BY_NAME: dict[str, Link] = {link.name: link for link in LINKS}
ROLE_ASNS = {NODES[name].asn for name in FRR_NODES if NODES[name].asn is not None}
REGION_PREFIXES = tuple(NODES[name].prefix for name in REGIONAL_NODES)
GATEWAY_PREFIXES = tuple(NODES[name].prefix for name in GATEWAY_NODES)
CORE_LOOPBACKS = tuple(NODES[name].loopback for name in CORE_NODES)
PRIMARY_GATEWAY_ASN = NODES["gw1"].asn
BACKUP_GATEWAY_ASN = NODES["gw2"].asn


def ip_only(cidr: str) -> str:
    return str(ipaddress.ip_interface(cidr).ip)


def network_only(cidr: str) -> str:
    return str(ipaddress.ip_interface(cidr).network)


def container_name(node: str) -> str:
    return f"clab-{LAB_NAME}-{node}"


def links_for(node: str) -> list[Link]:
    return [link for link in LINKS if node in (link.a.node, link.b.node)]


def link_for_interface(node: str, interface: str) -> Link | None:
    for link in LINKS:
        if (link.a.node, link.a.interface) == (node, interface):
            return link
        if (link.b.node, link.b.interface) == (node, interface):
            return link
    return None


def endpoint_for_interface(node: str, interface: str) -> Endpoint | None:
    link = link_for_interface(node, interface)
    if link is None:
        return None
    if (link.a.node, link.a.interface) == (node, interface):
        return link.a
    return link.b


def peer_endpoint(node: str, interface: str) -> tuple[Endpoint, Link] | None:
    link = link_for_interface(node, interface)
    if link is None:
        return None
    if (link.a.node, link.a.interface) == (node, interface):
        return link.b, link
    return link.a, link


def interfaces_for(node: str) -> list[Endpoint]:
    result = []
    for link in LINKS:
        if link.a.node == node:
            result.append(link.a)
        if link.b.node == node:
            result.append(link.b)
    return sorted(result, key=lambda endpoint: int(endpoint.interface.removeprefix("eth")) if endpoint.interface.startswith("eth") else 999)


def all_interfaces() -> list[Endpoint]:
    result = []
    for node in (*FRR_NODES, *HOST_NODES):
        result.extend(interfaces_for(node))
    return result


def bgp_sessions() -> list[BgpSession]:
    """Return every expected BGP neighbor relationship (both directions)."""
    sessions: list[BgpSession] = []
    for local in CORE_NODES:
        for remote in CORE_NODES:
            if local == remote:
                continue
            sessions.append(
                BgpSession(
                    node=local,
                    neighbor_ip=ip_only(NODES[remote].loopback),
                    peer=remote,
                    remote_as=NODES[remote].asn,
                    session_type="ibgp",
                )
            )
    for link in LINKS:
        if link.kind not in {"gateway", "regional"}:
            continue
        a_node = NODES[link.a.node]
        b_node = NODES[link.b.node]
        sessions.append(
            BgpSession(link.a.node, ip_only(link.b.ip), link.b.node, b_node.asn, "ebgp")
        )
        sessions.append(
            BgpSession(link.b.node, ip_only(link.a.ip), link.a.node, a_node.asn, "ebgp")
        )
    return sessions


def bgp_sessions_for(node: str) -> list[BgpSession]:
    return [session for session in bgp_sessions() if session.node == node]


def ospf_adjacencies() -> list[OspfAdjacency]:
    adjacencies: list[OspfAdjacency] = []
    for link in LINKS:
        if link.kind != "core":
            continue
        adjacencies.append(
            OspfAdjacency(link.a.node, link.a.interface, ip_only(link.b.ip), link.b.node)
        )
        adjacencies.append(
            OspfAdjacency(link.b.node, link.b.interface, ip_only(link.a.ip), link.a.node)
        )
    return adjacencies


def ospf_adjacencies_for(node: str) -> list[OspfAdjacency]:
    return [adj for adj in ospf_adjacencies() if adj.node == node]


def host_to_host_tests() -> list[tuple[str, str, str]]:
    """(source host, destination host, destination IP) for every ordered pair."""
    return [
        (source, destination, ip_only(NODES[destination].prefix))
        for source in HOST_NODES
        for destination in HOST_NODES
        if source != destination
    ]


def host_to_gateway_tests() -> list[tuple[str, str, str]]:
    """(source host, gateway node, gateway loopback IP) for every pair."""
    return [
        (host, gateway, ip_only(NODES[gateway].loopback))
        for host in HOST_NODES
        for gateway in GATEWAY_NODES
    ]


def regional_lan_ip(region_node: str) -> str:
    node = NODES[region_node]
    if not node.prefix:
        raise ValueError(f"{region_node} has no LAN prefix")
    return str(next(ipaddress.ip_network(node.prefix, strict=False).hosts()))


def link_subnet(link: Link) -> str:
    return network_only(link.a.ip)


def find_host_for_ip(ip: str) -> str | None:
    for host in HOST_NODES:
        if ip_only(NODES[host].prefix) == ip:
            return host
    return None
