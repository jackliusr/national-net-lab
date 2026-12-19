#!/usr/bin/env python3
"""Run the fault-injection regression suite: apply, verify, recover, verify baseline."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import lab_model
from fault_scenarios import SCENARIOS

SCRIPTS_DIR = Path(__file__).resolve().parent
FAULT_INJECT = SCRIPTS_DIR / "fault_inject.py"
CONNECTIVITY_TEST = SCRIPTS_DIR / "connectivity_test.py"
DEFAULT_SCENARIOS = tuple(SCENARIOS)


def run_script(arguments: list[str], log_path: Path) -> tuple[int, str]:
    command = [sys.executable, *arguments]
    result = subprocess.run(command, check=False, text=True, capture_output=True)
    output = result.stdout + result.stderr
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(output)
    return result.returncode, output


def load_connectivity_summary(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    failed_results = [item for item in data.get("results", []) if not item.get("passed")]
    return {
        "passed": data.get("passed", 0),
        "failed": data.get("failed", 0),
        "failed_results": failed_results,
    }


def print_output_tail(output: str, lines: int = 25) -> None:
    tail = output.strip().splitlines()[-lines:]
    for line in tail:
        print(f"    {line}")


def run_connectivity(profile: str, wait: float, report_path: Path, log_path: Path) -> dict[str, Any]:
    report_path.unlink(missing_ok=True)
    rc, output = run_script(
        [str(CONNECTIVITY_TEST), "--profile", profile, "--wait", str(wait), "--json", str(report_path)],
        log_path,
    )
    summary = load_connectivity_summary(report_path)
    passed = rc == 0 and summary is not None and summary["failed"] == 0
    step: dict[str, Any] = {
        "profile": profile,
        "passed": passed,
        "exit_code": rc,
        "report": str(report_path.relative_to(lab_model.PROJECT_ROOT)) if report_path.exists() else None,
        "log": str(log_path.relative_to(lab_model.PROJECT_ROOT)),
    }
    if summary:
        step.update({"checks_passed": summary["passed"], "checks_failed": summary["failed"]})
    print(f"  [{'PASS' if passed else 'FAIL'}] connectivity profile '{profile}': "
          f"{summary['passed'] if summary else '?'} passed, {summary['failed'] if summary else '?'} failed")
    if not passed:
        if summary and summary["failed_results"]:
            for item in summary["failed_results"]:
                print(f"    FAILED: {item.get('name')}: {item.get('detail')}")
        print_output_tail(output, lines=20)
    return step


def run_action(description: str, arguments: list[str], log_path: Path) -> dict[str, Any]:
    rc, output = run_script(arguments, log_path)
    passed = rc == 0
    print(f"  [{'PASS' if passed else 'FAIL'}] {description}")
    if not passed:
        print_output_tail(output, lines=20)
    return {
        "description": description,
        "passed": passed,
        "exit_code": rc,
        "log": str(log_path.relative_to(lab_model.PROJECT_ROOT)),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Apply each fault scenario, verify its expected connectivity profile, recover, and re-verify baseline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 scripts/run_fault_suite.py\n"
            "  python3 scripts/run_fault_suite.py --scenario gw1-transit-failure --scenario core1-router-failure\n"
            "  python3 scripts/run_fault_suite.py --wait 45 --json results/fault-suite.json\n"
        ),
    )
    parser.add_argument(
        "--scenario",
        action="append",
        choices=DEFAULT_SCENARIOS,
        help="scenario to run (repeatable; default: all scenarios)",
    )
    parser.add_argument("--wait", type=float, default=60.0, metavar="SECONDS", help="per-phase convergence timeout (default: 60)")
    parser.add_argument("--json", type=Path, metavar="PATH", help="write a suite summary report to PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scenarios = tuple(args.scenario) if args.scenario else DEFAULT_SCENARIOS
    run_root = lab_model.RESULTS_DIR / "fault-suite"
    suite: dict[str, Any] = {
        "lab": lab_model.LAB_NAME,
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "wait_seconds": args.wait,
        "scenarios": [],
        "passed": False,
    }

    print("Fault-injection regression suite")
    print("Step 1/2: verify the lab starts from a clean baseline")
    baseline = run_connectivity(
        "baseline",
        args.wait,
        run_root / "baseline-initial.json",
        run_root / "baseline-initial.log",
    )
    suite["baseline_initial"] = baseline
    if not baseline["passed"]:
        print("Initial baseline is not healthy; aborting before injecting faults.")
        if args.json:
            suite["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(suite, indent=2) + "\n")
        return 1

    print("Step 2/2: apply, verify, recover, and re-check each scenario")
    all_passed = True
    for index, name in enumerate(scenarios, start=1):
        scenario = SCENARIOS[name]
        print(f"\n[{index}/{len(scenarios)}] Scenario '{name}' -> profile '{scenario.profile}'")
        entry: dict[str, Any] = {"name": name, "profile": scenario.profile, "steps": []}

        apply_step = run_action(
            "apply fault scenario",
            [str(FAULT_INJECT), "apply", "--scenario", name],
            run_root / f"{name}-apply.log",
        )
        entry["steps"].append(apply_step)
        if apply_step["passed"]:
            entry["steps"].append(run_connectivity(
                scenario.profile,
                args.wait,
                run_root / f"{name}-{scenario.profile}.json",
                run_root / f"{name}-{scenario.profile}.log",
            ))
        else:
            entry["steps"].append({
                "profile": scenario.profile,
                "passed": False,
                "skipped": True,
                "reason": "fault injection failed",
            })

        entry["steps"].append(run_action(
            "recover fault scenario",
            [str(FAULT_INJECT), "recover", "--scenario", name],
            run_root / f"{name}-recover.log",
        ))
        entry["steps"].append(run_connectivity(
            "baseline",
            args.wait,
            run_root / f"{name}-baseline-restored.json",
            run_root / f"{name}-baseline-restored.log",
        ))
        entry["passed"] = all(step.get("passed", False) for step in entry["steps"])
        all_passed = all_passed and entry["passed"]
        suite["scenarios"].append(entry)
        print(f"  Scenario '{name}': {'PASS' if entry['passed'] else 'FAIL'}")

    print("\nEnsuring the lab is left in a clean state (recover all)...")
    cleanup = run_action(
        "global recover",
        [str(FAULT_INJECT), "recover"],
        run_root / "final-recover.log",
    )
    suite["final_cleanup"] = cleanup
    all_passed = all_passed and cleanup["passed"]

    suite["passed"] = all_passed
    suite["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    suite["scenarios_passed"] = sum(1 for entry in suite["scenarios"] if entry["passed"])
    suite["scenarios_total"] = len(suite["scenarios"])
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(suite, indent=2) + "\n")
        print(f"Suite report written to {args.json}")
    print(f"\nFault suite summary: {suite['scenarios_passed']}/{suite['scenarios_total']} scenarios passed")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
