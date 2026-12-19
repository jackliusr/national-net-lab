#!/usr/bin/env python3
"""Automated control-plane and data-plane verification for the national backbone lab."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import lab_model
from lab_runtime import LabError, container_state, run_in_container


@dataclass(frozen=True)
class CheckResult:
    category: str
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    down_links: tuple[lab_model.Link, ...]
    blocked_nodes: tuple[str, ...]
    expected_default_asn: int
    failed_gateways: tuple[str, ...]
    allow_ping_loss: bool

    @property
    def down_endpoint_ips(self) -> set[str]:
        return {
            lab_model.ip_only(endpoint.ip)
            for link in self.down_links
            for endpoint in (link.a, link.b)
        }

    @property
    def blocked_node_set(self) -> set[str]:
        return set(self.blocked_nodes)

    @property
    def failed_gateway_ips(self) -> set[str]:
        return {
            lab_model.ip_only(lab_model.NODES[gateway].loopback)
            for gateway in self.failed_gateways
        }

    def expected_bgp_sessions(self) -> list[lab_model.BgpSession]:
        blocked = self.blocked_node_set
        down_ips = self.down_endpoint_ips
        return [
            session
            for session in lab_model.bgp_sessions()
            if session.node not in blocked
            and session.peer not in blocked
            and session.neighbor_ip not in down_ips
        ]

    def expected_ospf_adjacencies(self) -> list[lab_model.OspfAdjacency]:
        blocked = self.blocked_node_set
        down_ips = self.down_endpoint_ips
        return [
            adjacency
            for adjacency in lab_model.ospf_adjacencies()
            if adjacency.node not in blocked
            and adjacency.peer not in blocked
            and adjacency.neighbor_ip not in down_ips
        ]

    def reachable_nodes(self) -> list[str]:
        return [
            node
            for node in (*lab_model.FRR_NODES, *lab_model.HOST_NODES)
            if node not in self.blocked_node_set
        ]

    def active_gateways(self) -> list[str]:
        down = set(self.down_links)
        result = []
        for gateway in lab_model.GATEWAY_NODES:
            if gateway in self.blocked_node_set:
                continue
            gateway_links = lab_model.links_for(gateway)
            if any(link not in down for link in gateway_links):
                result.append(gateway)
        return result


PROFILE_DESCRIPTIONS = {
    "baseline": "All BGP/OSPF sessions up, gateway preference gw1, full ping mesh passing",
    "degraded": "Same as baseline, but pings may show packet loss (at least one reply required)",
    "link-failure": "core1-core4 link down; OSPF reroutes, all other sessions and pings must pass",
    "gw1-failover": "gw1 uplinks down; default shifts to gw2, gw1 loopback unreachable, all else passes",
    "gw2-failover": "gw2 uplinks down; default stays on gw1, gw2 loopback unreachable, all else passes",
    "core1-failure": "core1 paused; surviving nodes reconverge and all host/gateway pings pass",
}
PROFILE_DOWN_LINKS = {
    "baseline": (),
    "degraded": (),
    "link-failure": ("core1-core4",),
    "gw1-failover": ("core1-gw1", "core3-gw1"),
    "gw2-failover": ("core2-gw2", "core6-gw2"),
    "core1-failure": (),
}
PROFILE_BLOCKED_NODES = {
    "core1-failure": ("core1",),
}
PROFILE_FAILED_GATEWAYS = {
    "gw1-failover": ("gw1",),
    "gw2-failover": ("gw2",),
}
PROFILE_EXPECTED_ASN = {
    "baseline": lab_model.PRIMARY_GATEWAY_ASN,
    "degraded": lab_model.PRIMARY_GATEWAY_ASN,
    "link-failure": lab_model.PRIMARY_GATEWAY_ASN,
    "gw1-failover": lab_model.BACKUP_GATEWAY_ASN,
    "gw2-failover": lab_model.PRIMARY_GATEWAY_ASN,
    "core1-failure": lab_model.PRIMARY_GATEWAY_ASN,
}
PROFILE_ALLOW_PING_LOSS = {"degraded"}
PROFILES = tuple(PROFILE_DESCRIPTIONS)


def build_profile(name: str) -> Profile:
    if name not in PROFILE_DESCRIPTIONS:
        raise ValueError(f"unknown profile: {name}")
    return Profile(
        name=name,
        description=PROFILE_DESCRIPTIONS[name],
        down_links=tuple(lab_model.LINK_BY_NAME[link_name] for link_name in PROFILE_DOWN_LINKS[name]),
        blocked_nodes=PROFILE_BLOCKED_NODES.get(name, ()),
        expected_default_asn=PROFILE_EXPECTED_ASN[name],
        failed_gateways=PROFILE_FAILED_GATEWAYS.get(name, ()),
        allow_ping_loss=name in PROFILE_ALLOW_PING_LOSS,
    )


def parse_json_document(text: str) -> Any:
    """Parse FRR JSON output, tolerating any leading/trailing CLI noise."""
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        starts = [index for index in (stripped.find("{"), stripped.find("[")) if index >= 0]
        if not starts:
            raise LabError(f"no JSON document in output: {stripped[:200]!r}")
        start = min(starts)
        decoder = json.JSONDecoder()
        try:
            value, _ = decoder.raw_decode(stripped[start:])
            return value
        except json.JSONDecodeError as exc:
            raise LabError(f"invalid FRR JSON output: {stripped[:200]!r}") from exc


def vtysh_json(node: str, command: str, *, timeout: int = 10) -> Any:
    result = run_in_container(node, ["vtysh", "-c", command], timeout=timeout, check=False)
    if result.returncode != 0 and not result.stdout.strip():
        detail = (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
        raise LabError(f"{node} vtysh '{command}' failed: {detail}")
    return parse_json_document(result.stdout)


def check_container_states(profile: Profile) -> CheckResult:
    issues: list[str] = []
    for node in (*lab_model.FRR_NODES, *lab_model.HOST_NODES):
        status, paused = container_state(node)
        if node in profile.blocked_node_set:
            if not paused:
                issues.append(f"{node} should be paused (status={status}, paused={paused})")
            continue
        if status != "running" or paused:
            issues.append(f"{node} status={status} paused={paused}")
    if issues:
        return CheckResult("nodes", "Container states", False, "; ".join(issues))
    return CheckResult(
        "nodes",
        "Container states",
        True,
        f"{len(profile.reachable_nodes())} running, {len(profile.blocked_nodes)} paused as expected",
    )


def bgp_peer_states(node: str) -> dict[str, str]:
    summary = vtysh_json(node, "show ip bgp summary json")
    ipv4 = summary.get("ipv4Unicast", summary) if isinstance(summary, dict) else {}
    peers = ipv4.get("peers", {}) if isinstance(ipv4, dict) else {}
    states: dict[str, str] = {}
    if isinstance(peers, dict):
        for neighbor_ip, peer in peers.items():
            if isinstance(peer, dict):
                states[str(neighbor_ip)] = str(peer.get("state", "Unknown"))
    return states


def wait_for_bgp(profile: Profile, wait_seconds: float) -> list[CheckResult]:
    expected = profile.expected_bgp_sessions()
    by_node: dict[str, list[lab_model.BgpSession]] = {}
    for session in expected:
        by_node.setdefault(session.node, []).append(session)

    deadline = time.monotonic() + wait_seconds
    announced = False
    last_states: dict[str, dict[str, str]] = {}
    last_errors: dict[str, str] = {}
    while True:
        pending: dict[str, list[str]] = {}
        last_states.clear()
        last_errors.clear()
        for node, sessions in by_node.items():
            try:
                states = bgp_peer_states(node)
                last_states[node] = states
            except LabError as exc:
                last_errors[node] = str(exc)
                pending[node] = [session.neighbor_ip for session in sessions]
                continue
            missing = [
                session.neighbor_ip
                for session in sessions
                if states.get(session.neighbor_ip) != "Established"
            ]
            if missing:
                pending[node] = missing
        if not pending:
            break
        if time.monotonic() >= deadline:
            break
        if not announced:
            print(f"Waiting up to {wait_seconds:.0f}s for BGP sessions to converge...")
            announced = True
        time.sleep(2)

    results: list[CheckResult] = []
    for node, sessions in by_node.items():
        states = last_states.get(node, {})
        not_established = [
            f"{session.neighbor_ip} ({session.peer}, {sessions_state})"
            for session in sessions
            for sessions_state in [states.get(session.neighbor_ip, "missing")]
            if sessions_state != "Established"
        ]
        if node in last_errors:
            results.append(CheckResult("bgp", f"BGP sessions on {node}", False, last_errors[node]))
        elif not_established:
            results.append(CheckResult(
                "bgp",
                f"BGP sessions on {node}",
                False,
                f"{len(sessions) - len(not_established)}/{len(sessions)} established; not up: {', '.join(not_established)}",
            ))
        else:
            results.append(CheckResult(
                "bgp",
                f"BGP sessions on {node}",
                True,
                f"{len(sessions)}/{len(sessions)} established",
            ))
    return results


def ospf_neighbor_states(node: str) -> dict[str, str]:
    data = vtysh_json(node, "show ip ospf neighbor json")
    neighbors = data.get("neighbors", {}) if isinstance(data, dict) else {}
    states: dict[str, str] = {}
    if isinstance(neighbors, dict):
        for entries in neighbors.values():
            if isinstance(entries, dict):
                entries = [entries]
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                address = entry.get("ifaceAddress")
                if not address:
                    continue
                state = entry.get("converged") or str(entry.get("nbrState", "")).split("/")[0]
                states[str(address)] = str(state)
    return states


def wait_for_ospf(profile: Profile, wait_seconds: float) -> list[CheckResult]:
    expected = profile.expected_ospf_adjacencies()
    by_node: dict[str, list[lab_model.OspfAdjacency]] = {}
    for adjacency in expected:
        by_node.setdefault(adjacency.node, []).append(adjacency)

    deadline = time.monotonic() + wait_seconds
    announced = False
    last_states: dict[str, dict[str, str]] = {}
    last_errors: dict[str, str] = {}
    while True:
        pending = False
        last_states.clear()
        last_errors.clear()
        for node, adjacencies in by_node.items():
            try:
                states = ospf_neighbor_states(node)
                last_states[node] = states
            except LabError as exc:
                last_errors[node] = str(exc)
                pending = True
                continue
            if any(states.get(adj.neighbor_ip) != "Full" for adj in adjacencies):
                pending = True
        if not pending or time.monotonic() >= deadline:
            break
        if not announced:
            print(f"Waiting up to {wait_seconds:.0f}s for OSPF adjacencies to converge...")
            announced = True
        time.sleep(2)

    results: list[CheckResult] = []
    for node, adjacencies in by_node.items():
        states = last_states.get(node, {})
        not_full = [
            f"{adj.neighbor_ip} ({adj.peer}, {states.get(adj.neighbor_ip, 'missing')})"
            for adj in adjacencies
            if states.get(adj.neighbor_ip) != "Full"
        ]
        if node in last_errors:
            results.append(CheckResult("ospf", f"OSPF adjacencies on {node}", False, last_errors[node]))
        elif not_full:
            results.append(CheckResult(
                "ospf",
                f"OSPF adjacencies on {node}",
                False,
                f"{len(adjacencies) - len(not_full)}/{len(adjacencies)} Full; not full: {', '.join(not_full)}",
            ))
        else:
            results.append(CheckResult(
                "ospf",
                f"OSPF adjacencies on {node}",
                True,
                f"{len(adjacencies)}/{len(adjacencies)} Full",
            ))
    return results


def best_default_route(node: str) -> dict[str, Any] | None:
    data = vtysh_json(node, "show ip bgp 0.0.0.0/0 json")
    paths = data.get("paths", []) if isinstance(data, dict) else []
    if not isinstance(paths, list) or not paths:
        return None
    best = next(
        (path for path in paths if isinstance(path, dict) and path.get("bestpath", {}).get("overall") is True),
        None,
    )
    if best is None and len(paths) == 1 and isinstance(paths[0], dict):
        best = paths[0]
    return best


def path_origin_asn(path: dict[str, Any]) -> int | None:
    aspath = path.get("aspath", {})
    if not isinstance(aspath, dict):
        return None
    asn_string = str(aspath.get("string", "")).strip()
    if not asn_string or asn_string == "Local":
        return None
    try:
        return int(asn_string.split()[-1])
    except ValueError:
        return None


def gateway_routes_present(gateway: str) -> tuple[bool, list[str]]:
    data = vtysh_json(gateway, "show ip route json")
    present = set(data.keys()) if isinstance(data, dict) else set()
    missing = [prefix for prefix in lab_model.REGION_PREFIXES if prefix not in present]
    return not missing, missing


def wait_for_routing_state(profile: Profile, wait_seconds: float) -> list[CheckResult]:
    cores = [node for node in lab_model.CORE_NODES if node not in profile.blocked_node_set]
    gateways = profile.active_gateways()
    deadline = time.monotonic() + wait_seconds
    announced = False
    core_details: dict[str, tuple[int | None, int | None, str | None]] = {}
    gateway_details: dict[str, tuple[bool, list[str], str | None]] = {}

    while True:
        all_ok = True
        core_details.clear()
        gateway_details.clear()
        for core in cores:
            try:
                path = best_default_route(core)
            except LabError as exc:
                core_details[core] = (None, None, str(exc))
                all_ok = False
                continue
            if path is None:
                core_details[core] = (None, None, "no 0.0.0.0/0 path")
                all_ok = False
                continue
            asn = path_origin_asn(path)
            local_pref = path.get("locPrf")
            core_details[core] = (asn, local_pref, None)
            if asn != profile.expected_default_asn:
                all_ok = False
        for gateway in gateways:
            try:
                ok, missing = gateway_routes_present(gateway)
            except LabError as exc:
                gateway_details[gateway] = (False, [], str(exc))
                all_ok = False
                continue
            gateway_details[gateway] = (ok, missing, None)
            if not ok:
                all_ok = False
        if all_ok or time.monotonic() >= deadline:
            break
        if not announced:
            print(f"Waiting up to {wait_seconds:.0f}s for BGP best-path and gateway routes...")
            announced = True
        time.sleep(2)

    results: list[CheckResult] = []
    for core in cores:
        asn, local_pref, error = core_details.get(core, (None, None, "not checked"))
        if error:
            results.append(CheckResult("routing", f"Default route on {core}", False, error))
        elif asn == profile.expected_default_asn:
            results.append(CheckResult(
                "routing",
                f"Default route on {core}",
                True,
                f"origin AS {asn}, local-pref {local_pref} (expected AS {profile.expected_default_asn})",
            ))
        else:
            results.append(CheckResult(
                "routing",
                f"Default route on {core}",
                False,
                f"origin AS {asn}, local-pref {local_pref}; expected AS {profile.expected_default_asn}",
            ))
    for gateway in gateways:
        ok, missing, error = gateway_details.get(gateway, (False, [], "not checked"))
        if error:
            results.append(CheckResult("routing", f"National routes on {gateway}", False, error))
        elif ok:
            results.append(CheckResult(
                "routing",
                f"National routes on {gateway}",
                True,
                f"{len(lab_model.REGION_PREFIXES)}/{len(lab_model.REGION_PREFIXES)} regional prefixes present",
            ))
        else:
            results.append(CheckResult(
                "routing",
                f"National routes on {gateway}",
                False,
                f"missing prefixes: {', '.join(missing)}",
            ))
    return results


def check_host_default_routes(profile: Profile) -> list[CheckResult]:
    results = []
    for host in lab_model.HOST_NODES:
        if host in profile.blocked_node_set:
            continue
        expected_gateway = lab_model.NODES[host].gateway
        result = run_in_container(host, ["ip", "route", "show", "default"], timeout=10, check=False)
        output = result.stdout.strip()
        passed = result.returncode == 0 and f"default via {expected_gateway}" in output
        detail = output or (result.stderr.strip() or "no default route")
        results.append(CheckResult("hosts", f"Default route on {host}", passed, detail))
    return results


@dataclass(frozen=True)
class PingOutcome:
    sent: int
    received: int
    avg_ms: float | None
    error: str | None

    @property
    def loss_pct(self) -> float:
        return 0.0 if self.sent == 0 else (self.sent - self.received) * 100.0 / self.sent

    def summary(self) -> str:
        if self.error:
            return f"{self.received}/{self.sent} replies ({self.error})"
        latency = f", avg {self.avg_ms:.2f} ms" if self.avg_ms is not None else ""
        return f"{self.received}/{self.sent} replies, {self.loss_pct:.0f}% loss{latency}"


def parse_ping_output(output: str) -> PingOutcome:
    counts = re.search(r"(\d+)\s+packets transmitted,\s+(\d+)\s+packets received", output)
    sent = int(counts.group(1)) if counts else 0
    received = int(counts.group(2)) if counts else 0
    rtt = re.search(r"round-trip min/avg/max\s*=\s*[\d.]+/([\d.]+)/[\d.]+", output)
    avg_ms = float(rtt.group(1)) if rtt else None
    return PingOutcome(sent=sent, received=received, avg_ms=avg_ms, error=None)


def ping(host: str, target: str, count: int = 4) -> PingOutcome:
    try:
        result = run_in_container(
            host,
            ["ping", "-c", str(count), "-i", "0.2", "-W", "1", target],
            timeout=10,
            check=False,
        )
    except LabError as exc:
        return PingOutcome(sent=count, received=0, avg_ms=None, error=str(exc))
    outcome = parse_ping_output(result.stdout)
    if outcome.sent == 0:
        detail = (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
        return PingOutcome(sent=count, received=0, avg_ms=None, error=detail[:120])
    return outcome


def destination_label(target: str) -> str:
    for host in lab_model.HOST_NODES:
        if lab_model.ip_only(lab_model.NODES[host].prefix) == target:
            return host
    for gateway in lab_model.GATEWAY_NODES:
        if lab_model.ip_only(lab_model.NODES[gateway].loopback) == target:
            return gateway
    return target


def check_pings(profile: Profile) -> list[CheckResult]:
    cases: list[tuple[str, str, str, bool]] = []
    for source, destination, target in lab_model.host_to_host_tests():
        cases.append((source, destination, target, True))
    for host, gateway, target in lab_model.host_to_gateway_tests():
        cases.append((host, gateway, target, target not in profile.failed_gateway_ips))

    outcomes: dict[tuple[str, str], PingOutcome] = {}
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            executor.submit(ping, source, target): (source, target)
            for source, _, target, _ in cases
        }
        for future in as_completed(futures):
            key = futures[future]
            outcomes[key] = future.result()

    results: list[CheckResult] = []
    for source, _, target, expect_success in cases:
        outcome = outcomes[(source, target)]
        label = destination_label(target)
        name = f"ping {source} -> {label}"
        if expect_success:
            if profile.allow_ping_loss:
                passed = outcome.received > 0
            else:
                passed = outcome.sent > 0 and outcome.received == outcome.sent
            detail = outcome.summary()
            if not passed:
                detail = f"expected replies; {detail}"
        else:
            passed = outcome.received == 0
            detail = outcome.summary() + " (expected unreachable)"
        results.append(CheckResult("dataplane", name, passed, detail))
    return results


def run_profile(profile_name: str, *, wait_seconds: float) -> list[CheckResult]:
    profile = build_profile(profile_name)
    print(f"Connectivity profile: {profile.name}")
    print(f"  {profile.description}")

    results: list[CheckResult] = [check_container_states(profile)]
    if not results[0].passed:
        return results
    results.extend(wait_for_ospf(profile, wait_seconds))
    results.extend(wait_for_bgp(profile, wait_seconds))
    results.extend(wait_for_routing_state(profile, wait_seconds))
    results.extend(check_host_default_routes(profile))
    results.extend(check_pings(profile))
    return results


def print_results(results: list[CheckResult]) -> None:
    for result in results:
        status = "PASS" if result.passed else "FAIL"
        print(f"[{status}] {result.name}: {result.detail}")


def write_json_report(path: Path, profile: Profile, results: list[CheckResult], wait_seconds: float) -> None:
    passed = sum(1 for result in results if result.passed)
    failed = len(results) - passed
    report = {
        "lab": lab_model.LAB_NAME,
        "profile": profile.name,
        "description": profile.description,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "wait_seconds": wait_seconds,
        "passed": passed,
        "failed": failed,
        "results": [asdict(result) for result in results],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run automated control-plane and data-plane checks against the deployed lab",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Profiles:\n"
            + "\n".join(f"  {name:<15} {PROFILE_DESCRIPTIONS[name]}" for name in PROFILES)
            + "\n\nExamples:\n"
            "  python3 scripts/connectivity_test.py\n"
            "  python3 scripts/connectivity_test.py --profile gw1-failover --wait 45\n"
            "  python3 scripts/connectivity_test.py --json results/connectivity.json\n"
        ),
    )
    parser.add_argument("--profile", choices=PROFILES, default="baseline", help="expected fault profile")
    parser.add_argument("--wait", type=float, default=60.0, metavar="SECONDS", help="convergence wait timeout (default: 60)")
    parser.add_argument("--json", type=Path, metavar="PATH", help="write a JSON report to PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        profile = build_profile(args.profile)
        results = run_profile(args.profile, wait_seconds=args.wait)
    except LabError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print_results(results)
    passed = sum(1 for result in results if result.passed)
    failed = len(results) - passed
    if args.json:
        write_json_report(args.json, profile, results, args.wait)
        print(f"JSON report written to {args.json}")
    print(f"\nSummary: {passed} passed, {failed} failed (profile: {profile.name})")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
