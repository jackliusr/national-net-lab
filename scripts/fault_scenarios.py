"""Declarative fault scenarios for the national backbone lab."""

from __future__ import annotations

from dataclasses import dataclass

import lab_model


def _number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"


@dataclass(frozen=True)
class NetemSpec:
    delay_ms: int | None = None
    jitter_ms: int | None = None
    loss_pct: float | None = None
    rate_mbit: int | None = None
    limit: int = 1000

    def __post_init__(self) -> None:
        if all(value is None for value in (self.delay_ms, self.loss_pct, self.rate_mbit)):
            raise ValueError("netem requires at least one of delay_ms, loss_pct, or rate_mbit")
        if self.delay_ms is not None and self.delay_ms < 0:
            raise ValueError("delay_ms must be non-negative")
        if self.jitter_ms is not None:
            if self.delay_ms is None:
                raise ValueError("jitter_ms requires delay_ms")
            if self.jitter_ms < 0:
                raise ValueError("jitter_ms must be non-negative")
        if self.loss_pct is not None and not 0 <= self.loss_pct <= 100:
            raise ValueError("loss_pct must be between 0 and 100")
        if self.rate_mbit is not None and self.rate_mbit <= 0:
            raise ValueError("rate_mbit must be positive")
        if self.limit <= 0:
            raise ValueError("limit must be positive")

    def to_tc_args(self) -> list[str]:
        args = ["netem", "limit", str(self.limit)]
        if self.delay_ms is not None:
            args.extend(["delay", f"{self.delay_ms}ms"])
            if self.jitter_ms is not None:
                args.append(f"{self.jitter_ms}ms")
        if self.loss_pct is not None:
            args.extend(["loss", f"{_number(self.loss_pct)}%"])
        if self.rate_mbit is not None:
            args.extend(["rate", f"{self.rate_mbit}mbit"])
        return args

    def summary(self) -> str:
        parts = []
        if self.delay_ms is not None:
            delay = f"delay {self.delay_ms}ms"
            if self.jitter_ms is not None:
                delay += f" ±{self.jitter_ms}ms"
            parts.append(delay)
        if self.loss_pct is not None:
            parts.append(f"loss {_number(self.loss_pct)}%")
        if self.rate_mbit is not None:
            parts.append(f"rate {self.rate_mbit}mbit")
        return ", ".join(parts)


@dataclass(frozen=True)
class NetemOperation:
    node: str
    interface: str
    spec: NetemSpec


@dataclass(frozen=True)
class ClearNetemOperation:
    node: str
    interface: str


@dataclass(frozen=True)
class LinkOperation:
    node: str
    interface: str
    state: str

    def __post_init__(self) -> None:
        if self.state not in {"up", "down"}:
            raise ValueError("link state must be 'up' or 'down'")


@dataclass(frozen=True)
class NodePauseOperation:
    node: str
    paused: bool = True


Operation = NetemOperation | ClearNetemOperation | LinkOperation | NodePauseOperation


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    profile: str
    operations: tuple[Operation, ...]
    recovery_wait: int = 25


SCENARIOS: dict[str, Scenario] = {
    "core-link-degraded": Scenario(
        name="core-link-degraded",
        description="Add 120 ms delay, 2% loss, and a 25 Mbit/s cap to both ends of core1-core5",
        profile="degraded",
        operations=(
            NetemOperation("core1", "eth3", NetemSpec(delay_ms=120, jitter_ms=20, loss_pct=2, rate_mbit=25)),
            NetemOperation("core5", "eth1", NetemSpec(delay_ms=120, jitter_ms=20, loss_pct=2, rate_mbit=25)),
        ),
    ),
    "regional-last-mile-degraded": Scenario(
        name="regional-last-mile-degraded",
        description="Impose 40 ms delay, 2% loss, and a 5 Mbit/s cap on both ends of the eastern LAN",
        profile="degraded",
        operations=(
            NetemOperation("reg-east", "eth3", NetemSpec(delay_ms=40, jitter_ms=10, loss_pct=2, rate_mbit=5)),
            NetemOperation("host-east", "eth1", NetemSpec(delay_ms=40, jitter_ms=10, loss_pct=2, rate_mbit=5)),
        ),
    ),
    "core1-core4-link-failure": Scenario(
        name="core1-core4-link-failure",
        description="Bring down the core1-core4 transit link and rely on OSPF/BGP reconvergence",
        profile="link-failure",
        operations=(LinkOperation("core1", "eth1", "down"),),
    ),
    "gw1-transit-failure": Scenario(
        name="gw1-transit-failure",
        description="Bring down both core uplinks of the primary international gateway",
        profile="gw1-failover",
        operations=(
            LinkOperation("core1", "eth4", "down"),
            LinkOperation("core3", "eth4", "down"),
        ),
    ),
    "gw2-transit-failure": Scenario(
        name="gw2-transit-failure",
        description="Bring down both core uplinks of the backup international gateway",
        profile="gw2-failover",
        operations=(
            LinkOperation("core2", "eth4", "down"),
            LinkOperation("core6", "eth4", "down"),
        ),
    ),
    "core1-router-failure": Scenario(
        name="core1-router-failure",
        description="Pause the core1 container to simulate a complete router outage",
        profile="core1-failure",
        operations=(NodePauseOperation("core1", paused=True),),
        recovery_wait=30,
    ),
}


def validate_scenario(scenario: Scenario) -> None:
    for operation in scenario.operations:
        if operation.node not in lab_model.NODES:
            raise ValueError(f"{scenario.name}: unknown node {operation.node}")
        if (
            isinstance(operation, (NetemOperation, ClearNetemOperation, LinkOperation))
            and lab_model.link_for_interface(operation.node, operation.interface) is None
        ):
            raise ValueError(
                f"{scenario.name}: {operation.node}:{operation.interface} is not a lab link"
            )


for _scenario in SCENARIOS.values():
    validate_scenario(_scenario)
