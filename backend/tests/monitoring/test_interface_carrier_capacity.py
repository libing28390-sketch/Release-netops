"""SNMP carrier capacity and dashboard matching regressions."""

import asyncio
from copy import deepcopy

import pytest

from monitoring.grafana.generate_dashboards import interface_utilization_capacity_bps_expr
from services.interface_carrier_capacity import (
    LACP_ACTOR_STATE_OID,
    _actor_states,
    _collect_svi_carrier_capacities,
    svi_carrier_capacities,
)


@pytest.fixture
def evidence():
    interfaces = [{"name": "Vlanif2026", "if_index": 51, "speed_mbps": 1000}]
    vlans = [
        {"vlan_id": 2026, "tagged_if_indexes": [10], "untagged_if_indexes": []},
    ]
    aggregation = {
        "status": "success",
        "membership_source": "dot3adAggPortAttachedAggID",
        "parents": [{"if_index": 10, "interface_name": "Eth-Trunk1", "oper_status": "up"}],
        "records": [
            {
                "aggregation_if_index": 10, "member_if_index": index,
                "member_interface": f"100GE1/0/{index}", "member_oper_status": "up",
                "member_speed_mbps": 100_000,
            }
            for index in (1, 2, 11, 12)
        ],
    }
    actor_states = _actor_states([(str(index), b"\x3c") for index in (1, 2, 11, 12)])
    return interfaces, vlans, aggregation, actor_states


def test_uses_forwarding_members_and_updates_when_one_stops_forwarding(evidence):
    interfaces, vlans, aggregation, states = evidence
    first = svi_carrier_capacities(*evidence)
    assert first == [{
        "if_index": 51, "interface_name": "Vlanif2026",
        "carrier_ifName": "Eth-Trunk1", "capacity_bps": 400_000_000_000,
    }]
    states[12] = 0x30
    assert svi_carrier_capacities(interfaces, vlans, aggregation, states)[0]["capacity_bps"] == 300_000_000_000


@pytest.mark.parametrize("member_indexes", [[1], [1, 2, 11]])
def test_reports_every_observed_member_with_its_actual_speed(evidence, member_indexes):
    interfaces, vlans, aggregation, states = evidence
    aggregation["records"] = [
        member for member in aggregation["records"] if member["member_if_index"] in member_indexes
    ]
    if len(member_indexes) == 3:
        aggregation["records"][1]["member_speed_mbps"] = 25_000
        aggregation["records"][2]["member_speed_mbps"] = None
        states[2] = states[11] = 0x30
    row = svi_carrier_capacities(interfaces, vlans, aggregation, states, include_members=True)[0]
    assert row["capacity_bps"] == 100_000_000_000
    assert len(row["members"]) == len(member_indexes)
    assert row["members"][0] == {
        "member_ifName": "100GE1/0/1", "speed_bps": 100_000_000_000, "state": "双向转发",
    }
    if len(member_indexes) == 3:
        assert row["members"][1]["speed_bps"] == 25_000_000_000
        assert row["members"][1]["state"] == "未转发"
        assert row["members"][2]["speed_bps"] is None


def test_keeps_member_rates_when_forwarding_state_is_unavailable(evidence):
    interfaces, vlans, aggregation, _ = evidence
    row = svi_carrier_capacities(
        interfaces, vlans, aggregation, {}, include_unavailable=True, include_members=True,
    )[0]
    assert "capacity_bps" not in row
    assert len(row["members"]) == 4
    assert all(member["speed_bps"] == 100_000_000_000 and member["state"] == "状态未知"
               for member in row["members"])


@pytest.mark.parametrize(("svi", "trunk"), [
    ("Vlan2026", "Port-channel1"),
    ("Vlan-interface2026", "Bridge-Aggregation1"),
])
def test_same_snmp_evidence_works_across_vendor_names(evidence, svi, trunk):
    interfaces, vlans, aggregation, states = evidence
    interfaces[0]["name"] = svi
    aggregation["parents"][0]["interface_name"] = trunk
    assert svi_carrier_capacities(*evidence)[0]["capacity_bps"] == 400_000_000_000


