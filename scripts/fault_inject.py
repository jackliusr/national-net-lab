#!/usr/bin/env python3
"""Apply, inspect, and recover faults in the national backbone lab.

The injector uses only the Python standard library. It drives Linux tc/netem,
interface state, and container pause/unpause through `docker exec` against the
running Containerlab nodes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import UTC, datetime
from typing import Any

import lab_model
from fault_scenarios import (
    SCENARIOS,
    ClearNetemOperation,
    LinkOperation,
    NetemOperation,
    NetemSpec,
    NodePauseOperation,
    Operation,
    Scenario,
)
from lab_runtime import LabError, container_state, docker_exec_args, run_command


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def netem_command(node: str, interface: str, spec: NetemSpec) -> list[str]:
    return docker_exec_args(node, ["tc", "qdisc", "replace", "dev", interface, "root", *spec.to_tc_args()])


def clear_netem_command(node: str, interface: str) -> list[str]:
    return docker_exec_args(node, ["tc", "qdisc", "del", "dev", interface, "root"])


def link_command(node: str, interface: str, state: str) -> list[str]:
    return docker_exec_args(node, ["ip", "link", "set", "dev", interface, state])


def pause_command(node: str, paused: bool) -> list[str]:
    return ["docker", "pause" if paused else "unpause", lab_model.container_name(node)]


def describe_operation(operation: Operation) -> str:
    if isinstance(operation, NetemOperation):
        return f"{operation.node}:{operation.interface} netem {operation.spec.summary()}"
    if isinstance(operation, ClearNetemOperation):
        return f"{operation.node}:{operation.interface} clear netem"
    if isinstance(operation, LinkOperation):
        return f"{operation.node}:{operation.interface} link {operation.state}"
    if isinstance(operation, NodePauseOperation):
        return f"{operation.node} {'paused' if operation.paused else 'resumed'}"
    raise TypeError(f"unsupported operation: {operation!r}")


def operation_command(operation: Operation) -> list[str]:
    if isinstance(operation, NetemOperation):
        return netem_command(operation.node, operation.interface, operation.spec)
    if isinstance(operation, ClearNetemOperation):
        return clear_netem_command(operation.node, operation.interface)
    if isinstance(operation, LinkOperation):
        return link_command(operation.node, operation.interface, operation.state)
    if isinstance(operation, NodePauseOperation):
        return pause_command(operation.node, operation.paused)
    raise TypeError(f"unsupported operation: {operation!r}")


def execute_operation(operation: Operation, *, dry_run: bool = False) -> None:
    command = operation_command(operation)
    if dry_run:
        print(f"DRY-RUN: {' '.join(command)}")
        return
    if isinstance(operation, ClearNetemOperation):
        result = run_command(command, check=False)
        if result.returncode != 0 and "Cannot delete qdisc with handle of zero" not in (result.stderr + result.stdout):
            print(f"WARN: {describe_operation(operation)}: {(result.stderr or result.stdout).strip()}", file=sys.stderr)
        return
    run_command(command)


def inverse_operations(scenario: Scenario) -> list[Operation]:
    inverses: list[Operation] = []
    for operation in scenario.operations:
        if isinstance(operation, NetemOperation):
            inverses.append(ClearNetemOperation(operation.node, operation.interface))
        elif isinstance(operation, ClearNetemOperation):
            continue
        elif isinstance(operation, LinkOperation):
            inverses.append(LinkOperation(operation.node, operation.interface, "up" if operation.state == "down" else "down"))
        elif isinstance(operation, NodePauseOperation):
            inverses.append(NodePauseOperation(operation.node, paused=not operation.paused))
    return inverses


def load_state() -> dict[str, Any]:
    path = lab_model.FAULT_STATE_PATH
    if not path.exists():
        return {"lab": lab_model.LAB_NAME, "scenarios": {}}
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {"lab": lab_model.LAB_NAME, "scenarios": {}}
    if not isinstance(data, dict) or not isinstance(data.get("scenarios"), dict):
        return {"lab": lab_model.LAB_NAME, "scenarios": {}}
    return data


def save_state(state: dict[str, Any]) -> None:
    lab_model.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    lab_model.FAULT_STATE_PATH.write_text(json.dumps(state, indent=2) + "\n")


def apply_scenario(name: str, *, dry_run: bool = False) -> None:
    scenario = SCENARIOS.get(name)
    if scenario is None:
        available = ", ".join(sorted(SCENARIOS))
        raise LabError(f"unknown scenario '{name}' (available: {available})")

    print(f"Applying scenario '{scenario.name}': {scenario.description}")
    applied: list[Operation] = []
    try:
        for operation in scenario.operations:
            print(f"  - {describe_operation(operation)}")
            execute_operation(operation, dry_run=dry_run)
            applied.append(operation)
    except Exception:
        if not dry_run and applied:
            print("Rolling back partially applied operations...", file=sys.stderr)
            for operation in reversed(inverse_operations(Scenario(scenario.name, scenario.description, scenario.profile, tuple(applied)))):
                try:
                    execute_operation(operation)
                except LabError as exc:
                    print(f"WARN: rollback failed: {exc}", file=sys.stderr)
        raise

    if dry_run:
        return

    state = load_state()
    state["scenarios"][scenario.name] = {
        "applied_at": now_iso(),
        "profile": scenario.profile,
        "operations": [describe_operation(op) for op in scenario.operations],
    }
    save_state(state)
    print(f"Scenario '{scenario.name}' is active. Run connectivity tests or recover with:")
    print(f"  python3 scripts/fault_inject.py recover --scenario {scenario.name}")


def recover_scenario(name: str, *, dry_run: bool = False) -> None:
    scenario = SCENARIOS.get(name)
    if scenario is None:
        available = ", ".join(sorted(SCENARIOS))
        raise LabError(f"unknown scenario '{name}' (available: {available})")
    print(f"Recovering scenario '{scenario.name}'")
    for operation in inverse_operations(scenario):
        print(f"  - {describe_operation(operation)}")
        execute_operation(operation, dry_run=dry_run)
    if not dry_run:
        state = load_state()
        state["scenarios"].pop(scenario.name, None)
        save_state(state)
        print(f"Scenario '{scenario.name}' cleared.")


def recover_all(*, dry_run: bool = False) -> None:
    print("Recovering all lab faults (unpause nodes, clear netem, bring data links up)")
    for node in (*lab_model.FRR_NODES, *lab_model.HOST_NODES):
        status, paused = container_state(node)
        if status == "missing":
            print(f"  - {node}: container not found, skipping")
            continue
        if paused:
            print(f"  - {node}: resume paused container")
            if not dry_run:
                execute_operation(NodePauseOperation(node, paused=False))
                time.sleep(0.2)
        elif status != "running":
            print(f"  - {node}: state is '{status}', skipping")
            continue
        for endpoint in lab_model.interfaces_for(node):
            clear_op = ClearNetemOperation(node, endpoint.interface)
            up_op = LinkOperation(node, endpoint.interface, "up")
            if dry_run:
                execute_operation(clear_op, dry_run=True)
                execute_operation(up_op, dry_run=True)
                continue
            try:
                execute_operation(clear_op)
            except LabError as exc:
                print(f"WARN: {exc}", file=sys.stderr)
            try:
                execute_operation(up_op)
            except LabError as exc:
                print(f"WARN: {exc}", file=sys.stderr)
    if not dry_run:
        save_state({"lab": lab_model.LAB_NAME, "scenarios": {}})
        print("All managed interfaces restored and fault state cleared.")


def parse_target(value: str) -> tuple[str, str]:
    if ":" not in value:
        raise LabError(f"target must be NODE:INTERFACE, got '{value}'")
    node, interface = value.split(":", 1)
    if node not in lab_model.NODES:
        raise LabError(f"unknown node '{node}'")
    if lab_model.link_for_interface(node, interface) is None:
        raise LabError(f"{node}:{interface} is not a link in the lab topology")
    return node, interface


def parse_link_state(interface: str, output: str) -> str:
    match = re.search(r"\bstate\s+(\S+)", output)
    if match:
        return match.group(1)
    if "UP" in output and "LOWER_UP" in output:
        return "UP"
    return "UNKNOWN"


def parse_qdisc(output: str) -> str | None:
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("qdisc netem"):
            return line
    return None


def collect_status() -> dict[str, Any]:
    state = load_state()
    report: dict[str, Any] = {
        "lab": lab_model.LAB_NAME,
        "active_scenarios": state.get("scenarios", {}),
        "paused_nodes": [],
        "unavailable_nodes": [],
        "down_interfaces": [],
        "netem": [],
    }
    for node in (*lab_model.FRR_NODES, *lab_model.HOST_NODES):
        status, paused = container_state(node)
        if status == "missing" or status not in {"running", "paused"}:
            report["unavailable_nodes"].append({"node": node, "status": status})
            continue
        if paused or status == "paused":
            report["paused_nodes"].append(node)
            continue
        for endpoint in lab_model.interfaces_for(node):
            link_result = run_command(
                docker_exec_args(node, ["ip", "-o", "link", "show", "dev", endpoint.interface]),
                check=False,
            )
            if link_result.returncode != 0:
                report["down_interfaces"].append({
                    "node": node,
                    "interface": endpoint.interface,
                    "link": lab_model.link_for_interface(node, endpoint.interface).name,
                    "state": "MISSING",
                })
                continue
            link_state = parse_link_state(endpoint.interface, link_result.stdout)
            if link_state != "UP":
                report["down_interfaces"].append({
                    "node": node,
                    "interface": endpoint.interface,
                    "link": lab_model.link_for_interface(node, endpoint.interface).name,
                    "state": link_state,
                })
            qdisc_result = run_command(
                docker_exec_args(node, ["tc", "qdisc", "show", "dev", endpoint.interface]),
                check=False,
            )
            if qdisc_result.returncode == 0:
                netem = parse_qdisc(qdisc_result.stdout)
                if netem:
                    report["netem"].append({
                        "node": node,
                        "interface": endpoint.interface,
                        "link": lab_model.link_for_interface(node, endpoint.interface).name,
                        "qdisc": netem,
                    })
    return report


def print_status(report: dict[str, Any], *, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(report, indent=2))
        return
    active = report["active_scenarios"]
    if active:
        print("Active scenarios:")
        for name, details in active.items():
            print(f"  - {name} (profile: {details.get('profile', 'unknown')}, applied: {details.get('applied_at', 'unknown')})")
    else:
        print("Active scenarios: none")
    if report["paused_nodes"]:
        print("Paused nodes: " + ", ".join(report["paused_nodes"]))
    if report["unavailable_nodes"]:
        print("Unavailable nodes:")
        for item in report["unavailable_nodes"]:
            print(f"  - {item['node']}: {item['status']}")
    if report["down_interfaces"]:
        print("Down interfaces:")
        for item in report["down_interfaces"]:
            print(f"  - {item['node']}:{item['interface']} ({item['link']}): {item['state']}")
    if report["netem"]:
        print("Netem impairments:")
        for item in report["netem"]:
            print(f"  - {item['node']}:{item['interface']} ({item['link']}): {item['qdisc']}")
    if not any((report["paused_nodes"], report["unavailable_nodes"], report["down_interfaces"], report["netem"])):
        print("No active faults detected.")


def cmd_list(_: argparse.Namespace) -> int:
    print(f"{'SCENARIO':<32} {'PROFILE':<16} DESCRIPTION")
    for name, scenario in SCENARIOS.items():
        print(f"{name:<32} {scenario.profile:<16} {scenario.description}")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    apply_scenario(args.scenario, dry_run=args.dry_run)
    return 0


def cmd_recover(args: argparse.Namespace) -> int:
    if args.scenario:
        recover_scenario(args.scenario, dry_run=args.dry_run)
    else:
        recover_all(dry_run=args.dry_run)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    print_status(collect_status(), as_json=args.json)
    return 0


def cmd_netem(args: argparse.Namespace) -> int:
    node, interface = parse_target(args.target)
    spec = NetemSpec(
        delay_ms=args.delay_ms,
        jitter_ms=args.jitter_ms,
        loss_pct=args.loss_pct,
        rate_mbit=args.rate_mbit,
        limit=args.limit,
    )
    operation = NetemOperation(node, interface, spec)
    print(f"  - {describe_operation(operation)}")
    execute_operation(operation, dry_run=args.dry_run)
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    node, interface = parse_target(args.target)
    operation = LinkOperation(node, interface, args.state)
    print(f"  - {describe_operation(operation)}")
    execute_operation(operation, dry_run=args.dry_run)
    return 0


def cmd_node(args: argparse.Namespace) -> int:
    if args.node not in lab_model.NODES:
        raise LabError(f"unknown node '{args.node}'")
    operation = NodePauseOperation(args.node, paused=args.action == "pause")
    print(f"  - {describe_operation(operation)}")
    execute_operation(operation, dry_run=args.dry_run)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Python fault injector for the national backbone Containerlab topology",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 scripts/fault_inject.py list\n"
            "  python3 scripts/fault_inject.py apply --scenario gw1-transit-failure\n"
            "  python3 scripts/fault_inject.py status\n"
            "  python3 scripts/fault_inject.py recover --scenario gw1-transit-failure\n"
            "  python3 scripts/fault_inject.py netem --target core1:eth3 --delay-ms 80 --loss-pct 2 --rate-mbit 20\n"
            "  python3 scripts/fault_inject.py link --target core1:eth1 --state down\n"
            "  python3 scripts/fault_inject.py node --node core1 --action pause\n"
            "  python3 scripts/fault_inject.py recover\n"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    list_parser = sub.add_parser("list", help="list predefined fault scenarios")
    list_parser.set_defaults(func=cmd_list)

    apply_parser = sub.add_parser("apply", help="apply a predefined fault scenario")
    apply_parser.add_argument("--scenario", required=True, choices=sorted(SCENARIOS))
    apply_parser.add_argument("--dry-run", action="store_true", help="print commands without executing them")
    apply_parser.set_defaults(func=cmd_apply)

    recover_parser = sub.add_parser("recover", help="recover one scenario or all lab faults")
    recover_parser.add_argument("--scenario", choices=sorted(SCENARIOS), help="recover only this scenario (default: all)")
    recover_parser.add_argument("--dry-run", action="store_true", help="print commands without executing them")
    recover_parser.set_defaults(func=cmd_recover)

    status_parser = sub.add_parser("status", help="show active faults and live interface/qdisc state")
    status_parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    status_parser.set_defaults(func=cmd_status)

    netem_parser = sub.add_parser("netem", help="apply a custom netem impairment to one interface")
    netem_parser.add_argument("--target", required=True, metavar="NODE:IFACE")
    netem_parser.add_argument("--delay-ms", type=int, default=None)
    netem_parser.add_argument("--jitter-ms", type=int, default=None)
    netem_parser.add_argument("--loss-pct", type=float, default=None)
    netem_parser.add_argument("--rate-mbit", type=int, default=None)
    netem_parser.add_argument("--limit", type=int, default=1000)
    netem_parser.add_argument("--dry-run", action="store_true")
    netem_parser.set_defaults(func=cmd_netem)

    link_parser = sub.add_parser("link", help="set a lab interface link state")
    link_parser.add_argument("--target", required=True, metavar="NODE:IFACE")
    link_parser.add_argument("--state", required=True, choices=["up", "down"])
    link_parser.add_argument("--dry-run", action="store_true")
    link_parser.set_defaults(func=cmd_link)

    node_parser = sub.add_parser("node", help="pause or resume a lab node")
    node_parser.add_argument("--node", required=True)
    node_parser.add_argument("--action", required=True, choices=["pause", "resume"])
    node_parser.add_argument("--dry-run", action="store_true")
    node_parser.set_defaults(func=cmd_node)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except LabError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
