from __future__ import annotations

import asyncio

import pytest

from services import snmp_service


def _install_fake_walk(monkeypatch, rows_by_oid, *, rfc4293_unsupported=False):
    async def fake_walk(_ip, _credentials, oid, *_args, **_kwargs):
        return list(rows_by_oid.get(oid, []))

    async def fake_status_walk(_ip, _credentials, oid, *_args, **_kwargs):
        if oid in {
            snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS,
            snmp_service.IP_NET_TO_PHYSICAL_TYPE,
            snmp_service.IP_NET_TO_PHYSICAL_STATE,
        }:
            if rfc4293_unsupported:
                return snmp_service.SnmpWalkResult(
                    [], status="unsupported", complete=False,
                    reason_code="unsupportedoid",
                )
            return snmp_service.SnmpWalkResult(
                [], status="complete_empty", complete=True,
                reason_code="empty_walk_capability_unverified",
            )
        return snmp_service.SnmpWalkResult([], status="complete_empty", complete=True)

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk_complete", fake_walk)
    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_status_walk)


def _fdb_walks(*, port_rows=None, status_rows=None, vlan_rows=None):
    return {
        snmp_service.DOT1Q_TP_FDB_PORT: port_rows or [],
        snmp_service.DOT1Q_TP_FDB_STATUS: status_rows or [],
        snmp_service.DOT1Q_VLAN_FDB_ID: vlan_rows or [("0.10", 100)],
        snmp_service.DOT1D_BASE_PORT_IF_INDEX: [("7", 42)],
        snmp_service.IF_NAME: [("42", b"Gi1/0/7")],
    }


def test_legacy_arp_rows_all_invalid_are_a_complete_empty_snapshot(monkeypatch):
    _install_fake_walk(monkeypatch, {
        snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS: [
            ("1.192.0.2.11", bytes.fromhex("001122334455")),
        ],
        snmp_service.IP_NET_TO_MEDIA_TYPE: [("1.192.0.2.11", 2)],
        snmp_service.IF_NAME: [("1", b"Gi1/0/1")],
    }, rfc4293_unsupported=True)

    result = asyncio.run(snmp_service.collect_arp_table("192.0.2.10", "fixture"))

    assert result == []


def test_fdb_port_zero_row_does_not_discard_other_valid_rows(monkeypatch):
    _install_fake_walk(monkeypatch, _fdb_walks(
        port_rows=[
            ("100.0.17.34.51.68.85", 0),
            ("100.0.17.34.51.68.86", 7),
        ],
        status_rows=[
            ("100.0.17.34.51.68.85", 3),
            ("100.0.17.34.51.68.86", 3),
        ],
    ))

    result = asyncio.run(snmp_service.collect_bridge_mac_table("192.0.2.10", "fixture"))

    assert result == [{
        "mac": "00:11:22:33:44:56",
        "vlan": 10,
        "port": "Gi1/0/7",
        "if_index": 42,
        "type": "dynamic",
    }]


def test_fdb_shared_fid_does_not_create_determined_vlan_ownership(monkeypatch):
    _install_fake_walk(monkeypatch, _fdb_walks(
        port_rows=[("100.0.17.34.51.68.85", 7)],
        status_rows=[("100.0.17.34.51.68.85", 3)],
        vlan_rows=[("0.10", 100), ("0.20", 100)],
    ))

    with pytest.raises(RuntimeError, match="(?i)(shared|ambiguous|multiple).*vlan"):
        asyncio.run(snmp_service.collect_bridge_mac_table("192.0.2.10", "fixture"))


def test_fdb_rows_all_invalid_are_a_complete_empty_snapshot(monkeypatch):
    _install_fake_walk(monkeypatch, _fdb_walks(
        port_rows=[("100.0.17.34.51.68.85", 7)],
        status_rows=[("100.0.17.34.51.68.85", 2)],
    ))

    result = asyncio.run(snmp_service.collect_bridge_mac_table("192.0.2.10", "fixture"))

    assert result == []


@pytest.mark.parametrize("collector", [
    lambda: snmp_service.collect_arp_table("192.0.2.10", "fixture"),
    lambda: snmp_service.collect_bridge_mac_table("192.0.2.10", "fixture"),
])
def test_empty_primary_walks_without_capability_evidence_still_fail_closed(monkeypatch, collector):
    _install_fake_walk(monkeypatch, {})

    with pytest.raises(RuntimeError, match="(?i)empty.*capability.*unverified"):
        asyncio.run(collector())
