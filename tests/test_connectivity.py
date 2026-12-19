from __future__ import annotations

import connectivity_test as ct
import lab_model
import pytest


def test_parse_ping_output_success_and_loss():
    output = """PING 10.10.2.100 (10.10.2.100): 56 data bytes
64 bytes from 10.10.2.100: seq=0 ttl=62 time=0.201 ms
64 bytes from 10.10.2.100: seq=1 ttl=62 time=0.185 ms

--- 10.10.2.100 ping statistics ---
4 packets transmitted, 3 packets received, 25% packet loss
round-trip min/avg/max = 0.120/0.180/0.240 ms
"""
    outcome = ct.parse_ping_output(output)
    assert outcome.sent == 4
    assert outcome.received == 3
    assert outcome.loss_pct == 25.0
    assert outcome.avg_ms == pytest.approx(0.180)


def test_parse_ping_output_and_json_with_noise():
    assert ct.parse_ping_output("no replies").sent == 0
    value = ct.parse_json_document('warning: noisy line\n{"neighbors": {"10.255.0.2": []}}\n')
    assert value == {"neighbors": {"10.255.0.2": []}}
    with pytest.raises(ct.LabError):
        ct.parse_json_document("not json at all")


def test_path_origin_asn_handles_as_paths():
    assert ct.path_origin_asn({"aspath": {"string": "65101"}}) == 65101
    assert ct.path_origin_asn({"aspath": {"string": "65000 65002"}}) == 65002
    assert ct.path_origin_asn({"aspath": {"string": "Local"}}) is None
    assert ct.path_origin_asn({}) is None


def test_baseline_profile_expects_all_sessions_and_primary_gateway():
    profile = ct.build_profile("baseline")
    assert len(profile.expected_bgp_sessions()) == 54
    assert len(profile.expected_ospf_adjacencies()) == 20
    assert profile.expected_default_asn == lab_model.PRIMARY_GATEWAY_ASN
    assert profile.active_gateways() == ["gw1", "gw2"]
    assert profile.failed_gateway_ips == set()


def test_gw1_failover_profile_excludes_gw1_sessions_and_expects_gw2_default():
    profile = ct.build_profile("gw1-failover")
    excluded_nodes = {session.node for session in profile.expected_bgp_sessions()}
    assert "gw1" not in excluded_nodes
    core1_sessions = [s for s in profile.expected_bgp_sessions() if s.node == "core1"]
    assert "10.0.2.2" not in {s.neighbor_ip for s in core1_sessions}
    assert len(core1_sessions) == 7
    assert profile.expected_default_asn == lab_model.BACKUP_GATEWAY_ASN
    assert profile.active_gateways() == ["gw2"]
    assert profile.failed_gateway_ips == {"203.0.113.1"}
    assert len(profile.expected_ospf_adjacencies()) == 20


def test_core1_failure_profile_excludes_core1_from_bgp_and_ospf():
    profile = ct.build_profile("core1-failure")
    sessions = profile.expected_bgp_sessions()
    assert all(session.node != "core1" and session.peer != "core1" for session in sessions)
    assert all(adj.node != "core1" and adj.peer != "core1" for adj in profile.expected_ospf_adjacencies())
    assert len(profile.expected_ospf_adjacencies()) == 14
    assert profile.active_gateways() == ["gw1", "gw2"]


def test_link_failure_profile_removes_only_the_down_ospf_adjacencies():
    profile = ct.build_profile("link-failure")
    adjacencies = profile.expected_ospf_adjacencies()
    assert len(adjacencies) == 18
    assert not any(adj.node == "core1" and adj.neighbor_ip == "10.0.1.2" for adj in adjacencies)
    assert not any(adj.node == "core4" and adj.neighbor_ip == "10.0.1.1" for adj in adjacencies)
    assert len(profile.expected_bgp_sessions()) == 54


def test_expected_ping_matrix_sizes():
    assert len(lab_model.host_to_host_tests()) == 12
    assert len(lab_model.host_to_gateway_tests()) == 8
    assert ct.destination_label("10.10.3.100") == "host-east"
    assert ct.destination_label("198.51.100.1") == "gw2"
