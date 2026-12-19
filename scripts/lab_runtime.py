"""Small subprocess helpers for working with deployed lab containers."""

from __future__ import annotations

import subprocess

import lab_model


class LabError(RuntimeError):
    pass


def run_command(
    args: list[str], *, timeout: int = 20, check: bool = True
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(args, check=False, text=True, capture_output=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise LabError(f"command not found: {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise LabError(f"command timed out after {timeout}s: {' '.join(args)}") from exc
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
        raise LabError(f"command failed: {' '.join(args)}: {detail}")
    return result


def container_state(node: str) -> tuple[str, bool]:
    result = run_command(
        ["docker", "inspect", "--format", "{{.State.Status}} {{.State.Paused}}", lab_model.container_name(node)],
        check=False,
    )
    if result.returncode != 0:
        return "missing", False
    parts = result.stdout.strip().split()
    status = parts[0] if parts else "unknown"
    paused = len(parts) > 1 and parts[1].lower() == "true"
    return status, paused


def docker_exec_args(node: str, command: list[str]) -> list[str]:
    return ["docker", "exec", lab_model.container_name(node), *command]


def run_in_container(
    node: str, command: list[str], *, timeout: int = 20, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return run_command(docker_exec_args(node, command), timeout=timeout, check=check)
