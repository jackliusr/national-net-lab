#!/usr/bin/env python3
"""Run a TCP iperf3 throughput test between two regional hosts."""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import lab_model
from lab_runtime import LabError, run_command, run_in_container


def format_rate(bits_per_second: float) -> str:
    units = [
        (1e9, "Gbit/s"),
        (1e6, "Mbit/s"),
        (1e3, "Kbit/s"),
    ]
    for threshold, unit in units:
        if bits_per_second >= threshold:
            return f"{bits_per_second / threshold:.2f} {unit}"
    return f"{bits_per_second:.0f} bit/s"


def format_bytes(byte_count: float) -> str:
    units = [
        (1e9, "GB"),
        (1e6, "MB"),
        (1e3, "KB"),
    ]
    for threshold, unit in units:
        if byte_count >= threshold:
            return f"{byte_count / threshold:.2f} {unit}"
    return f"{byte_count:.0f} B"


def extract_throughput(raw: dict[str, Any]) -> dict[str, float]:
    end = raw.get("end", {})
    received = end.get("sum_received", {})
    sent = end.get("sum_sent", {})
    if not isinstance(received, dict) or not isinstance(sent, dict):
        raise LabError("iperf3 JSON output is missing end.sum_received/end.sum_sent")
    return {
        "received_bps": float(received.get("bits_per_second", 0.0)),
        "sent_bps": float(sent.get("bits_per_second", 0.0)),
        "sent_bytes": float(sent.get("bytes", 0.0)),
        "received_bytes": float(received.get("bytes", 0.0)),
    }


def run_iperf(
    source: str,
    destination: str,
    *,
    duration: int,
    reverse: bool,
    port: int,
) -> dict[str, Any]:
    if source not in lab_model.HOST_NODES:
        raise LabError(f"source must be a host node ({', '.join(lab_model.HOST_NODES)}), got '{source}'")
    if destination not in lab_model.HOST_NODES:
        raise LabError(f"destination must be a host node ({', '.join(lab_model.HOST_NODES)}), got '{destination}'")
    if source == destination:
        raise LabError("source and destination must be different hosts")
    if duration <= 0:
        raise LabError("duration must be positive")

    destination_ip = lab_model.ip_only(lab_model.NODES[destination].prefix)
    server_command = [
        "docker", "exec", "-d", lab_model.container_name(destination),
        "iperf3", "-s", "-1", "-p", str(port),
    ]
    run_command(server_command, timeout=15)
    time.sleep(0.5)

    client_args = [
        "iperf3", "-c", destination_ip, "-p", str(port),
        "-t", str(duration), "-J",
    ]
    if reverse:
        client_args.append("-R")
    result = run_in_container(source, client_args, timeout=duration + 20, check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
        raise LabError(f"iperf3 client failed: {detail}")
    try:
        raw = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise LabError(f"could not parse iperf3 JSON output: {result.stdout[:200]!r}") from exc

    throughput = extract_throughput(raw)
    return {
        "lab": lab_model.LAB_NAME,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": source,
        "source_ip": lab_model.ip_only(lab_model.NODES[source].prefix),
        "destination": destination,
        "destination_ip": destination_ip,
        "direction": "reverse" if reverse else "forward",
        "duration_seconds": duration,
        "port": port,
        "throughput": throughput,
    }


def print_report(report: dict[str, Any]) -> None:
    throughput = report["throughput"]
    print(f"iperf3 TCP test: {report['source']} -> {report['destination']} ({report['destination_ip']})")
    print(f"  Direction: {report['direction']} | duration: {report['duration_seconds']}s | port: {report['port']}")
    print(f"  Received throughput: {format_rate(throughput['received_bps'])}")
    print(f"  Sent throughput:     {format_rate(throughput['sent_bps'])}")
    print(f"  Transferred:         {format_bytes(throughput['sent_bytes'])} sent / {format_bytes(throughput['received_bytes'])} received")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run an iperf3 TCP throughput test between two regional hosts",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 scripts/iperf_test.py\n"
            "  python3 scripts/iperf_test.py --source host-north --dest host-east --duration 5\n"
            "  python3 scripts/iperf_test.py --json results/iperf.json\n"
        ),
    )
    parser.add_argument("--source", choices=lab_model.HOST_NODES, default="host-north", help="source host (default: host-north)")
    parser.add_argument("--dest", choices=lab_model.HOST_NODES, default="host-south", help="destination host (default: host-south)")
    parser.add_argument("--duration", type=int, default=5, help="test duration in seconds (default: 5)")
    parser.add_argument("--reverse", action="store_true", help="run iperf3 in reverse mode (-R)")
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="TCP port for the temporary one-shot iperf3 server (default: random free-ish port)",
    )
    parser.add_argument("--json", type=Path, metavar="PATH", help="write a JSON result report to PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    port = args.port if args.port is not None else random.randint(20000, 40000)
    try:
        report = run_iperf(
            args.source,
            args.dest,
            duration=args.duration,
            reverse=args.reverse,
            port=port,
        )
    except LabError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print_report(report)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + "\n")
        print(f"JSON report written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
