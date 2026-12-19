from __future__ import annotations

import json

import fault_inject
import lab_model
import pytest
from fault_scenarios import LinkOperation, NetemOperation, NetemSpec, NodePauseOperation


def test_netem_spec_builds_tc_arguments():
    spec = NetemSpec(delay_ms=120, jitter_ms=20, loss_pct=2, rate_mbit=25)
    assert spec.to_tc_args() == [
        "netem", "limit", "1000", "delay", "120ms", "20ms", "loss", "2%", "rate", "25mbit",
    ]
    assert NetemSpec(loss_pct=2.5).to_tc_args() == ["netem", "limit", "1000", "loss", "2.5%"]
    assert "delay 120ms" in spec.summary() and "rate 25mbit" in spec.summary()


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"jitter_ms": 10},
        {"delay_ms": -1},
        {"delay_ms": 10, "jitter_ms": -1},
        {"loss_pct": 101},
        {"loss_pct": -1},
        {"rate_mbit": 0},
        {"delay_ms": 10, "limit": 0},
    ],
)
def test_netem_spec_rejects_invalid_values(kwargs):
    with pytest.raises(ValueError):
        NetemSpec(**kwargs)


def test_operation_commands_target_the_right_container_and_interface():
    netem = NetemOperation("core1", "eth3", NetemSpec(delay_ms=50, loss_pct=1))
    assert fault_inject.operation_command(netem) == [
        "docker", "exec", "clab-national-net-core1",
        "tc", "qdisc", "replace", "dev", "eth3", "root",
        "netem", "limit", "1000", "delay", "50ms", "loss", "1%",
    ]
    assert fault_inject.operation_command(LinkOperation("core1", "eth4", "down")) == [
        "docker", "exec", "clab-national-net-core1", "ip", "link", "set", "dev", "eth4", "down",
    ]
    assert fault_inject.operation_command(NodePauseOperation("core1", paused=True)) == [
        "docker", "pause", "clab-national-net-core1",
    ]
    assert fault_inject.operation_command(NodePauseOperation("core1", paused=False)) == [
        "docker", "unpause", "clab-national-net-core1",
    ]


def test_parse_target_accepts_only_topology_links():
    assert fault_inject.parse_target("core1:eth1") == ("core1", "eth1")
    with pytest.raises(fault_inject.LabError):
        fault_inject.parse_target("core1")
    with pytest.raises(fault_inject.LabError):
        fault_inject.parse_target("core1:eth99")
    with pytest.raises(fault_inject.LabError):
        fault_inject.parse_target("nope:eth1")


def test_status_output_parsers():
    assert fault_inject.parse_link_state("eth1", "3: eth1@if4: <UP,LOWER_UP> state UP mode DEFAULT") == "UP"
    assert fault_inject.parse_link_state("eth1", "3: eth1@if4: <NO-CARRIER,UP> state DOWN mode DEFAULT") == "DOWN"
    assert fault_inject.parse_qdisc("qdisc noqueue 0: root refcnt 2") is None
    qdisc = "qdisc netem 8001: root refcnt 33 limit 1000 delay 40ms loss 2% rate 5Mbit"
    assert fault_inject.parse_qdisc(qdisc) == qdisc


def test_apply_and_recover_scenario_updates_state(monkeypatch, tmp_path):
    calls: list[str] = []
    monkeypatch.setattr(
        fault_inject,
        "execute_operation",
        lambda operation, dry_run=False: calls.append(fault_inject.describe_operation(operation)),
    )
    monkeypatch.setattr(lab_model, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(lab_model, "FAULT_STATE_PATH", tmp_path / "fault_state.json")

    fault_inject.apply_scenario("gw1-transit-failure")
    state = json.loads((tmp_path / "fault_state.json").read_text())
    assert "gw1-transit-failure" in state["scenarios"]
    assert state["scenarios"]["gw1-transit-failure"]["profile"] == "gw1-failover"
    assert calls == ["core1:eth4 link down", "core3:eth4 link down"]

    calls.clear()
    fault_inject.recover_scenario("gw1-transit-failure")
    state = json.loads((tmp_path / "fault_state.json").read_text())
    assert state["scenarios"] == {}
    assert calls == ["core1:eth4 link up", "core3:eth4 link up"]


def test_apply_rolls_back_partial_failure(monkeypatch, tmp_path):
    calls: list[str] = []

    def fake_execute(operation, dry_run=False):
        description = fault_inject.describe_operation(operation)
        calls.append(description)
        if description == "core3:eth4 link down":
            raise fault_inject.LabError("simulated failure")

    monkeypatch.setattr(fault_inject, "execute_operation", fake_execute)
    monkeypatch.setattr(lab_model, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(lab_model, "FAULT_STATE_PATH", tmp_path / "fault_state.json")

    with pytest.raises(fault_inject.LabError, match="simulated failure"):
        fault_inject.apply_scenario("gw1-transit-failure")
    assert calls == ["core1:eth4 link down", "core3:eth4 link down", "core1:eth4 link up"]
    assert not (tmp_path / "fault_state.json").exists()


def test_inverse_operations_for_all_scenario_types():
    from fault_scenarios import SCENARIOS, ClearNetemOperation

    netem_inverse = fault_inject.inverse_operations(SCENARIOS["core-link-degraded"])
    assert netem_inverse == [
        ClearNetemOperation("core1", "eth3"),
        ClearNetemOperation("core5", "eth1"),
    ]
    pause_inverse = fault_inject.inverse_operations(SCENARIOS["core1-router-failure"])
    assert pause_inverse == [NodePauseOperation("core1", paused=False)]


def test_cli_dry_run_and_list(capsys):
    rc = fault_inject.main(["apply", "--scenario", "core1-router-failure", "--dry-run"])
    output = capsys.readouterr().out
    assert rc == 0
    assert "DRY-RUN: docker pause clab-national-net-core1" in output

    rc = fault_inject.main(["list"])
    output = capsys.readouterr().out
    assert rc == 0
    assert "gw1-transit-failure" in output
    assert "core1-router-failure" in output

    rc = fault_inject.main([
        "netem", "--target", "core1:eth3", "--delay-ms", "80", "--loss-pct", "2", "--rate-mbit", "20", "--dry-run",
    ])
    output = capsys.readouterr().out
    assert rc == 0
    assert "DRY-RUN: docker exec clab-national-net-core1 tc qdisc replace dev eth3 root netem" in output