def test_unknown_or_ambiguous_evidence_never_produces_a_denominator(evidence):
    cases = {
        "different_port": "VLAN 端口无法完整映射到聚合口",
        "multiple_carriers": "VLAN 对应多个承载聚合口",
        "missing_actor_state": "缺少成员 LACP 状态",
        "asymmetric_forwarding": "成员仅在单方向转发",
        "missing_speed": "缺少转发成员速率",
        "if_stack_only": "未取得可验证的 LAG 成员表",
    }
    for change, reason in cases.items():
        interfaces, vlans, aggregation, states = deepcopy(evidence)
        if change == "different_port":
            vlans[0]["untagged_if_indexes"] = [49]
        elif change == "multiple_carriers":
            vlans[0]["tagged_if_indexes"] = [10, 20]
            aggregation["parents"].append({"if_index": 20, "interface_name": "Eth-Trunk2", "oper_status": "up"})
        elif change == "missing_actor_state":
            states.pop(12)
        elif change == "asymmetric_forwarding":
            states[12] = 0x08
        elif change == "missing_speed":
            aggregation["records"][0]["member_speed_mbps"] = None
        else:
            aggregation["membership_source"] = "ifStackStatus"
        assert svi_carrier_capacities(interfaces, vlans, aggregation, states) == []
        assert svi_carrier_capacities(interfaces, vlans, aggregation, states, include_unavailable=True) == [{
            "if_index": 51, "interface_name": "Vlanif2026", "reason": reason,
        }]


def test_bridge_mapping_can_expand_the_trunk_to_its_forwarding_members(evidence):
    interfaces, vlans, aggregation, states = evidence
    vlans[0]["tagged_if_indexes"] = [1, 2, 11, 12]
    assert svi_carrier_capacities(interfaces, vlans, aggregation, states)[0]["capacity_bps"] == 400_000_000_000
    vlans[0]["tagged_if_indexes"] = [1, 2, 11]
    assert svi_carrier_capacities(interfaces, vlans, aggregation, states) == []
    assert svi_carrier_capacities(
        interfaces, vlans, aggregation, states, include_unavailable=True,
    )[0]["reason"] == "VLAN 位图只映射到部分转发成员"


def test_snmp_vlan_bitmap_uses_bridge_port_to_ifindex_mapping(monkeypatch, evidence):
    from services import snmp_service as snmp
    from services import topology_snmp_aggregation_service as lag

    interfaces, _, aggregation, _ = evidence
    observed_oids = {
        snmp.DOT1Q_VLAN_CURRENT_EGRESS_PORTS: [("0.2026", b"\x20")],
        snmp.DOT1Q_VLAN_CURRENT_UNTAGGED_PORTS: [("0.2026", b"\x00")],
        snmp.DOT1Q_PORT_PVID: [("3", 1)],
        snmp.DOT1D_BASE_PORT_IF_INDEX: [("3", 10)],
        snmp.DOT1Q_VLAN_STATIC_NAME: [("2026", b"Transit")],
        LACP_ACTOR_STATE_OID: [(str(index), b"\x3c") for index in (1, 2, 11, 12)],
    }

    async def walk(_target, _profile, oid, _port, **_kwargs):
        return observed_oids[oid]

    async def snapshot(_device, _credentials):
        return aggregation

    monkeypatch.setattr(snmp, "_snmp_bulk_walk_complete", walk)
    monkeypatch.setattr(lag, "collect_snmp_aggregation_inventory", snapshot)
    rows = asyncio.run(_collect_svi_carrier_capacities(
        {}, {}, [*interfaces, {"if_index": 10, "name": "Eth-Trunk1"}], "192.0.2.10", "fixture", 161, "2c",
    ))
    assert rows[0]["if_index"] == 51
    assert rows[0]["capacity_bps"] == 400_000_000_000

def test_dashboard_requires_carrier_data_for_svi_and_uses_snmp_speed_for_other_ports():
    query = interface_utilization_capacity_bps_expr('job="network_snmp",ifName=~"$interface"')
    assert "nexora_svi_carrier_capacity_bps" in query
    assert "unless on(tenant_id, asset_id, instance, ifIndex)" in query
    assert 'ifType{job="network_snmp",ifName=~"$interface"} == 136' in query
    assert 'ifHighSpeed{job="network_snmp",ifName=~"$interface"} > 0' in query
